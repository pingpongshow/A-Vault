"""SQLite storage. One connection per thread, WAL so readers never block."""
import json
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','reader')), created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK(kind IN ('pdf','dataset','site','map','note','card')),
  title TEXT NOT NULL, topic TEXT NOT NULL DEFAULT 'reference',
  source TEXT NOT NULL DEFAULT '', source_url TEXT NOT NULL DEFAULT '', license TEXT NOT NULL DEFAULT '',
  content_date TEXT NOT NULL DEFAULT '', filename TEXT NOT NULL DEFAULT '', size INTEGER NOT NULL DEFAULT 0,
  sha256 TEXT NOT NULL DEFAULT '', pages INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'ready', error TEXT NOT NULL DEFAULT '',
  health TEXT NOT NULL DEFAULT '', checked REAL,
  has_index INTEGER NOT NULL DEFAULT 0, meta TEXT NOT NULL DEFAULT '{}',
  created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created REAL NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS items_kind ON items(kind);
CREATE TABLE IF NOT EXISTS docs(
  id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  path TEXT NOT NULL DEFAULT '', page INTEGER NOT NULL DEFAULT 0, title TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS docs_item ON docs(item_id);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(title, body, tokenize='porter unicode61 remove_diacritics 2');
CREATE VIRTUAL TABLE IF NOT EXISTS fts_vocab USING fts5vocab(fts, row);
CREATE TRIGGER IF NOT EXISTS docs_gone AFTER DELETE ON docs BEGIN DELETE FROM fts WHERE rowid = old.id; END;
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'queued'
    CHECK(state IN ('queued','running','paused','done','failed','cancelled')),
  want TEXT NOT NULL DEFAULT '', payload TEXT NOT NULL DEFAULT '{}',
  progress REAL NOT NULL DEFAULT 0, detail TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
  created REAL NOT NULL, started REAL, finished REAL);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state);
CREATE TABLE IF NOT EXISTS bookmarks(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  path TEXT NOT NULL DEFAULT '', page INTEGER NOT NULL DEFAULT 0, title TEXT NOT NULL, created REAL NOT NULL,
  UNIQUE(user_id, item_id, path, page));
CREATE TABLE IF NOT EXISTS pins(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'other',
  lat REAL NOT NULL, lon REAL NOT NULL, notes TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS supplies(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'gear',
  quantity REAL NOT NULL DEFAULT 1, unit TEXT NOT NULL DEFAULT '', per_unit REAL NOT NULL DEFAULT 0,
  daily_use REAL NOT NULL DEFAULT 0, minimum REAL NOT NULL DEFAULT 0,
  expires TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
  updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS frequencies(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, mhz REAL NOT NULL, offset_mhz REAL NOT NULL DEFAULT 0,
  tone TEXT NOT NULL DEFAULT '', mode TEXT NOT NULL DEFAULT 'FM', location TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '');
"""

DEFAULTS = {
    "vault_name": "A-Vault", "guest_access": False, "min_free_gb": 5,
    "household": 2, "water_l_per_day": 3.8, "kcal_per_day": 2000,
    "crawl_allow_hosts": [], "catalog_lang": "eng", "scrub_days": 30, "last_scrub": 0, "last_backup": 0,
}

_local = threading.local()


def connect() -> sqlite3.Connection:
    con = getattr(_local, "con", None)
    if con is None or getattr(_local, "file", None) != config.DB_FILE:
        con = sqlite3.connect(config.DB_FILE, timeout=30, isolation_level=None, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA recursive_triggers=ON")
        _local.con, _local.file = con, config.DB_FILE
    return con


@contextmanager
def tx():
    """A write transaction. BEGIN IMMEDIATE avoids deadlocks between app and worker."""
    con = connect()
    if con.in_transaction:
        yield con
        return
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


def init() -> None:
    config.make_folders()
    con = connect()
    con.executescript(SCHEMA)
    con.execute("INSERT OR IGNORE INTO settings VALUES('secret', ?)", (json.dumps(secrets.token_hex(32)),))


def rows(sql: str, args=()) -> list[dict]:
    return [dict(r) for r in connect().execute(sql, args)]


def row(sql: str, args=()) -> dict | None:
    r = connect().execute(sql, args).fetchone()
    return dict(r) if r else None


def run(sql: str, args=()) -> int:
    """Run one write; returns the new row id for inserts, else the changed count."""
    cur = connect().execute(sql, args)
    return cur.lastrowid if sql.lstrip()[:6].upper() == "INSERT" else cur.rowcount


def setting(key: str):
    r = row("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(r["value"]) if r else DEFAULTS.get(key)


def set_setting(key: str, value) -> None:
    run("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value)))


# --- items and their searchable text ---------------------------------------

ITEM_FIELDS = {"title", "topic", "source", "source_url", "license", "content_date", "filename", "size",
               "sha256", "pages", "status", "error", "health", "checked", "has_index", "meta", "kind"}


def add_item(kind: str, title: str, created_by=None, **fields) -> int:
    fields = {k: (json.dumps(v) if k == "meta" else v) for k, v in fields.items() if k in ITEM_FIELDS}
    now = time.time()
    names = ["kind", "title", "created_by", "created", "updated", *fields]
    return run(f"INSERT INTO items({','.join(names)}) VALUES({','.join('?' * len(names))})",
               (kind, title, created_by, now, now, *fields.values()))


def update_item(item_id: int, **fields) -> None:
    fields = {k: (json.dumps(v) if k == "meta" else v) for k, v in fields.items() if k in ITEM_FIELDS}
    sets = ",".join(f"{k}=?" for k in fields)
    run(f"UPDATE items SET {sets}, updated=? WHERE id=?", (*fields.values(), time.time(), item_id))


def item(item_id: int) -> dict | None:
    r = row("SELECT * FROM items WHERE id=?", (item_id,))
    if r:
        r["meta"] = json.loads(r["meta"])
    return r


def add_docs(item_id: int, docs: list[tuple[str, int, str, str]]) -> None:
    """docs: (path, page, title, body)"""
    with tx() as con:
        for path, page, title, body in docs:
            cur = con.execute("INSERT INTO docs(item_id,path,page,title) VALUES(?,?,?,?)",
                              (item_id, path, page, title))
            con.execute("INSERT INTO fts(rowid,title,body) VALUES(?,?,?)", (cur.lastrowid, title, body))


def clear_docs(item_id: int) -> None:
    with tx() as con:
        con.execute("DELETE FROM docs WHERE item_id=?", (item_id,))


# --- jobs --------------------------------------------------------------------

def add_job(kind: str, title: str, payload: dict | None = None) -> int:
    return run("INSERT INTO jobs(kind,title,payload,created) VALUES(?,?,?,?)",
               (kind, title, json.dumps(payload or {}), time.time()))


def job(job_id: int) -> dict | None:
    r = row("SELECT * FROM jobs WHERE id=?", (job_id,))
    if r:
        r["payload"] = json.loads(r["payload"])
    return r


def active_jobs(kind: str) -> list[dict]:
    found = rows("SELECT * FROM jobs WHERE kind=? AND state IN ('queued','running','paused')", (kind,))
    for f in found:
        f["payload"] = json.loads(f["payload"])
    return found
