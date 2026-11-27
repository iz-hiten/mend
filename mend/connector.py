"""The connector is a declarative spec, not generated code.

Repairs edit this spec. Keeping the repair surface small and typed is the first safety
decision: a fix can move a field, add a transform or change pagination - it can never
run arbitrary code against the warehouse.
"""
import copy
import datetime as dt
from dataclasses import dataclass, field

MISSING = object()

DEFAULT_SPEC = {
    "endpoint": "/v1/orders",
    "records_path": "data",
    "primary_key": "id",
    "headers": {},
    "pagination": {"type": "page", "page_param": "page", "size_param": "per_page", "size": 50},
    "fields": {
        "id":           {"path": "id", "type": "string"},
        "email":        {"path": "customer_email", "type": "string"},
        "amount_cents": {"path": "amount", "type": "number", "money": True},
        "currency":     {"path": "currency", "type": "string"},
        "status":       {"path": "status", "type": "string", "allowed": ["paid", "refunded", "pending"]},
        "created_at":   {"path": "created_at", "type": "integer"},
    },
}

TRANSFORMS = {
    "dollars_to_cents": lambda v: int(round(float(v) * 100)),
    "iso_to_epoch": lambda v: int(dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()),
}


def new_spec():
    return copy.deepcopy(DEFAULT_SPEC)


def get_path(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return MISSING
    return cur


def flatten(obj, prefix=""):
    """{'a': {'b': 1}} -> {'a.b': 1} (scalars only)."""
    out = {}
    for k, v in (obj or {}).items():
        p = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(flatten(v, p + "."))
        elif not isinstance(v, list):
            out[p] = v
    return out


def _type_ok(v, want):
    if want == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if want == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if want == "string":
        return isinstance(v, str)
    return True


def map_record(raw, spec):
    row, problems = {}, []
    for col, f in spec["fields"].items():
        v = get_path(raw, f["path"])
        if v is MISSING or v is None:
            row[col] = None
            problems.append((col, "missing"))
            continue
        t = f.get("transform")
        if t:
            try:
                v = TRANSFORMS[t](v)
            except Exception:
                row[col] = None
                problems.append((col, "transform_failed"))
                continue
        if not _type_ok(v, f["type"]):
            row[col] = v
            problems.append((col, "type"))
            continue
        if f.get("allowed") and v not in f["allowed"]:
            problems.append((col, "value"))
        row[col] = v
    return row, problems


@dataclass
class FetchResult:
    records: list = field(default_factory=list)   # raw records, de-duplicated by key
    pages: int = 0
    total: int | None = None
    stop: str = "end"                             # end | repeating_pages | page_limit | error
    duplicates: int = 0
    error: tuple | None = None                    # (status, body)
    last_body: dict | None = None


async def fetch(spec, client, max_pages=40):
    pg = spec["pagination"]
    headers = spec.get("headers") or {}
    pk_path = spec["fields"][spec["primary_key"]]["path"]
    res, seen = FetchResult(), set()

    def take(body):
        batch = get_path(body, spec["records_path"])
        batch = batch if isinstance(batch, list) else []
        fresh = 0
        for rec in batch:
            k = get_path(rec, pk_path)
            if k in seen:
                res.duplicates += 1
                continue
            seen.add(k)
            res.records.append(rec)
            fresh += 1
        return batch, fresh

    async def get(params):
        r = await client.get(spec["endpoint"], params=params, headers=headers)
        if r.status_code != 200:
            res.error, res.stop = (r.status_code, r.text[:400]), "error"
            return None
        body = r.json()
        res.pages += 1
        res.last_body = body
        if isinstance(body.get("total"), int):
            res.total = body["total"]
        return body

    if pg["type"] == "page":
        for p in range(1, max_pages + 1):
            body = await get({pg["page_param"]: p, pg["size_param"]: pg["size"]})
            if body is None:
                return res
            batch, fresh = take(body)
            if not batch:
                break
            if fresh == 0:
                res.stop = "repeating_pages"
                break
            if len(batch) < pg["size"]:
                break
        else:
            res.stop = "page_limit"
    else:  # cursor
        cursor = None
        for _ in range(max_pages):
            params = {pg["size_param"]: pg["size"]}
            if cursor:
                params[pg["cursor_param"]] = cursor
            body = await get(params)
            if body is None:
                return res
            batch, fresh = take(body)
            cursor = get_path(body, pg["next_field"])
            if cursor is MISSING or not cursor or not batch:
                break
            if fresh == 0:
                res.stop = "repeating_pages"
                break
        else:
            res.stop = "page_limit"
    return res


def spec_diff(old, new, prefix=""):
    """Flat list of ('-', 'a.b: x') / ('+', 'a.b: y') lines."""
    lines = []
    keys = sorted(set(old) | set(new)) if isinstance(old, dict) and isinstance(new, dict) else []
    if not keys and old != new:
        if old is not None:
            lines.append(("-", f"{prefix[:-1]}: {old}"))
        if new is not None:
            lines.append(("+", f"{prefix[:-1]}: {new}"))
        return lines
    for k in keys:
        a, b = (old or {}).get(k), (new or {}).get(k)
        if a == b:
            continue
        if isinstance(a, dict) and isinstance(b, dict):
            lines += spec_diff(a, b, f"{prefix}{k}.")
        else:
            if a is not None:
                lines.append(("-", f"{prefix}{k}: {a}"))
            if b is not None:
                lines.append(("+", f"{prefix}{k}: {b}"))
    return lines
