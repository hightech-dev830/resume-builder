"""Job statuses per profile, in a bot's own job DB.

The jobs table always holds the state of the ACTIVE profile (status, note, applied_at,
resume_path, …), so every screen, filter and rule of the bot (applied counts, "Hide
companies I applied to", one job per company, company limits) works per profile without
knowing about profiles. The other profiles' states wait in table profile_jobs; when you
switch profile, ensure() swaps them (one transaction):

    jobs (state of A)  --save-->  profile_jobs[A]
    profile_jobs[B]    --load-->  jobs (state of B)

Kept per profile:   needs_you, applied, failed, 1Interview … Rejected, a skip made while
                    bidding, the tailored resume (resume_path / resume_id), applied_at,
                    note, and the per-job answers of "Prepare answers" (questions.prepared).
Shared by all:      new / ready and "not remote" skips (they are about the job, not you).

Every process that opens the DB calls ensure() (db.connect), so the app, Apply, Collect
and Sync always see the active profile's statuses.
"""
from __future__ import annotations

SCHEMA = """
CREATE TABLE IF NOT EXISTS profile_jobs (
    profile     TEXT NOT NULL,     -- profile id (profiles.json), or 'email:<address>' for a
                                   -- profile known only by its email (old Supabase data)
    job_id      TEXT NOT NULL,
    status      TEXT,
    status_at   TEXT,
    note        TEXT,
    applied_at  TEXT,
    resume_path TEXT,
    resume_id   INTEGER,
    PRIMARY KEY (profile, job_id)
);
CREATE INDEX IF NOT EXISTS idx_profile_jobs_job ON profile_jobs(job_id);
CREATE TABLE IF NOT EXISTS profile_prepared (
    profile     TEXT NOT NULL,
    question_id TEXT NOT NULL,
    prepared    TEXT,
    PRIMARY KEY (profile, question_id)
);
CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT);
"""

STATE_COLS = ["status", "status_at", "note", "applied_at", "resume_path", "resume_id"]
PROFILE_STATUSES = ("needs_you", "applied", "failed", "1Interview", "2Interview", "3Interview",
                    "Offer", "Rejected")
_SHARED_SKIP = "not remote%"

# a row of jobs that belongs to the active profile (not just the job's own state)
OWNED_SQL = (
    f"(status IN ({','.join(repr(s) for s in PROFILE_STATUSES)})"
    f" OR (status = 'skipped' AND COALESCE(note, '') NOT LIKE '{_SHARED_SKIP}')"
    " OR COALESCE(resume_path, '') != '' OR applied_at IS NOT NULL)")


def _cols(conn):
    have = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    return [c for c in STATE_COLS if c in have]


def _has_prepared(conn):
    """questions.prepared ("Prepare answers") exists in this bot's DB (not in Wellfound's)."""
    return "prepared" in {r[1] for r in conn.execute("PRAGMA table_info(questions)")}


def _meta(conn, key):
    r = conn.execute("SELECT value FROM app_meta WHERE key=?", (key,)).fetchone()
    return r[0] if r else None


def _set_meta(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)", (key, value))


def jobs_profile(conn):
    """Id of the profile whose state the jobs table holds now (None before the first ensure)."""
    conn.executescript(SCHEMA)
    return _meta(conn, "jobs_profile")


def ensure(conn, pid=None, say=print):
    """Make the jobs table hold the state of profile `pid` (default: the active profile).
    Returns True when a swap happened."""
    conn.executescript(SCHEMA)
    if pid is None:
        try:
            import profiles
            pid = profiles.active_id()
        except Exception as e:
            say(f"  ! profiles not readable ({str(e)[:120]}); job statuses not switched")
            return False
    cur = _meta(conn, "jobs_profile")
    if cur == pid:
        return False
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = _meta(conn, "jobs_profile")          # again, inside the lock
        if cur == pid:
            conn.rollback()
            return False
        if cur is None:
            # first start with profiles: the jobs as they are belong to the active profile
            _set_meta(conn, "jobs_profile", pid)
            conn.commit()
            return False
        cols = _cols(conn)
        n_out, n_in = _save(conn, cur, cols), _load(conn, pid, cols)
        _set_meta(conn, "jobs_profile", pid)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    say(f"  profile switched: {n_out} job statuses put aside, {n_in} restored")
    return True


def _save(conn, pid, cols):
    """jobs -> profile_jobs[pid]; the jobs table is left with the shared state only."""
    conn.execute("DELETE FROM profile_jobs WHERE profile=?", (pid,))
    conn.execute(f"INSERT INTO profile_jobs (profile, job_id, {', '.join(cols)}) "
                 f"SELECT ?, id, {', '.join(cols)} FROM jobs WHERE {OWNED_SQL}", (pid,))
    n = conn.execute("SELECT changes()").fetchone()[0]
    shared = f"(status = 'skipped' AND COALESCE(note, '') LIKE '{_SHARED_SKIP}')"
    reset = "".join(f", {c}=NULL" for c in cols if c not in ("status", "note"))
    conn.execute(f"UPDATE jobs SET status=CASE WHEN {shared} THEN status ELSE 'ready' END, "
                 f"note=CASE WHEN {shared} THEN note ELSE NULL END{reset} WHERE {OWNED_SQL}")
    if not _has_prepared(conn):
        return n
    conn.execute("DELETE FROM profile_prepared WHERE profile=?", (pid,))
    conn.execute("INSERT INTO profile_prepared (profile, question_id, prepared) "
                 "SELECT ?, id, prepared FROM questions WHERE prepared IS NOT NULL", (pid,))
    conn.execute("UPDATE questions SET prepared=NULL WHERE prepared IS NOT NULL")
    return n


def _load(conn, pid, cols):
    """profile_jobs[pid] -> jobs (then removed from profile_jobs)."""
    sets = ", ".join(f"{c}=(SELECT p.{c} FROM profile_jobs p WHERE p.profile=? AND p.job_id=jobs.id)"
                     for c in cols)
    conn.execute(f"UPDATE jobs SET {sets} WHERE id IN (SELECT job_id FROM profile_jobs WHERE profile=?)",
                 [pid] * len(cols) + [pid])
    n = conn.execute("SELECT changes()").fetchone()[0]
    conn.execute("DELETE FROM profile_jobs WHERE profile=?", (pid,))
    if not _has_prepared(conn):
        return n
    conn.execute("UPDATE questions SET prepared=(SELECT p.prepared FROM profile_prepared p "
                 "WHERE p.profile=? AND p.question_id=questions.id) "
                 "WHERE id IN (SELECT question_id FROM profile_prepared WHERE profile=?)", (pid, pid))
    conn.execute("DELETE FROM profile_prepared WHERE profile=?", (pid,))
    return n


def forget(conn, pid):
    """A deleted profile: drop its put-aside statuses."""
    conn.executescript(SCHEMA)
    conn.execute("DELETE FROM profile_jobs WHERE profile=?", (pid,))
    conn.execute("DELETE FROM profile_prepared WHERE profile=?", (pid,))
    conn.commit()


def counts(conn):
    """{profile id: applied count} for every profile (the active one from jobs)."""
    from_jobs = conn.execute(
        f"SELECT COUNT(*) FROM jobs WHERE status IN ({','.join('?' * 6)})",
        ("applied", "1Interview", "2Interview", "3Interview", "Offer", "Rejected")).fetchone()[0]
    out = {_meta(conn, "jobs_profile"): from_jobs}
    for pid, n in conn.execute(
            "SELECT profile, COUNT(*) FROM profile_jobs WHERE status IN "
            "('applied','1Interview','2Interview','3Interview','Offer','Rejected') GROUP BY profile"):
        out[pid] = n
    return out


# ------------------------------------------------------------------ all profiles of one job (sync)

def states_of(conn, job_row):
    """{profile key: {status, status_at, note, applied_at}} of one job for every profile.
    The active profile's comes from the jobs row (if it holds a profile state)."""
    out = {}
    active = _meta(conn, "jobs_profile")
    if active and _owned(job_row):
        out[active] = {c: job_row[c] for c in ("status", "status_at", "note", "applied_at")}
    for r in conn.execute("SELECT profile, status, status_at, note, applied_at FROM profile_jobs "
                          "WHERE job_id=?", (job_row["id"],)):
        out[r[0]] = {"status": r[1], "status_at": r[2], "note": r[3], "applied_at": r[4]}
    return out


def _owned(row):
    s = row["status"]
    note = row["note"] or ""
    return (s in PROFILE_STATUSES or (s == "skipped" and not note.startswith("not remote"))
            or row["applied_at"] is not None)


def put_state(conn, pid, job_id, st):
    """Set one profile's status of one job (the dashboard, the old-data import). The active profile's goes into
    jobs, the others' into profile_jobs."""
    vals = {k: st.get(k) for k in ("status", "status_at", "note", "applied_at")}
    if pid == _meta(conn, "jobs_profile"):
        conn.execute("UPDATE jobs SET status=?, status_at=?, note=?, applied_at=? WHERE id=?",
                     [*vals.values(), job_id])
        return
    conn.execute(
        "INSERT INTO profile_jobs (profile, job_id, status, status_at, note, applied_at) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(profile, job_id) DO UPDATE SET "
        "status=excluded.status, status_at=excluded.status_at, note=excluded.note, "
        "applied_at=excluded.applied_at", (pid, job_id, *vals.values()))
