# Mend

Connectors that repair themselves, and know when not to.

Mend syncs an orders API into a Postgres warehouse. When the API changes, it notices, proves a fix
against data it already trusts, and applies it only when the change is safe. Bad data never reaches
the warehouse.

**Live demo:** [mend-674f.onrender.com](https://mend-674f.onrender.com) · **Source API:** `/source/v1/orders`

## Why

Most connector breakages look like errors. The expensive ones don't.

If an API starts sending `amount: 45.99` instead of `amount: 4599`, nothing crashes. Every value is a
valid number, every run is green, and revenue in the warehouse is quietly 100x too small. A
self-healing connector that only reacts to exceptions would never notice. One that reacts to anything
unusual would rewrite money on its own.

Mend is built around that problem.

## How it works

Each sync runs **fetch → check → repair → prove → decide → publish**.

1. **Check before writing.** Rows are staged and checked before they reach the warehouse:
   completeness (did every order arrive?), contract (shape and type), and *meaning*: the same orders
   are compared with what was last published. A 100x shift is an incident, not a success.
2. **Hold, don't write.** A failed sync publishes nothing. An incident makes data late, never wrong.
   When a fix lands, the held-back window is published in one idempotent pass. No duplicates.
3. **Repair a spec, not code.** The connector is a small declarative spec (`mend/connector.py`).
   A repair can move a field, add a known transform, change pagination or add a header. It cannot run
   new code against the warehouse.
4. **Prove it.** A fix counts only if it reproduces values the warehouse already holds (replaying the
   records just received), or a dry-run fetch shows every order arriving. The obvious fix is often
   wrong, and the timeline shows what was ruled out.
5. **Decide by kind of change.** Moving a field or parsing a new date format is mechanical, so Mend
   applies it on its own. Changing what money means, or pinning an API version, is a decision. Mend
   proves those fixes, then waits for a person.
6. **Know when to stop.** If a field disappears with nowhere else to read it from, there is nothing to
   repair. Mend keeps holding and asks for help.

Rules come first. A language model (Gemini, optional via `GEMINI_API_KEY`) is consulted only when no
rule explains a failure. Its proposals are limited to the same spec surface, go through the same proof,
and always need approval.

## Results

`python tests/test_scenarios.py` runs every change end to end and compares the warehouse with the
source, row by row:

| API change | Crashes a naive connector? | What Mend does | Warehouse |
|---|---|---|---|
| Field moved (`customer_email` → `contact.email`) | No, emails go null | Finds the new path by matching known values, applies | Exact match |
| Pagination: page numbers → cursors | No, page 1 repeats forever | Spots the repeat and `next_cursor`, dry-runs, applies | Exact match |
| Timestamps: epoch → ISO 8601 | Type error | Proves `iso_to_epoch` reproduces stored values, applies | Exact match |
| Amounts: cents → dollars | **No. Silent.** | Detects a 0.01x shift on known orders, proves the fix, **waits for approval** | Exact match, nothing wrong ever written |
| Version header now required | 401 | Reads the required version from the error, **waits for approval** | Exact match |
| New field added | No | Notes it, syncs nothing new without a decision | Exact match |
| Field removed entirely | No, emails go null | **Refuses to guess**, holds | Held, 0 wrong rows |
| API reverts after a fix | No, values become 100x | Recognises its own earlier fix as the problem, proposes undoing it | Exact match |

**8 of 8 behave as intended.** These are scenarios I designed, so treat this as a demonstration of
the approach, not a benchmark.

## Limits

- One source and one table. Real connectors have nested resources, rate limits, deletes and incremental cursors.
- The meaning check needs history. On the very first sync there is nothing to compare against.
- Transforms are a fixed list. Anything outside it goes to the model, then to a person.
- Ratio checks catch scale changes (cents/dollars, ms/s), not subtle semantic drift like a field
  switching from gross to net amounts.

## Run it

```bash
pip install -r requirements.txt
uvicorn mend.main:app --reload
# open http://localhost:8000
python tests/test_scenarios.py
```

The public demo gives every visitor a private in-memory SQLite warehouse, so people don't interfere with each other.
For a single shared warehouse, set `MEND_SHARED=1` and `DATABASE_URL` to a Postgres URL (e.g. Supabase).

## Layout

```
mend/source.py      the Orders API, with switchable versions
mend/connector.py   declarative spec, fetch, mapping, transforms
mend/checks.py      completeness, contract, meaning and evolution checks
mend/healer.py      evidence, hypotheses, proof, risk
mend/engine.py      the sync cycle: write-audit-publish
mend/store.py       warehouse (SQLite or Postgres)
web/                the interface
tests/              end-to-end scenarios
```

Built by [Hiten Mehta](https://hitenmehta.vercel.app).
