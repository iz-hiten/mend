"""A small Orders API whose contract can be changed on purpose.

Each "version" is a real-world kind of API change. Some crash a naive connector,
some do not - and the ones that do not are the dangerous ones.
"""
import base64
import contextvars
import datetime as dt
import random

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

VERSIONS = {
    "original":   ("Original",                 "Page numbers, amount in cents, timestamps as epoch seconds."),
    "rename":     ("Field moved",              "customer_email now lives at contact.email."),
    "pagination": ("Pagination changed",       "Page numbers replaced by cursors. The old page parameter is silently ignored."),
    "units":      ("Amounts in dollars",       "amount is now 45.99 instead of 4599. Same field name, no error."),
    "timestamps": ("Timestamps as text",       "created_at is now an ISO 8601 string."),
    "header":     ("Version header required",  "Requests without an X-Api-Version header are rejected."),
    "additive":   ("New field added",          "Every order gains discount_cents. Nothing breaks."),
    "removed":    ("Field removed",            "customer_email is dropped for privacy. There is nowhere else to read it from."),
}

FIRST = ["Aarav", "Maya", "Leo", "Isha", "Noah", "Zara", "Kabir", "Emma", "Arjun", "Lina",
         "Omar", "Sara", "Ravi", "Nina", "Theo", "Anya", "Dev", "Clara", "Ishan", "Mira"]
LAST = ["Shah", "Kapoor", "Silva", "Brooks", "Iyer", "Novak", "Mehra", "Larsen", "Rao", "Okafor",
        "Fischer", "Nair", "Costa", "Bose", "Moreau", "Khan", "Patel", "Weber", "Das", "Lund"]
DOMAINS = ["gmail.com", "outlook.com", "proton.me", "fastmail.com", "yahoo.com"]
BASE_TS = int(dt.datetime(2026, 9, 1, tzinfo=dt.timezone.utc).timestamp())
API_VERSION = "2026-11-01"


class SourceState:
    def __init__(self):
        self.version = "original"
        self.tick = 0          # each sync advances time, so new orders keep arriving

    def reset(self):
        self.__init__()


DEFAULT = SourceState()
CURRENT = contextvars.ContextVar("mend_source", default=DEFAULT)
SRC = DEFAULT  # kept for tests


def src():
    """The source state for the current visitor (each demo session gets its own API)."""
    return CURRENT.get()


def all_orders():
    n = 180 + 12 * src().tick
    out = []
    for i in range(1, n + 1):
        r = random.Random(i * 7919 + 13)
        first, last = r.choice(FIRST), r.choice(LAST)
        out.append({
            "id": f"ord_{i:05d}",
            "first": first,
            "last": last,
            "email": f"{first.lower()}.{last.lower()}{i % 89}@{r.choice(DOMAINS)}",
            "amount_cents": r.randint(899, 48999),
            "currency": "USD",
            "status": r.choices(["paid", "refunded", "pending"], weights=[86, 6, 8])[0],
            "created_at": BASE_TS + i * 5 * 3600 + r.randint(0, 2400),
            "discount_cents": r.choice([0, 0, 0, 500, 1000]),
        })
    return out


def render(o):
    v = src().version
    rec = {"id": o["id"], "customer_email": o["email"], "amount": o["amount_cents"],
           "currency": o["currency"], "status": o["status"], "created_at": o["created_at"]}
    if v == "rename":
        del rec["customer_email"]
        rec["contact"] = {"name": f'{o["first"]} {o["last"]}', "email": o["email"]}
    elif v == "units":
        rec["amount"] = round(o["amount_cents"] / 100, 2)
    elif v == "timestamps":
        rec["created_at"] = dt.datetime.fromtimestamp(o["created_at"], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    elif v == "additive":
        rec["discount_cents"] = o["discount_cents"]
    elif v == "removed":
        del rec["customer_email"]
    return rec


def _enc(offset):
    return base64.urlsafe_b64encode(f"o:{offset}".encode()).decode().rstrip("=")


def _dec(cursor):
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        return int(raw.split(":")[1])
    except Exception:
        return 0


app = FastAPI(title="Orders API", docs_url=None, redoc_url=None)


@app.get("/v1/orders")
def list_orders(request: Request, page: int = 1, per_page: int = 50, cursor: str | None = None, limit: int = 50):
    v = src().version
    if v == "header" and request.headers.get("x-api-version") != API_VERSION:
        return JSONResponse(status_code=401, content={
            "error": "missing_api_version",
            "message": f"This endpoint now requires the X-Api-Version header. Current version: {API_VERSION}.",
        })
    data = [render(o) for o in all_orders()]
    total = len(data)
    if v == "pagination":
        start = _dec(cursor) if cursor else 0
        size = max(1, min(limit, 100))
        nxt = _enc(start + size) if start + size < total else None
        return {"data": data[start:start + size], "next_cursor": nxt, "total": total}
    per_page = max(1, min(per_page, 100))
    start = (max(page, 1) - 1) * per_page
    return {"data": data[start:start + per_page], "page": page, "per_page": per_page, "total": total}


@app.get("/v1/versions")
def versions():
    return {"current": src().version, "versions": {k: {"name": a, "change": b} for k, (a, b) in VERSIONS.items()}}
