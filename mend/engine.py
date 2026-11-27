"""One sync cycle: fetch -> check -> (repair -> prove -> decide) -> publish.

Write-audit-publish: rows are checked before they reach the warehouse. A failed sync
publishes nothing, so an incident makes data late - never wrong. When the fix lands,
the held-back window is published in one idempotent pass.
"""
import datetime as dt
import itertools

import httpx

from . import source
from .checks import fails, run_checks
from .connector import fetch, flatten, new_spec, spec_diff
from .healer import RISK_TEXT, diagnose, verify
from .store import Store


def now():
    return dt.datetime.now(dt.timezone.utc)


class Engine:
    def __init__(self, src=None, db=None):
        self.src = src or source.SourceState()
        self.store = Store(db)
        self.reset()

    def reset(self):
        self.src.reset()
        self.store.reset()
        self.spec = new_spec()
        self.known_keys = set()
        self.events = []
        self.pending = None
        self.auto = True
        self.status = "idle"            # idle | healthy | holding | review
        self.last_sync = None
        self.held_runs = 0
        self.handled = 0
        self.model_calls = 0
        self.run_ids = itertools.count(1)
        self.ids = itertools.count(1)

    # ---------- helpers ----------
    def client(self):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=source.app), base_url="http://orders.api")

    def event(self, kind, title, detail="", **extra):
        e = {"id": next(self.ids), "at": now().isoformat(), "kind": kind, "title": title, "detail": detail}
        e.update({k: v for k, v in extra.items() if v})
        self.events.append(e)
        return e

    def publish(self, rows, fr, run_id):
        ins, upd = self.store.upsert(rows, run_id)
        for raw in fr.records[:50]:
            self.known_keys |= set(flatten(raw))
        return ins, upd

    # ---------- the cycle ----------
    async def sync(self, advance=True):
        token = source.CURRENT.set(self.src)
        try:
            return await self._sync(advance)
        finally:
            source.CURRENT.reset(token)

    async def _sync(self, advance):
        if advance:
            self.src.tick += 1
        run_id = next(self.run_ids)
        self.last_sync = now().isoformat()
        async with self.client() as client:
            known = self.store.snapshot()
            fr = await fetch(self.spec, client)
            findings, rows = run_checks(fr, self.spec, known, self.known_keys)

            for _ in range(3):                      # at most three repair rounds per sync
                bad = fails(findings)
                if not bad:
                    break
                if self.pending:                    # a fix is already waiting on a person
                    self.held_runs += 1
                    self.status = "review"
                    self.event("held", "Sync held back", "Still waiting for a decision on the proposed fix. Nothing was written.")
                    return self.state()
                self.event("incident", bad[0].title, bad[0].detail,
                           evidence=[f"{x.title}. {x.detail}" for x in bad[1:]])
                props, cost = await diagnose(findings, fr, self.spec, known)
                if cost and "error" not in cost:
                    self.model_calls += 1
                proven = None
                for p in props:
                    ok, report, fr2, after = await verify(p, findings, fr, client, known, self.known_keys)
                    if ok:
                        proven = (p, report, fr2, after)
                        break
                    p.rejected.append(f"{p.title}: did not hold up when tested ({report['remaining']} checks still failing)")
                if not proven:
                    self.held_runs += 1
                    self.status = "holding"
                    tried = [f"{p.title} - rejected" for p in props]
                    self.event("escalated", "Needs a person",
                               "No fix could be proven against real data, so none was applied. Nothing was written."
                               + (" " + cost["error"] if cost and "error" in cost else ""),
                               evidence=tried)
                    return self.state()

                p, report, fr2, after = proven
                diff = spec_diff(self.spec, p.spec)
                proof = (f"Proven by {report['mode']}: {report['rows']} orders"
                         + (f" of {report['total']}" if report["total"] else "") + ", all checks pass.")
                common = dict(why=p.why, evidence=p.evidence + [proof], rejected=p.rejected, diff=diff,
                              risk=RISK_TEXT[p.risk], by=p.by)
                if p.risk == "low" and self.auto:
                    self.spec = p.spec
                    self.handled += 1
                    self.event("fixed", p.title, "Applied on its own.", **common)
                    fr, findings = fr2, after
                    _, rows = run_checks(fr, self.spec, known, self.known_keys)
                    continue
                self.pending = {"proposal": p, "event": self.event("review", p.title, "Proven, waiting for approval.", **common)}
                self.held_runs += 1
                self.status = "review"
                return self.state()

            if fails(findings):
                self.held_runs += 1
                self.status = "holding"
                self.event("escalated", "Needs a person", "Repairs did not clear every check. Nothing was written.")
                return self.state()

            ins, upd = self.publish(rows, fr, run_id)
            for f in findings:
                if f.severity == "info":
                    self.event("info", f.title, f.detail)
            if self.held_runs:
                self.event("recovered", f"Caught up after {self.held_runs} held sync{'s' if self.held_runs > 1 else ''}",
                           f"{ins} new orders published, {upd} corrected, no duplicates. The warehouse never saw the bad data.")
                self.held_runs = 0
            else:
                self.event("sync", f"Synced {len(rows)} orders", f"{ins} new." if ins else "Nothing new.")
            self.status = "healthy"
        return self.state()

    async def approve(self):
        if not self.pending:
            return self.state()
        p = self.pending["proposal"]
        self.spec = p.spec
        self.pending["event"]["decided"] = "approved"
        self.pending = None
        self.handled += 1
        self.event("approved", "Fix approved", p.title)
        return await self.sync(advance=False)

    async def reject(self):
        if self.pending:
            self.pending["event"]["decided"] = "rejected"
            self.event("rejected", "Fix rejected", "The connector keeps holding syncs until the source or the spec changes.")
            self.pending = None
            self.status = "holding"
        return self.state()

    def set_source(self, version):
        if version in source.VERSIONS and version != self.src.version:
            self.src.version = version
            name, change = source.VERSIONS[version]
            self.event("source", f"Source changed: {name}", change)
        return self.state()

    def state(self):
        return {
            "status": self.status,
            "auto": self.auto,
            "orders": self.store.count(),
            "last_sync": self.last_sync,
            "handled": self.handled,
            "held": self.held_runs,
            "model_calls": self.model_calls,
            "source": {"version": self.src.version,
                       "versions": [{"key": k, "name": a, "change": b} for k, (a, b) in source.VERSIONS.items()]},
            "pending": bool(self.pending),
            "events": list(reversed(self.events[-40:])),
            "rows": self.store.latest(8),
            "spec": self.spec,
        }


ENGINE = Engine(src=source.DEFAULT)   # used by tests and single-user runs
