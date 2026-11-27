"""Diagnose a failed sync, propose a spec change, and prove it before anyone trusts it.

Order of work for every incident:
  1. Gather evidence from the records that just arrived and the values we last published.
  2. Form hypotheses (rules first; a language model only when rules have nothing).
  3. Prove each hypothesis against real data: replay the records, or dry-run a fetch.
  4. Decide who applies it. Risk is a property of the *kind* of change, not of confidence.
"""
import copy
import json
import os
import re
from dataclasses import dataclass, field

import httpx

from .checks import fails, run_checks
from .connector import TRANSFORMS, fetch, flatten, get_path, MISSING

RISK_TEXT = {
    "low": "Low risk. Proven against stored data, safe to apply on its own.",
    "review": "Needs a person. The fix is proven, but it changes what the data means.",
}


@dataclass
class Proposal:
    kind: str
    title: str
    why: str
    spec: dict
    risk: str                       # low | review
    evidence: list = field(default_factory=list)
    rejected: list = field(default_factory=list)   # hypotheses we tried and threw away
    by: str = "rules"               # rules | model


def _clone(spec):
    return copy.deepcopy(spec)


def _known_pairs(fr, spec, known_good):
    pk_path = spec["fields"][spec["primary_key"]]["path"]
    for raw in fr.records:
        k = get_path(raw, pk_path)
        if k in known_good:
            yield raw, known_good[k]


def _match(fr, spec, col, path, transform, known_good):
    hit = tot = 0
    for raw, good in _known_pairs(fr, spec, known_good):
        v = get_path(raw, path)
        if v is MISSING or v is None or good.get(col) is None:
            continue
        tot += 1
        try:
            v = TRANSFORMS[transform](v) if transform else v
        except Exception:
            continue
        hit += v == good[col]
    return hit, tot


def _hypotheses_for_missing(f, fr, spec, known_good):
    col, old = f.column, f.data["path"]
    used = {x["path"] for c, x in spec["fields"].items() if c != col}
    paths = set()
    for raw in fr.records[:100]:
        paths |= set(flatten(raw))
    best = None
    for p in sorted(paths - used):
        hit, tot = _match(fr, spec, col, p, spec["fields"][col].get("transform"), known_good)
        if tot and (best is None or hit / tot > best[1]):
            best = (p, hit / tot, hit, tot)
    if not best or best[1] < 0.9:
        return []
    p, rate, hit, tot = best
    s = _clone(spec)
    s["fields"][col]["path"] = p
    return [Proposal("move_field", f"Read {col} from {p}",
                     f"'{old}' disappeared from every record. '{p}' holds the same values for orders we already know.",
                     s, "low" if rate >= 0.98 else "review",
                     evidence=[f"'{old}' is missing in all {len(fr.records)} records",
                               f"'{p}' equals the stored {col} for {hit} of {tot} known orders"])]


def _hypotheses_for_type(f, fr, spec, known_good):
    col = f.column
    fdef = spec["fields"][col]
    out, rejected = [], []
    for t in ("iso_to_epoch", "dollars_to_cents"):
        hit, tot = _match(fr, spec, col, fdef["path"], t, known_good)
        if tot and hit / tot >= 0.98:
            s = _clone(spec)
            s["fields"][col]["transform"] = t
            out.append(Proposal("add_transform", f"Convert {col} with {t}",
                                f"{col} arrives as {type(f.data.get('sample')).__name__} now. Converting it reproduces the stored values exactly.",
                                s, "low", evidence=[f"{t} reproduces {hit} of {tot} known values"]))
        elif tot:
            rejected.append(f"{t}: matched {hit} of {tot} known values")
    for p in out:
        p.rejected = rejected
    return out


def _hypotheses_for_scale(f, fr, spec, known_good):
    col, ratio = f.column, f.data["ratio"]
    fdef = spec["fields"][col]
    rejected = []
    # the obvious-but-wrong fix: just round to an integer
    hit, tot = _match(fr, spec, col, fdef["path"], fdef.get("transform"), known_good)
    rejected.append(f"Keep values as they are: matches {hit} of {tot} stored values")
    if fdef.get("transform"):
        # the API may have reverted: our own earlier conversion is now the thing that's wrong
        hit, tot = _match(fr, spec, col, fdef["path"], None, known_good)
        if tot and hit / tot >= 0.98:
            s = _clone(spec)
            s["fields"][col].pop("transform", None)
            return [Proposal("remove_transform", f"Stop converting {col}",
                             f"The API went back to the old format. The '{fdef['transform']}' conversion added during an earlier "
                             f"incident now inflates values {ratio:g}x. Removing it reproduces the stored values exactly.",
                             s, "review" if fdef.get("money") else "low",
                             evidence=[f"Median ratio to stored values: {ratio:g}",
                                       f"Without the conversion, {hit} of {tot} known values match"],
                             rejected=rejected)]
    if abs(ratio - 0.01) < 0.002:
        hit, tot = _match(fr, spec, col, fdef["path"], "dollars_to_cents", known_good)
        if tot and hit / tot >= 0.98:
            s = _clone(spec)
            s["fields"][col]["transform"] = "dollars_to_cents"
            return [Proposal("add_transform", f"Convert {col} from dollars to cents",
                             "Nothing failed. Every amount is still a valid number, just 100x smaller than the same orders last time. "
                             "Writing them would understate revenue by 99%.",
                             s, "review" if fdef.get("money") else "low",
                             evidence=[f"Median ratio to stored values: {ratio:g}",
                                       f"dollars_to_cents reproduces {hit} of {tot} known values"],
                             rejected=rejected)]
    return []


def _hypotheses_for_incomplete(f, fr, spec):
    body = fr.last_body or {}
    out = []
    for nxt in ("next_cursor", "next_page_token", "next", "cursor"):
        if nxt in body:
            param = nxt.replace("next_", "") if nxt.startswith("next_") else "cursor"
            for size_param in ("limit", "page_size", "per_page"):
                s = _clone(spec)
                s["pagination"] = {"type": "cursor", "cursor_param": param, "next_field": nxt,
                                   "size_param": size_param, "size": spec["pagination"].get("size", 50)}
                out.append(Proposal("pagination", "Switch to cursor pagination",
                                    f"Page {2} returned the same orders as page 1, and responses now carry '{nxt}'. "
                                    "The API moved to cursors and ignores page numbers.",
                                    s, "low",
                                    evidence=[f"Fetched {f.data['got']} of {f.data['total']} orders",
                                              f"{f.data['duplicates']} duplicate orders across pages",
                                              f"Response now includes '{nxt}'"]))
            break
    return out


def _hypotheses_for_error(f, fr, spec):
    status, body = f.data["status"], f.data["body"]
    try:
        msg = json.loads(body).get("message", body)
    except Exception:
        msg = body
    m = re.search(r"([A-Z][A-Za-z0-9-]+) header.*?(?:version|value)[:\s]+([\w.\-]+?)\.?$", msg)
    if status in (400, 401, 403) and m:
        s = _clone(spec)
        s["headers"] = {**s.get("headers", {}), m.group(1): m.group(2)}
        return [Proposal("add_header", f"Send {m.group(1)}: {m.group(2)}",
                         "The API now rejects requests without a version header and says which version is current. "
                         "Pinning an API version can change what every field means, so a person should confirm it.",
                         s, "review", evidence=[f"{status}: {msg}"])]
    return []


ALLOWED = re.compile(r"^(fields\.\w+\.(path|transform)|pagination\.\w+|headers\.[\w-]+)$")


async def _ask_model(findings, fr, spec, known_good):
    """Only used when no rule explains the failure. Its proposals always need a person."""
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return [], None
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    sample_raw = fr.records[:3] if fr.records else (fr.last_body or {})
    sample_good = list(known_good.values())[:3]
    prompt = (
        "A data connector broke after an upstream API change. Propose the smallest change to its spec.\n"
        f"Spec: {json.dumps(spec)}\n"
        f"Failed checks: {json.dumps([{'kind': x.kind, 'title': x.title, 'detail': x.detail} for x in findings])}\n"
        f"New raw records: {json.dumps(sample_raw)[:3000]}\n"
        f"Last published rows: {json.dumps(sample_good)[:1500]}\n"
        f"Available transforms: {list(TRANSFORMS)}\n"
        'Reply as JSON: {"title": str, "why": str, "changes": [{"path": "fields.<col>.path|fields.<col>.transform|pagination.<key>|headers.<name>", "value": any}]}'
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    payload = {"contents": [{"parts": [{"text": prompt}]}],
               "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(url, json=payload)
        data = r.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        usage = data.get("usageMetadata", {})
        plan = json.loads(text)
    except Exception as e:
        return [], {"error": str(e)[:120]}
    s = _clone(spec)
    for ch in plan.get("changes", [])[:4]:
        path, value = ch.get("path", ""), ch.get("value")
        if not ALLOWED.match(path) or (path.endswith(".transform") and value not in TRANSFORMS):
            return [], {"error": f"model proposed a change outside the allowed surface: {path}"}
        node, parts = s, path.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    cost = {"in": usage.get("promptTokenCount", 0), "out": usage.get("candidatesTokenCount", 0)}
    return [Proposal("model", plan.get("title", "Model-proposed change"), plan.get("why", ""), s, "review",
                     evidence=["Proposed by a language model because no rule explained the failure"], by="model")], cost


async def diagnose(findings, fr, spec, known_good):
    props = []
    for f in fails(findings):
        if f.kind == "source_error":
            props += _hypotheses_for_error(f, fr, spec)
        elif f.kind == "incomplete":
            props += _hypotheses_for_incomplete(f, fr, spec)
        elif f.kind == "field_missing":
            props += _hypotheses_for_missing(f, fr, spec, known_good)
        elif f.kind in ("type_changed", "transform_failed"):
            props += _hypotheses_for_type(f, fr, spec, known_good)
        elif f.kind == "scale_changed":
            props += _hypotheses_for_scale(f, fr, spec, known_good)
    model_cost = None
    if not props:
        props, model_cost = await _ask_model(fails(findings), fr, spec, known_good)
    return props, model_cost


async def verify(prop, findings, fr, client, known_good, known_keys):
    """A fix counts only if the failures it targets are gone and nothing new broke."""
    live = prop.kind in ("pagination", "add_header", "model")
    fr2 = await fetch(prop.spec, client) if live else fr
    after, rows = run_checks(fr2, prop.spec, known_good, known_keys)
    before_kinds = {(x.kind, x.column) for x in fails(findings)}
    after_kinds = {(x.kind, x.column) for x in fails(after)}
    fixed = before_kinds - after_kinds
    new = after_kinds - before_kinds
    ok = bool(fixed) and not new and len(after_kinds) < len(before_kinds)
    report = {"fixed": len(fixed), "remaining": len(after_kinds), "new": len(new),
              "rows": len(rows), "total": fr2.total, "mode": "dry-run fetch" if live else "replayed the records just received"}
    return ok, report, fr2, after
