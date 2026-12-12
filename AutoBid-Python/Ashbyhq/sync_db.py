"""Sync the local job DB (data/ashbyhq.db) with Supabase table autobid_jobs, both ways.

    python sync_db.py          # both ways: pull jobs changed elsewhere, then push jobs changed here
    python sync_db.py --pull   # only download (app: "Sync from DB")
    python sync_db.py --push   # only upload   (app: "Sync to DB")

Every job is one row in Supabase: the job (title, company, pay, description, ...), its
application questions and your status (applied, 1Interview, 2Interview, 3Interview, Offer, ...).

How changes are matched: each row carries a fingerprint (hash) of its content. Locally,
jobs.sync_hash is the fingerprint at the last sync, so
  - remote hash != our sync_hash  -> the job was changed on another computer -> pull it
  - our content hash != sync_hash -> the job was changed here                -> push it
  - both changed                  -> keep this computer's job data, and the NEWEST status
                                     (status_at) from either side
Not synced into autobid_jobs: description_html, raw Ashby field JSON, last_seen_at.
Resume PDF paths go to the shared `resumes` table (pdf_path / resume_dir, method='P_Auto_Ashby').

Profiles: every profile has its own status of a job. Column profile_status holds them all:
  {"_job": {status, note}                      the job's own state (new / ready / not remote)
   "<profile email>": {status, status_at, note, applied_at}, …}
and is merged per profile (newest status_at wins), so computers bidding for different
profiles never overwrite each other. status / note / … (the old columns) = the first
profile's, for anything that reads them.

Needs supabase/migrations/005_autobid_jobs.sql and 007_autobid_profile_status.sql run once in
the Supabase SQL editor.
"""
import hashlib
import json
import sys
import time

import db
import config  # noqa: F401  (puts AutoBid-Python/common on sys.path)
import profile_state as pstate
import profiles as profs
import supabase_db as supa

PLATFORM = "ashby"
TABLE = "autobid_jobs"

# local jobs column -> synced as is (locations_all is sent as JSON, questions are added)
JOB_FIELDS = ["org", "company", "title", "status", "status_at", "note", "applied_at", "published_at",
              "department", "team", "dept_path", "employment_type", "location", "workplace_type",
              "is_remote", "job_url", "apply_url", "compensation", "compensation_tiers", "description",
              "first_seen_at", "is_active", "relevant", "relevance_by", "details_at"]
STATUS_FIELDS = ["status", "status_at", "note", "applied_at"]
Q_FIELDS = ["id", "position", "form", "form_id", "section", "path", "title", "type", "required",
            "description", "options", "bank_key", "answer"]

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


# ---------------------------------------------------------------- profiles <-> Supabase keys

_HAS_COLUMN = True        # autobid_jobs.profile_status exists (migration 007)
_keys = None              # (profile id -> Supabase key, Supabase key -> profile id, primary id)


def _profile_keys(reload=False):
    """A profile is known in Supabase by its email (the same person on every computer)."""
    global _keys
    if _keys is None or reload:
        to_key, to_id = {}, {}
        for p in profs.all_profiles():
            k = profs.email_of(p) or f"id:{p['id']}"
            to_key[p["id"]] = k
            to_id.setdefault(k, p["id"])
        _keys = (to_key, to_id, profs.primary_id())
    return _keys


def _key_of(pid):
    to_key = _profile_keys()[0]
    if pid in to_key:
        return to_key[pid]
    return pid[len("email:"):] if pid.startswith("email:") else pid


def _pid_of(key):
    to_id = _profile_keys()[1]
    if key in to_id:
        return to_id[key]
    return key if key.startswith("id:") else f"email:{key}"


def _shared_state(job):
    """The job's own state (not any profile's): new / ready / skipped as not remote."""
    if not pstate._owned(job):
        return {"status": job["status"] or "new", "note": job["note"],
                "status_at": job["status_at"], "applied_at": job["applied_at"]}
    if job["status"] == "skipped":
        return {"status": "skipped", "note": job["note"], "status_at": None, "applied_at": None}
    return {"status": "ready", "note": None, "status_at": None, "applied_at": None}


def _states(conn, job):
    """{Supabase key: state} of this job for every profile + "_job"."""
    out = {"_job": _shared_state(job)}
    for pid, st in pstate.states_of(conn, job).items():
        out[_key_of(pid)] = st
    return out


def _merge_states(conn, r, content):
    """Take the statuses of a Supabase row: per profile, the newest status_at wins.
    content=True: the job itself was taken from Supabase (also its own new/ready state)."""
    states = r.get("profile_status")
    if not states:      # row written before profiles: the old columns are the first profile's
        st = {k: r.get(k) for k in ("status", "status_at", "note", "applied_at")}
        if pstate._owned(st):
            states = {"_job": {"status": "skipped" if st["status"] == "skipped" else "ready",
                               "note": st["note"] if st["status"] == "skipped" else None},
                      _key_of(_profile_keys()[2]): st}
        else:
            states = {"_job": st}
    job = conn.execute("SELECT * FROM jobs WHERE id=?", (r["id"],)).fetchone()
    mine = pstate.states_of(conn, job)
    shared = states.get("_job") or {}
    if content and shared and not pstate._owned(job):
        conn.execute("UPDATE jobs SET status=?, note=?, status_at=?, applied_at=? WHERE id=?",
                     (shared.get("status") or "new", shared.get("note"), shared.get("status_at"),
                      shared.get("applied_at"), r["id"]))
    for key, st in states.items():
        if key == "_job" or not isinstance(st, dict):
            continue
        pid = _pid_of(key)
        have = mine.get(pid)
        if have is None or (st.get("status_at") or "") > (have.get("status_at") or ""):
            pstate.put_state(conn, pid, r["id"], st)


# ---------------------------------------------------------------- local row <-> Supabase row

def _questions(conn, job_id):
    out = []
    for q in conn.execute(f"SELECT {', '.join(Q_FIELDS)} FROM questions WHERE job_id=? ORDER BY position",
                          (job_id,)):
        d = dict(q)
        d["options"] = json.loads(d["options"] or "[]")
        out.append(d)
    return out


def payload(conn, job):
    """The Supabase row for one local job (without hash / updated_at)."""
    row = {"platform": PLATFORM, "id": job["id"], **{f: job[f] for f in JOB_FIELDS}}
    # statuses: every profile's (the old columns = the first profile's, else the job's own)
    states = _states(conn, job)
    first = states.get(_key_of(_profile_keys()[2]))
    shared = states["_job"]
    for f in STATUS_FIELDS:
        row[f] = (first or shared).get(f)
    if _HAS_COLUMN:
        row["profile_status"] = states
    row["company"] = row["company"] or ""
    row["title"] = row["title"] or ""
    row["status"] = row["status"] or "new"
    row["is_active"] = 1 if row["is_active"] is None else row["is_active"]
    row["locations_all"] = json.loads(job["locations_all"] or "[]")
    row["questions"] = _questions(conn, job["id"])
    return row


def fingerprint(row):
    body = {k: v for k, v in row.items() if k not in ("hash", "updated_at", "platform")}
    # only the first profile's status (already in the old columns): same hash as before profiles
    ps = body.get("profile_status")
    if ps is not None and set(ps) <= {"_job", _key_of(_profile_keys()[2])}:
        del body["profile_status"]
    return hashlib.sha1(json.dumps(body, sort_keys=True, ensure_ascii=False,
                                   separators=(",", ":")).encode("utf-8")).hexdigest()


def write_local(conn, r, content=True):
    """Store a Supabase row locally. content=False: only the statuses (merged per profile)."""
    if content:
        values = {f: r.get(f) for f in JOB_FIELDS if f not in STATUS_FIELDS}
        values["locations_all"] = json.dumps(r.get("locations_all") or [])
        if conn.execute("SELECT 1 FROM jobs WHERE id=?", (r["id"],)).fetchone():
            conn.execute(f"UPDATE jobs SET {', '.join(f'{k}=?' for k in values)} WHERE id=?",
                         [*values.values(), r["id"]])
        else:
            values["last_seen_at"] = values.get("first_seen_at")
            values["status"] = "new"
            conn.execute(f"INSERT INTO jobs (id, {', '.join(values)}) VALUES (?{', ?' * len(values)})",
                         [r["id"], *values.values()])
    _merge_states(conn, r, content)
    if content:
        # per-job answers from "Prepare answers" are local only: keep them through the pull
        prepared = {row["id"]: row["prepared"] for row in conn.execute(
            "SELECT id, prepared FROM questions WHERE job_id=? AND prepared IS NOT NULL",
            (r["id"],))}
        conn.execute("DELETE FROM questions WHERE job_id=?", (r["id"],))
        for q in r.get("questions") or []:
            conn.execute(f"INSERT OR REPLACE INTO questions (job_id, {', '.join(Q_FIELDS)}) "
                         f"VALUES (?{', ?' * len(Q_FIELDS)})",
                         [r["id"], *[json.dumps(q.get("options") or []) if f == "options" else q.get(f)
                                     for f in Q_FIELDS]])
        for qid, val in prepared.items():
            conn.execute("UPDATE questions SET prepared=? WHERE id=?", (val, qid))


def _set_hash(conn, job_id):
    job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    h = fingerprint(payload(conn, job))
    conn.execute("UPDATE jobs SET sync_hash=? WHERE id=?", (h, job_id))
    return h


# ---------------------------------------------------------------- Supabase I/O

def _select_remote():
    """id, hash and statuses of every row. Without column profile_status (migration 007 not
    run yet) this works for ONE profile only."""
    global _HAS_COLUMN
    base = "id,hash,status,status_at,note,applied_at"
    try:
        rows = supa.select_all(TABLE, {"select": base + ",profile_status",
                                       "platform": f"eq.{PLATFORM}", "order": "id"})
        _HAS_COLUMN = True
        return rows
    except supa.SupabaseError as e:
        if "profile_status" not in str(e):
            raise
    _HAS_COLUMN = False
    if len(profs.all_profiles()) > 1:
        raise supa.SupabaseError(
            "Supabase table autobid_jobs has no column profile_status yet, so the statuses of "
            "your profiles would get mixed up. Run supabase/migrations/007_autobid_profile_status.sql "
            "once in the Supabase SQL editor, then sync again.")
    print("  (autobid_jobs.profile_status missing - run migration 007 before adding a 2nd profile)")
    return supa.select_all(TABLE, {"select": base, "platform": f"eq.{PLATFORM}", "order": "id"})


def _fetch_full(ids):
    rows = []
    for i in range(0, len(ids), 40):
        rows += supa.request("GET", TABLE, {"select": "*", "platform": f"eq.{PLATFORM}",
                                            "id": supa.in_list(ids[i:i + 40])}) or []
    return rows


def _push(rows, label=None):
    """Upsert rows in chunks of ~2 MB (descriptions are large)."""
    global _HAS_COLUMN
    try:
        return _push_rows(rows, label)
    except supa.SupabaseError as e:
        if "profile_status" not in str(e) or not _HAS_COLUMN or len(profs.all_profiles()) > 1:
            raise
    _HAS_COLUMN = False      # migration 007 not run, one profile: the old columns are enough
    for r in rows:
        r.pop("profile_status", None)
    return _push_rows(rows, label)


def _push_rows(rows, label=None):
    chunk, size, sent, t0 = [], 0, 0, time.time()
    for r in rows:
        chunk.append(r)
        size += len(r.get("description") or "") + 2000
        if size > 2_000_000 or len(chunk) >= 300:
            supa.upsert(TABLE, chunk, "platform,id", chunk=len(chunk))
            sent += len(chunk)
            chunk, size = [], 0
            if label:
                print(f"  {label}: {sent}/{len(rows)} | {time.time() - t0:.0f}s")
    if chunk:
        supa.upsert(TABLE, chunk, "platform,id", chunk=len(chunk))


def push_jobs(conn, ids):
    """Push these jobs now (e.g. right after you change a status in the app)."""
    rows = []
    for jid in ids:
        job = conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if job:
            p = payload(conn, job)
            p["hash"] = fingerprint(p)
            p["updated_at"] = db.now()
            rows.append(p)
    if rows:
        _push(rows)
        for r in rows:
            conn.execute("UPDATE jobs SET sync_hash=? WHERE id=?", (r["hash"], r["id"]))
        conn.commit()
    return len(rows)


# ---------------------------------------------------------------- the sync

def sync(conn=None, quiet=False, pull=True, push=True):
    """pull: Supabase -> this computer ("Sync from DB"). push: this computer -> Supabase
    ("Sync to DB"). Both (default, used after collections / bid runs): pull, then push.
    Returns (pulled_new, pulled_updated, pushed)."""
    conn = conn or db.connect()
    say = (lambda *a: None) if quiet else print
    t0 = time.time()
    what = "both ways" if pull and push else ("from Supabase" if pull else "to Supabase")
    say(f"Sync {what}: comparing ...")
    _profile_keys(reload=True)
    remote = {r["id"]: r for r in _select_remote()}
    local = {r["id"]: r for r in conn.execute("SELECT * FROM jobs")}
    new = upd = 0

    # ---- pull: rows another computer changed since our last sync
    changed_remote = [jid for jid, r in remote.items()
                      if jid not in local or r["hash"] != local[jid]["sync_hash"]]
    if pull:
        for i in range(0, len(changed_remote), 200):
            for r in _fetch_full(changed_remote[i:i + 200]):
                jid = r["id"]
                loc = local.get(jid)
                local_changed = False
                if loc is None:
                    write_local(conn, r)
                    new += 1
                else:
                    h_local = fingerprint(payload(conn, loc))
                    if h_local == r["hash"]:                   # already identical (e.g. never synced)
                        conn.execute("UPDATE jobs SET sync_hash=? WHERE id=?", (r["hash"], jid))
                        continue
                    local_changed = loc["sync_hash"] is None or h_local != loc["sync_hash"]
                    if not local_changed:
                        write_local(conn, r)                   # take the other computer's version
                    else:
                        write_local(conn, r, content=False)    # both changed: newest status per profile
                    upd += 1
                if not local_changed:
                    conn.execute("UPDATE jobs SET sync_hash=? WHERE id=?", (r["hash"], jid))
            conn.commit()
            if len(changed_remote) > 200:
                say(f"  pulled {min(i + 200, len(changed_remote))}/{len(changed_remote)}")
    elif changed_remote:
        say(f"  ({len(changed_remote)} jobs changed in Supabase are not downloaded - "
            f"use 'Sync from DB' for those)")

    # ---- push: rows changed here since our last sync
    rows = []
    if push:
        for job in conn.execute("SELECT * FROM jobs"):
            p = payload(conn, job)
            h = fingerprint(p)
            if h == job["sync_hash"] and job["id"] in remote:
                continue                                       # unchanged here
            r = remote.get(job["id"])
            if not pull and r and r["hash"] != job["sync_hash"]:
                # upload only, but the job changed on another computer: keep its newer statuses
                write_local(conn, r, content=False)
                job = conn.execute("SELECT * FROM jobs WHERE id=?", (job["id"],)).fetchone()
                p = payload(conn, job)
                h = fingerprint(p)
            p["hash"], p["updated_at"] = h, db.now()
            rows.append(p)
        if rows:
            say(f"  pushing {len(rows)} jobs ...")
            _push(rows, label="pushed" if len(rows) > 300 else None)
            for r in rows:
                conn.execute("UPDATE jobs SET sync_hash=? WHERE id=?", (r["hash"], r["id"]))
            conn.commit()
    # ---- also push tailored resume paths into public.resumes (pdf_path / resume_dir)
    if push:
        try:
            import resume_cloud
            say("  uploading resume paths to resumes table ...")
            resume_cloud.push_all(conn, say=say)
        except Exception as e:
            say(f"  ! resumes table upload skipped: {str(e)[:160]}")

    parts = []
    if pull:
        parts.append(f"{new} new + {upd} updated from Supabase")
    if push:
        parts.append(f"{len(rows)} sent to Supabase")
    say(f"Sync done: {', '.join(parts)} ({len(local) + new} jobs here); {time.time() - t0:.0f}s")
    return new, upd, len(rows)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Sync jobs with Supabase table autobid_jobs.")
    parser.add_argument("--pull", action="store_true", help="only download: Supabase -> this computer")
    parser.add_argument("--push", action="store_true", help="only upload: this computer -> Supabase")
    args = parser.parse_args()
    both = args.pull == args.push            # neither or both flags: both directions
    try:
        sync(pull=both or args.pull, push=both or args.push)
    except supa.SupabaseError as e:
        print(f"! {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
