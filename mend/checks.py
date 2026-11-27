"""Checks run on every sync, before anything is written.

Errors are the easy case. The checks that matter are the ones that catch a sync which
"succeeds" with wrong data: incomplete pages, quietly emptied fields, and values that
are still valid numbers but no longer mean the same thing.
"""
from dataclasses import dataclass, field
from statistics import median

from .connector import flatten, map_record


@dataclass
class Finding:
    kind: str                 # source_error | incomplete | field_missing | type_changed | transform_failed | unexpected_values | scale_changed | values_changed | new_field
    severity: str             # fail | info
    title: str
    detail: str = ""
    column: str | None = None
    data: dict = field(default_factory=dict)


def _pct(x):
    return f"{round(100 * x)}%"


def run_checks(fr, spec, known_good, known_keys):
    """Returns (findings, rows). known_good: {id: row} last published values."""
    findings = []
    if fr.error:
        status, body = fr.error
        findings.append(Finding("source_error", "fail", f"The API answered {status}", body[:240],
                                data={"status": status, "body": body}))
        return findings, []

    pk = spec["primary_key"]
    rows, counts, samples = [], {}, {}
    for raw in fr.records:
        row, problems = map_record(raw, spec)
        rows.append(row)
        for col, kind in problems:
            counts[(col, kind)] = counts.get((col, kind), 0) + 1
            samples.setdefault((col, kind), row.get(col))
    n = max(len(rows), 1)

    # 1. completeness: a sync that fetched less than the source has is a silent failure
    if fr.stop in ("repeating_pages", "page_limit") or (fr.total is not None and len(rows) < fr.total):
        why = {"repeating_pages": "The API kept returning the same page.",
               "page_limit": "Paging never reached the end."}.get(fr.stop, "")
        findings.append(Finding("incomplete", "fail", "Not every order came through",
                                f"Got {len(rows)} of {fr.total if fr.total is not None else 'unknown'} orders. {why}".strip(),
                                data={"got": len(rows), "total": fr.total, "stop": fr.stop, "duplicates": fr.duplicates}))

    # 2. contract: shape and type of every mapped field
    for (col, kind), c in sorted(counts.items()):
        rate = c / n
        path = spec["fields"][col]["path"]
        if kind == "missing" and rate > 0.02:
            findings.append(Finding("field_missing", "fail", f"{col} is empty in {_pct(rate)} of orders",
                                    f"Nothing found at '{path}'.", column=col, data={"rate": rate, "path": path}))
        elif kind == "type":
            v = samples[(col, kind)]
            findings.append(Finding("type_changed", "fail", f"{col} changed type",
                                    f"Expected {spec['fields'][col]['type']}, got {type(v).__name__} such as {v!r}.",
                                    column=col, data={"rate": rate, "sample": v}))
        elif kind == "transform_failed":
            findings.append(Finding("transform_failed", "fail", f"{col} could not be converted",
                                    f"The transform '{spec['fields'][col].get('transform')}' failed on {_pct(rate)} of orders.",
                                    column=col, data={"rate": rate}))
        elif kind == "value":
            findings.append(Finding("unexpected_values", "fail", f"{col} has values outside the contract",
                                    f"For example {samples[(col, kind)]!r}.", column=col, data={"rate": rate}))

    # 3. meaning: compare with what we last published for the same orders
    overlap = [r for r in rows if r.get(pk) in known_good]
    for col, f in spec["fields"].items():
        if col == pk:
            continue
        pairs = [(r[col], known_good[r[pk]][col]) for r in overlap
                 if r.get(col) is not None and known_good[r[pk]].get(col) is not None]
        if len(pairs) < 10:
            continue
        numeric = all(isinstance(a, (int, float)) and not isinstance(a, bool) for a, _ in pairs)
        if numeric and f["type"] in ("number", "integer"):
            ratios = [a / b for a, b in pairs if b]
            m = median(ratios) if ratios else 1
            if abs(m - 1) > 0.05:
                findings.append(Finding("scale_changed", "fail", f"{col} quietly changed scale",
                                        f"Same orders, values now {m:g}x what we stored. Every value is still a valid number.",
                                        column=col, data={"ratio": m, "compared": len(pairs)}))
        elif not any(fd.column == col for fd in findings):
            same = sum(1 for a, b in pairs if a == b) / len(pairs)
            if same < 0.9:
                findings.append(Finding("values_changed", "fail", f"{col} no longer matches stored values",
                                        f"Only {_pct(same)} of {len(pairs)} known orders match.",
                                        column=col, data={"match": same}))

    # 4. evolution: new fields are information, not failures
    if known_keys:
        seen = set()
        for raw in fr.records[:50]:
            seen |= set(flatten(raw))
        used = {f["path"] for f in spec["fields"].values()}
        new = sorted(k for k in seen - known_keys if k not in used)
        if new:
            findings.append(Finding("new_field", "info", "The API started sending new fields",
                                    ", ".join(new) + ". Not synced. Nothing is added to the warehouse without a decision.",
                                    data={"fields": new}))
    return findings, rows


def fails(findings):
    return [f for f in findings if f.severity == "fail"]
