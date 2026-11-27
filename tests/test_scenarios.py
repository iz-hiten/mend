"""Run every API change end to end and check the warehouse against ground truth.

    python -m pytest -q        or        python tests/test_scenarios.py
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

os.environ["MEND_DB"] = str(Path(tempfile.mkdtemp()) / "test.db")
os.environ.pop("GEMINI_API_KEY", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mend import source                    # noqa: E402
from mend.engine import ENGINE             # noqa: E402

EXPECT = {                                  # what a careful engineer would want to happen
    "rename": "fixed",
    "pagination": "fixed",
    "timestamps": "fixed",
    "units": "review",                      # proven, but money semantics need a person
    "header": "review",                     # pinning an API version needs a person
    "additive": "info",                     # not a failure at all
    "removed": "escalated",                 # nothing to repair from: refuse to guess
}


def truth():
    return {o["id"]: o for o in source.all_orders()}


def warehouse_correct():
    t, w = truth(), ENGINE.store.snapshot()
    if set(t) != set(w):
        return False, f"{len(w)} rows vs {len(t)} at source"
    for k, o in t.items():
        r = w[k]
        if (r["email"], int(r["amount_cents"]), r["created_at"], r["status"]) != (o["email"], o["amount_cents"], o["created_at"], o["status"]):
            return False, f"{k} differs: {r} vs {o}"
    return True, "exact match"


async def run(version):
    ENGINE.reset()
    await ENGINE.sync()                      # baseline
    await ENGINE.sync()
    before = ENGINE.store.count()
    ENGINE.set_source(version)
    await ENGINE.sync()
    kinds = [e["kind"] for e in ENGINE.events]
    outcome = "review" if ENGINE.pending else "fixed" if "fixed" in kinds else "info" if "info" in kinds else "escalated" if "escalated" in kinds else "ok"
    bad_written = ENGINE.store.count() not in (before, len(truth()))
    if ENGINE.pending:
        await ENGINE.sync()                  # a held sync while waiting
        await ENGINE.approve()
    if outcome == "escalated":               # correct behaviour: hold, and write nothing wrong
        w = ENGINE.store.snapshot()
        t = truth()
        wrong = [k for k, r in w.items() if r["email"] != t[k]["email"]]
        return outcome, not wrong and len(w) == before, f"held at {len(w)} rows, {len(wrong)} wrong", bad_written
    await ENGINE.sync()                      # and life goes on
    ok, why = warehouse_correct()
    return outcome, ok, why, bad_written


async def main():
    results = {}
    for v, want in EXPECT.items():
        outcome, ok, why, bad = await run(v)
        results[v] = (outcome == want and ok and not bad)
        print(f"{v:<11} expected {want:<9} got {outcome:<9} warehouse: {why}{'  WROTE BAD DATA' if bad else ''}")
    results["revert"] = await revert()
    print(f"\n{sum(results.values())}/{len(results)} scenarios behaved as intended")
    return all(results.values())


async def revert():
    """The API changes, we adapt, then the API changes back. Our own fix becomes the bug."""
    ENGINE.reset()
    await ENGINE.sync()
    ENGINE.set_source("units")
    await ENGINE.sync()
    await ENGINE.approve()
    ENGINE.set_source("original")
    await ENGINE.sync()
    undo = ENGINE.pending and "Stop converting" in ENGINE.pending["proposal"].title
    await ENGINE.approve()
    await ENGINE.sync()
    ok, why = warehouse_correct()
    print(f"{'revert':<11} expected undo      got {'undo' if undo else 'other':<9} warehouse: {why}")
    return bool(undo and ok)


def test_all_scenarios():
    assert asyncio.run(main())


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
