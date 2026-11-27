"""The warehouse. SQLite locally; Postgres (e.g. Supabase) when DATABASE_URL is set."""
import os
import sqlite3
from pathlib import Path

COLS = ["id", "email", "amount_cents", "currency", "status", "created_at"]


class Store:
    def __init__(self, db=None):
        url = os.environ.get("DATABASE_URL", "")
        if db == ":memory:":
            self.conn = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
            self.ph, self.kind = "?", "sqlite"
            types = "id text primary key, email text, amount_cents real, currency text, status text, created_at integer, run_id integer"
        elif url.startswith("postgres"):
            import psycopg  # only needed in Postgres mode
            self.conn = psycopg.connect(url, autocommit=True)
            self.ph, self.kind = "%s", "postgres"
            types = "id text primary key, email text, amount_cents double precision, currency text, status text, created_at bigint, run_id integer"
        else:
            path = Path(os.environ.get("MEND_DB", Path(__file__).resolve().parent.parent / "data" / "mend.db"))
            path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            self.ph, self.kind = "?", "sqlite"
            types = "id text primary key, email text, amount_cents real, currency text, status text, created_at integer, run_id integer"
        self.conn.execute(f"create table if not exists orders ({types})")

    def reset(self):
        self.conn.execute("delete from orders")

    def upsert(self, rows, run_id):
        """Idempotent: re-publishing the same orders never creates duplicates. Returns (inserted, updated)."""
        existing = self.snapshot()
        ins = upd = 0
        ph = ", ".join([self.ph] * (len(COLS) + 1))
        sets = ", ".join(f"{c} = excluded.{c}" for c in COLS[1:] + ["run_id"])
        sql = f"insert into orders ({', '.join(COLS)}, run_id) values ({ph}) on conflict (id) do update set {sets}"
        for r in rows:
            old = existing.get(r["id"])
            if old is None:
                ins += 1
            elif any(old.get(c) != r.get(c) for c in COLS):
                upd += 1
            else:
                continue
            self.conn.execute(sql, [r.get(c) for c in COLS] + [run_id])
        return ins, upd

    def snapshot(self):
        cur = self.conn.execute(f"select {', '.join(COLS)} from orders")
        return {row[0]: dict(zip(COLS, row)) for row in cur.fetchall()}

    def count(self):
        return self.conn.execute("select count(*) from orders").fetchone()[0]

    def latest(self, n=8):
        cur = self.conn.execute(f"select {', '.join(COLS)} from orders order by created_at desc limit {int(n)}")
        return [dict(zip(COLS, r)) for r in cur.fetchall()]
