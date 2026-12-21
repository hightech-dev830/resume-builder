"""Every tailored resume a bot makes, in the local table `resumes` (common/localdb.py), so the
dashboard (python dashboard.py) shows resume generation and bids of all bots in one place.

(The name is from when this went to Supabase; the bots call the same functions.)

One row per platform + job + profile:
  platform       ashby / greenhouse / wellfound
  job_id         <platform>_jobs.id
  profile_*      the active profile of the bot (id, name, email)
  resume_json    the tailored resume (resume.json next to the PDF)
  pdf_path / resume_dir / cover_letter_path
  status         generated / applied;  bot_status = the job's status (applied, failed, …)
A failure only warns - bidding never depends on this.
"""
import json
from pathlib import Path

import db

# local jobs.status -> resumes.bot_status (same words as the Chrome extension)
_BOT_STATUS = {
    "applied": "applied",
    "needs_you": "needs_attention",
    "failed": "failed",
    "skipped": "skipped",
    "ready": "preparing",
    "new": "preparing",
}


def _platform(conn):
    return getattr(conn, "platform", "") or __import__("config").PLATFORM


def _g(job, col, default=None):
    """job[col] for a sqlite3.Row, None when this bot's table has no such column."""
    try:
        v = job[col]
    except (KeyError, IndexError):
        return default
    return default if v is None else v


def _bot_status(job_status):
    return _BOT_STATUS.get(job_status or "", job_status or "")


def _resume_status(job_status):
    return "applied" if job_status in db.APPLIED_STATUSES else "generated"


def _applied_at(job):
    return _g(job, "applied_at") if _g(job, "status") in db.APPLIED_STATUSES else None


def _ensure_resume_id(conn):
    """jobs.resume_id (resumes.id), added when this bot's table does not have it yet."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    if "resume_id" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN resume_id INTEGER")
        conn.commit()


def _profile():
    """(id, name, email) of the bot's active profile."""
    try:
        import profiles
        p = profiles.active() or {}
        return p.get("id") or "", p.get("name") or "", profiles.email_of(p) or ""
    except Exception:
        return "", "", ""


def _files(pdf):
    """{resume_json, cover_letter_path} found next to the resume PDF."""
    out = {}
    folder = pdf.parent
    try:
        data = json.loads((folder / "resume.json").read_text(encoding="utf-8"))
        if isinstance(data, dict) and data:
            out["resume_json"] = json.dumps(data, ensure_ascii=False)
    except Exception:
        pass
    cover = sorted(folder.glob("*_CoverLetter.pdf"))
    if cover:
        out["cover_letter_path"] = str(cover[0])
    return out


def _template():
    try:
        import resume_settings as rs
        return rs.load().get("template") or ""
    except Exception:
        return ""


def _row(conn, job, ai_provider="", ai_model=""):
    pdf = Path(_g(job, "resume_path", "") or "")
    pid, pname, pemail = _profile()
    row = {
        "platform": _platform(conn),
        "job_id": job["id"],
        "profile_id": pid,
        "profile_name": pname,
        "profile_email": pemail,
        "company": _g(job, "company") or _g(job, "org", ""),
        "role": _g(job, "title", ""),
        "job_link": _g(job, "job_url") or _g(job, "apply_url", ""),
        "apply_url": _g(job, "apply_url", ""),
        "location": _g(job, "location", ""),
        "salary": _g(job, "compensation_tiers") or _g(job, "compensation", ""),
        "jd": _g(job, "description", ""),
        "resume_dir": str(pdf.parent) if pdf.name else "",
        "pdf_path": str(pdf) if pdf.name else "",
        "status": _resume_status(_g(job, "status")),
        "bot_status": _bot_status(_g(job, "status")),
        "note": _g(job, "note", ""),
        "applied_at": _applied_at(job),
        "updated_at": db.now(),
    }
    if ai_provider:
        row["ai_provider"] = ai_provider
        row["ai_model"] = ai_model or ""
    template = _template()
    if template:
        row["template"] = template
    if pdf.name:
        row.update(_files(pdf))
    return row


def _find_id(conn, platform, job_id, profile_id):
    r = conn.execute("SELECT id FROM resumes WHERE platform=? AND job_id=? AND profile_id=? "
                     "ORDER BY id DESC LIMIT 1", (platform, job_id, profile_id)).fetchone()
    return r[0] if r else None


def push_one(conn, job_id, ai_provider="", ai_model=""):
    """Save (insert or update) this job's resume in the resumes table. Returns resumes.id."""
    _ensure_resume_id(conn)
    job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not job or not _g(job, "resume_path"):
        return None
    body = _row(conn, job, ai_provider, ai_model)
    rid = _find_id(conn, body["platform"], job_id, body["profile_id"])
    if rid:
        sets = ", ".join(f"{k}=?" for k in body)
        conn.execute(f"UPDATE resumes SET {sets} WHERE id=?", [*body.values(), rid])
    else:
        body["created_at"] = body["updated_at"]
        cols = ", ".join(body)
        cur = conn.execute(f"INSERT INTO resumes ({cols}) VALUES ({', '.join('?' * len(body))})",
                           list(body.values()))
        rid = cur.lastrowid
    conn.execute("UPDATE jobs SET resume_id=? WHERE id=?", (rid, job_id))
    conn.commit()
    return rid


def push_all(conn, say=print, everything=False):
    """Save the resumes of jobs that have a PDF but no row in the resumes table yet."""
    _ensure_resume_id(conn)
    platform, (pid, _, _) = _platform(conn), _profile()
    have = {r[0] for r in conn.execute("SELECT job_id FROM resumes WHERE platform=? AND profile_id=?",
                                       (platform, pid))}
    rows = [r for r in conn.execute("SELECT id FROM jobs WHERE COALESCE(resume_path, '') != ''")
            if everything or r[0] not in have]
    if not rows:
        say("  resumes table: nothing new")
        return 0
    ok = 0
    for r in rows:
        try:
            ok += push_one(conn, r[0]) is not None
        except Exception as e:
            say(f"  ! resume {str(r[0])[:8]}…: {str(e)[:120]}")
    say(f"  resumes table: {ok} saved")
    return ok


def update_status(conn, job_id):
    """After a bid status change: the resume row follows (bot_status, status, applied_at)."""
    _ensure_resume_id(conn)
    job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not job:
        return
    rid = _find_id(conn, _platform(conn), job_id, _profile()[0])
    if not rid:
        if _g(job, "resume_path"):
            push_one(conn, job_id)
        return
    body = {
        "bot_status": _bot_status(_g(job, "status")),
        "status": _resume_status(_g(job, "status")),
        "note": _g(job, "note", ""),
        "applied_at": _applied_at(job),
        "updated_at": db.now(),
    }
    if _g(job, "resume_path"):
        pdf = Path(job["resume_path"])
        body["pdf_path"] = str(pdf)
        body["resume_dir"] = str(pdf.parent)
        body.update({k: v for k, v in _files(pdf).items() if k == "cover_letter_path"})
    conn.execute(f"UPDATE resumes SET {', '.join(f'{k}=?' for k in body)} WHERE id=?", [*body.values(), rid])
    conn.commit()
