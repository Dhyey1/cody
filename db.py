"""Postgres access. Schema: numbered files in migrations/, applied once each at startup (migrate()).

The modules write portable SQL with `?` placeholders; this layer adapts it for psycopg so callers stay simple:
  ?                     -> %s  (and a literal % -> %%)
  INSERT OR IGNORE ...  -> INSERT ... ON CONFLICT DO NOTHING
  BEGIN IMMEDIATE       -> BEGIN + a transaction-wide advisory lock: one writing transaction at a time, the same
                           guarantee the check-then-write code had on SQLite
  cursor.lastrowid      -> the id of the row an INSERT just added (INSERT gets RETURNING * appended), read at once
Rows read like sqlite3.Row: by name, by index, unpacked, and dict(row).
Connections come from a pool, in autocommit mode; callers open explicit transactions for multi-row writes.

Two database roles: the app connects as campus_app (DATABASE_URL), which row-level security applies to; migrations run as
the owner (OWNER_URL). Each session carries the request's college (`tenant`, set by app.py from the signed token): with it
set, the policies in migrations/002_rls.sql show and accept only that college's rows."""
import contextvars
import os
import re
import threading
from contextlib import contextmanager
from pathlib import Path

import psycopg
import psycopg.sql
from psycopg_pool import ConnectionPool

URL = os.environ.get("DATABASE_URL", "postgresql://campus_app:campus-app-dev-only@127.0.0.1:5432/campus")
OWNER_URL = os.environ.get("OWNER_URL", "postgresql://campus:campus-dev-only@127.0.0.1:5432/campus")
APP_ROLE = os.environ.get("APP_ROLE", "campus_app")
DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).parent / "data"))  # uploaded files live here, not in the DB
MIGRATIONS = Path(__file__).parent / "migrations"
WRITE_LOCK = 7341  # advisory lock key for BEGIN IMMEDIATE
IntegrityError = psycopg.errors.IntegrityError
tenant: contextvars.ContextVar[int | None] = contextvars.ContextVar("tenant", default=None)  # the request's college

_pool: ConnectionPool | None = None
_pool_lock = threading.Lock()


class Row(tuple):
    """A result row: row["name"], row[0], `a, b = row`, dict(row)."""

    def __new__(cls, values, index):
        row = super().__new__(cls, values)
        row._index = index
        return row

    def keys(self):
        return self._index.keys()

    def __getitem__(self, key):
        return super().__getitem__(self._index[key] if isinstance(key, str) else key)


def _rows(cursor):
    index = {c.name: i for i, c in enumerate(cursor.description or [])}
    return lambda values: Row(values, index)


_cache: dict[tuple, str] = {}
_IGNORE = re.compile(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO", re.I)
_INSERT = re.compile(r"^\s*INSERT\s", re.I)
_RETURNING = re.compile(r"\bRETURNING\b", re.I)


def translate(sql: str, single: bool = True) -> str:
    """single: one execute (an INSERT then also returns its row, for lastrowid); executemany doesn't need that."""
    key = (sql, single)
    if key not in _cache:
        out = sql.replace("%", "%%").replace("?", "%s")
        if _IGNORE.match(out):
            out = _IGNORE.sub("INSERT INTO", out).rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
        if single and _INSERT.match(out) and not _RETURNING.search(out):
            out = out.rstrip().rstrip(";") + " RETURNING *"
        _cache[key] = out
    return _cache[key]


class Cursor:
    def __init__(self, cur, insert=False):
        self._cur = cur
        self.lastrowid = None
        if insert and cur.description:  # INSERT ... RETURNING *: keep the new row's id, drop the echo
            rows = cur.fetchall()
            if rows and "id" in rows[0].keys():
                self.lastrowid = rows[-1]["id"]

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    def __iter__(self):
        return iter(self._cur.fetchall() if self._cur.description else [])

    @property
    def rowcount(self):
        return self._cur.rowcount


class Conn:
    def __init__(self, raw: psycopg.Connection):
        self.raw = raw

    def execute(self, sql: str, params=()) -> Cursor:
        if sql.strip().upper() == "BEGIN IMMEDIATE":
            self.raw.execute("BEGIN")
            self.raw.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK,))
            return Cursor(self.raw.cursor())
        return Cursor(self.raw.execute(translate(sql), tuple(params)), insert=bool(_INSERT.match(sql)))

    def executemany(self, sql: str, seq):
        rows = [tuple(r) for r in seq]
        if rows:
            with self.raw.cursor() as cur:
                cur.executemany(translate(sql, single=False), rows)

    @property
    def in_transaction(self) -> bool:
        return self.raw.info.transaction_status != psycopg.pq.TransactionStatus.IDLE


def pool() -> ConnectionPool:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ConnectionPool(URL, min_size=1, max_size=int(os.environ.get("DB_POOL", 20)), open=True,
                                   kwargs={"autocommit": True, "row_factory": _rows})
    return _pool


@contextmanager
def as_tenant(college_id: int | None):
    """Run the block as one college (tests, scripts); None = no college (staff, system)."""
    token = tenant.set(college_id)
    try:
        yield
    finally:
        tenant.reset(token)


@contextmanager
def session():
    with pool().connection() as raw:
        college = tenant.get()
        raw.execute("SELECT set_config('app.college_id', %s, false)", ("" if college is None else str(int(college)),))
        conn = Conn(raw)
        try:
            yield conn
        finally:
            if conn.in_transaction:  # an exception (or a forgotten COMMIT) never leaks a half transaction to the pool
                raw.rollback()


def migrate():
    """Apply migrations/NNN_*.sql not applied yet, in order, as the owner; then give the app role what it needs.
    Safe to run from several processes at once."""
    with psycopg.connect(OWNER_URL, autocommit=True) as raw:
        with raw.transaction():
            raw.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK + 1,))
            raw.execute("CREATE TABLE IF NOT EXISTS schema_migrations(name TEXT PRIMARY KEY, applied_ts TIMESTAMPTZ NOT NULL DEFAULT now())")
            done = {r[0] for r in raw.execute("SELECT name FROM schema_migrations")}
            for f in sorted(MIGRATIONS.glob("*.sql")):
                if f.name not in done:
                    raw.execute(f.read_text(encoding="utf-8"))  # no params: several statements are allowed
                    raw.execute("INSERT INTO schema_migrations(name) VALUES (%s)", (f.name,))
            if raw.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (APP_ROLE,)).fetchone():
                role = psycopg.sql.Identifier(APP_ROLE)
                for grant in ("GRANT USAGE ON SCHEMA public TO {}",
                              "GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA public TO {}",
                              "GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {}"):
                    raw.execute(psycopg.sql.SQL(grant).format(role))


def sync_ids(conn):
    """After rows were inserted with explicit ids (the seed), move each identity sequence past the highest id."""
    for (table,) in conn.execute(
            "SELECT table_name FROM information_schema.columns WHERE table_schema='public' AND column_name='id' "
            "AND is_identity='YES'").fetchall():
        conn.execute(f"SELECT setval(pg_get_serial_sequence('{table}','id'), COALESCE((SELECT MAX(id) FROM {table}), 0) + 1, false)")


def reset_schema():
    """Tests only: an empty database with the current schema."""
    with psycopg.connect(OWNER_URL, autocommit=True) as raw:
        raw.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    migrate()


def fill_emails(conn):
    """Synthetic firstname.lastname@<college>.example.edu for users without one (seed)."""
    rows = conn.execute("SELECT u.id, u.name, c.name AS college FROM users u LEFT JOIN colleges c ON c.id=u.college_id "
                        "WHERE u.email IS NULL").fetchall()
    taken = {e for (e,) in conn.execute("SELECT email FROM users WHERE email IS NOT NULL")}
    out = []
    for r in rows:
        local = ".".join(w for w in re.findall(r"[a-z]+", r["name"].lower()) if w not in ("dr", "prof")) or f"user{r['id']}"
        dom = "@" + (re.findall(r"[a-z0-9]+", (r["college"] or "").lower()) or ["platform"])[0] + ".example.edu"
        email = local + dom if local + dom not in taken else f"{local}{r['id']}{dom}"
        taken.add(email)
        out.append((email, r["id"]))
    conn.executemany("UPDATE users SET email=? WHERE id=? AND email IS NULL", out)
