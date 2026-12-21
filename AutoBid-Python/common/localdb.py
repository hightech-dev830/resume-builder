"""The ONE local database of every AutoBid-Python bot: AutoBid-Python/data/autobid.db (SQLite).

No Supabase: everything the bots know lives in this file.

    <platform>_jobs, <platform>_questions,         each bot's own tables (platform = ashby /
    <platform>_profile_jobs, <platform>_profile_prepared,   greenhouse / wellfound); the bot's
    <platform>_app_meta, <platform>_roles_meta              code still says "jobs", "questions" …
    resumes                                         every tailored resume any bot made (one row per
                                                    platform + job + profile), with its bid status
    all_jobs (view)                                 the jobs of every bot, for the dashboard

A bot opens it with connect(platform): its SQL is unchanged, the connection puts the
platform prefix on the table and index names (jobs -> ashby_jobs, idx_jobs_status ->
ashby_idx_jobs_status). The first time a bot connects, its old file (Ashbyhq/data/ashbyhq.db,
…) is copied in and renamed to *.moved-to-autobid (kept as a backup).

Several bots, their apps and the dashboard use the file at the same time: WAL mode, and a
writer waits up to 60 s for another one to finish.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent            # AutoBid-Python/
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "autobid.db"

PLATFORMS = {"ashby": "Ashbyhq", "greenhouse": "Greenhouse", "wellfound": "Wellfound"}
OLD_FILES = {"ashby": "ashbyhq.db", "greenhouse": "greenhouse.db", "wellfound": "wellfound.db"}
# a bot's own tables (the names its code uses)
BOT_TABLES = ("jobs", "questions", "profile_jobs", "profile_prepared", "app_meta", "roles_meta")
BUSY_MS = 60000

_NAME = re.compile(r"'(?:[^']|'')*'|--[^\n]*|\b(?:" + "|".join(BOT_TABLES) + r")\b|\bidx_\w+")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def prefix_sql(sql: str, platform: str) -> str:
    """A bot's SQL with its table / index names prefixed; text in '…' and -- comments is left alone.
    Running it twice changes nothing (ashby_jobs has no word boundary before "jobs")."""
    def sub(m):
        t = m.group(0)
        return t if t[0] in "'-" else f"{platform}_{t}"
    return _NAME.sub(sub, sql)


class _Cursor(sqlite3.Cursor):
    platform = ""

    def execute(self, sql, *args):
        return super().execute(prefix_sql(sql, self.platform), *args)

    def executemany(self, sql, *args):
        return super().executemany(prefix_sql(sql, self.platform), *args)

    def executescript(self, sql):
        return super().executescript(prefix_sql(sql, self.platform))


class BotConnection(sqlite3.Connection):
    """sqlite3 connection whose SQL names a bot's tables without the platform prefix."""
    platform = ""

    def cursor(self, factory=None):
        cur = super().cursor(factory or _Cursor)
        cur.platform = self.platform
        return cur

    def execute(self, sql, *args):
        return self.cursor().execute(sql, *args)

    def executemany(self, sql, *args):
        return self.cursor().executemany(sql, *args)

    def executescript(self, sql):
        return self.cursor().executescript(sql)


def _setup(conn):
    conn.execute(f"PRAGMA busy_timeout = {BUSY_MS}")
    # sorts / temporary tables in RAM: a nearly full disk cannot break them
    conn.execute("PRAGMA temp_store = MEMORY")
    try:
        conn.execute("PRAGMA journal_mode = WAL")       # readers do not wait for a writer
    except sqlite3.OperationalError:
        pass                                            # another process holds it; set later
    conn.execute("PRAGMA foreign_keys = ON")


def open_raw(row_factory=True) -> sqlite3.Connection:
    """The file itself, no prefixes (dashboard, import tools)."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=BUSY_MS / 1000, check_same_thread=False)
    if row_factory:
        conn.row_factory = sqlite3.Row
    _setup(conn)
    ensure_shared(conn)
    return conn


def connect(platform: str) -> BotConnection:
    """A bot's connection: its tables under the platform prefix (old file copied in once)."""
    if platform not in PLATFORMS:
        raise ValueError(f"unknown platform {platform!r}")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=BUSY_MS / 1000, factory=BotConnection)
    conn.platform = platform
    conn.row_factory = sqlite3.Row
    _setup(conn)
    ensure_shared(conn)
    _move_old_file(conn, platform)
    return conn


# ---------------------------------------------------------------- shared tables

SHARED_SCHEMA = """
CREATE TABLE IF NOT EXISTS resumes (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    platform          TEXT NOT NULL,        -- ashby / greenhouse / wellfound
    job_id            TEXT,                 -- <platform>_jobs.id (NULL: imported, job not here)
    profile_id        TEXT DEFAULT '',      -- the bot's profiles.json id
    profile_name      TEXT,
    profile_email     TEXT,
    company           TEXT,
    role              TEXT,
    job_link          TEXT,
    apply_url         TEXT,
    location          TEXT,
    salary            TEXT,
    jd                TEXT,
    template          TEXT,
    resume_json       TEXT,                 -- the tailored resume (JSON text)
    pdf_path          TEXT,
    resume_dir        TEXT,
    cover_letter_path TEXT,
    status            TEXT,                 -- generated / applied
    bot_status        TEXT,                 -- the job's status for this profile (applied, failed …)
    note              TEXT,
    applied_at        TEXT,
    ai_provider       TEXT,
    ai_model          TEXT,
    source            TEXT DEFAULT 'bot',   -- bot / supabase (copied from Supabase once)
    supabase_id       INTEGER,              -- its id in Supabase (copied rows)
    created_at        TEXT,
    updated_at        TEXT
);
CREATE INDEX IF NOT EXISTS resumes_job ON resumes(platform, job_id, profile_id);
CREATE INDEX IF NOT EXISTS resumes_created ON resumes(created_at);
CREATE TABLE IF NOT EXISTS autobid_meta (key TEXT PRIMARY KEY, value TEXT);
"""


def ensure_shared(conn):
    # sqlite3.Connection.executescript, never the prefixing one: these names are global
    sqlite3.Connection.executescript(conn, SHARED_SCHEMA)
    have = {r[1] for r in sqlite3.Connection.execute(conn, "PRAGMA table_info(resumes)")}
    for col, typ in ADDED_COLUMNS:            # columns added after the first version
        if col not in have:
            sqlite3.Connection.execute(conn, f"ALTER TABLE resumes ADD COLUMN {col} {typ}")


ADDED_COLUMNS = [("supabase_id", "INTEGER")]


def refresh_all_jobs_view(conn):
    """all_jobs: every bot's jobs with the columns they share (+ platform)."""
    have = {r[0] for r in sqlite3.Connection.execute(
        conn, "SELECT name FROM sqlite_master WHERE type='table'")}
    parts = []
    for p in PLATFORMS:
        t = f"{p}_jobs"
        if t not in have:
            continue
        cols = {r[1] for r in sqlite3.Connection.execute(conn, f"PRAGMA table_info({t})")}

        def c(name, alt=None, default="NULL"):
            if name in cols:
                return name
            if alt and alt in cols:
                return alt
            return default
        parts.append(
            f"SELECT '{p}' AS platform, id, {c('company', 'org')} AS company, {c('org')} AS org, "
            f"{c('title')} AS title, {c('location')} AS location, {c('workplace_type')} AS workplace_type, "
            f"{c('job_url')} AS job_url, {c('apply_url')} AS apply_url, "
            f"{c('compensation')} AS compensation, {c('status')} AS status, {c('status_at')} AS status_at, "
            f"{c('note')} AS note, {c('applied_at')} AS applied_at, {c('resume_path')} AS resume_path, {c('published_at')} AS published_at, "
            f"{c('first_seen_at')} AS first_seen_at, {c('is_active', default='1')} AS is_active, "
            f"{c('relevant', default='1')} AS relevant, {c('role')} AS role, "
            f"{c('relevance', 'rel_pct')} AS relevance FROM {t}")
    sql = "DROP VIEW IF EXISTS all_jobs;"
    if parts:
        sql += "CREATE VIEW all_jobs AS " + " UNION ALL ".join(parts) + ";"
    sqlite3.Connection.executescript(conn, sql)


# ---------------------------------------------------------------- one-time move of the old files

def _move_old_file(conn, platform):
    """Copy Ashbyhq/data/ashbyhq.db (…) into this file once, then rename the old one."""
    old = ROOT / PLATFORMS[platform] / "data" / OLD_FILES[platform]
    if not old.exists():
        return
    raw = sqlite3.Connection.execute
    if raw(conn, "SELECT 1 FROM sqlite_master WHERE name=?", (f"{platform}_jobs",)).fetchone():
        _retire(old)                  # copied before (the rename failed then): just rename it
        return
    conn.commit()
    raw(conn, "ATTACH DATABASE ? AS old", (str(old),))
    try:
        raw(conn, "BEGIN IMMEDIATE")
        if raw(conn, "SELECT 1 FROM sqlite_master WHERE name=?", (f"{platform}_jobs",)).fetchone():
            conn.rollback()           # another process copied it meanwhile
        else:
            items = raw(conn, "SELECT type, name, sql FROM old.sqlite_master WHERE sql IS NOT NULL "
                              "AND name NOT LIKE 'sqlite_%' ORDER BY type='index'").fetchall()
            n = 0
            for typ, name, sql in items:
                raw(conn, prefix_sql(sql, platform))
                if typ == "table":
                    raw(conn, f"INSERT INTO main.{prefix_sql(name, platform)} SELECT * FROM old.{name}")
                    n += 1
            conn.commit()
            print(f"  moved {old.name} into {DB_PATH.name} ({n} tables)")
    except Exception:
        conn.rollback()
        raise
    finally:
        raw(conn, "DETACH DATABASE old")
    refresh_all_jobs_view(conn)
    _retire(old)


def _retire(old: Path):
    for suffix in ("", "-wal", "-shm"):
        f = Path(str(old) + suffix)
        if f.exists():
            try:
                f.replace(Path(str(f) + ".moved-to-autobid"))
            except OSError:
                pass                  # still open somewhere: renamed on a later start
