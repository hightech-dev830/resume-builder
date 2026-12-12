"""Save the bots' tailored resumes in the Supabase table `resumes` (shared by the Ashby and
Greenhouse bots; each bot's db.py imports it).

Same table the Resume Builder web app and Chrome extension use. Each job with a local resume
gets one row:
  method       = 'P_Auto_Ashby' / 'P_Auto_Greenhouse' (which bot made it)
  source_url   = the job page URL  (used to find / update the same row next time)
  resume_json  = the tailored resume JSON (resume.json next to the PDF)
  template     = the PDF template of this bot's Resume tab
  pdf_path     = absolute path of the PDF on this computer (the Word file is in the same folder)
  resume_dir   = its folder
  cover_letter_path = the cover letter PDF, when one was made
  bot_status   = mapped from the local job status

A failure only warns - bidding never depends on this.
"""
import json
from pathlib import Path

import db
import supabase_db as supa

# resumes.method (supabase/migrations/005_resume_method.sql)
_METHODS = {"ashby": "P_Auto_Ashby", "greenhouse": "P_Auto_Greenhouse", "wellfound": "P_Auto_Wellfound"}

# local jobs.status -> resumes.bot_status (Chrome extension vocabulary)
_BOT_STATUS = {
    "applied": "applied",
    "needs_you": "needs_attention",
    "failed": "failed",
    "skipped": "skipped",
    "ready": "preparing",
    "new": "preparing",
}


def method():
    import ai_settings
    return _METHODS.get(ai_settings._bot_key() or "", "P_Auto_Ashby")


def _g(job, col, default=None):
    """job[col] for a sqlite3.Row, None when this bot's table has no such column."""
    try:
        v = job[col]
    except (KeyError, IndexError):
        return default
    return default if v is None else v


def _bot_status(job_status):
    return _BOT_STATUS.get(job_status or "", "")


def _resume_status(job_status):
    return "applied" if job_status in db.APPLIED_STATUSES else "generated"


def _applied_at(job):
    return _g(job, "applied_at") if _g(job, "status") in db.APPLIED_STATUSES else None


def _ensure_resume_id(conn):
    """jobs.resume_id (public.resumes.id), added when this bot's table does not have it yet."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    if "resume_id" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN resume_id INTEGER")
        conn.commit()


def _files(pdf):
    """{resume_json, cover_letter_path} found next to the resume PDF."""
    out = {}
    folder = pdf.parent
    try:
        data = json.loads((folder / "resume.json").read_text(encoding="utf-8"))
        if isinstance(data, dict) and data:
            out["resume_json"] = data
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


def _row(job, ai_provider="", ai_model=""):
    pdf = Path(_g(job, "resume_path", "") or "")
    row = {
        "company": _g(job, "company") or _g(job, "org", ""),
        "role": _g(job, "title", ""),
        "job_link": _g(job, "job_url") or _g(job, "apply_url", ""),
        "location": _g(job, "location", ""),
        "salary": _g(job, "compensation_tiers") or _g(job, "compensation", ""),
        "jd": _g(job, "description", ""),
        "resume_dir": str(pdf.parent) if pdf.name else "",
        "pdf_path": str(pdf) if pdf.name else "",
        "status": _resume_status(_g(job, "status")),
        "method": method(),
        "source_url": _g(job, "job_url") or _g(job, "apply_url", ""),
        "apply_url": _g(job, "apply_url", ""),
        "bot_status": _bot_status(_g(job, "status")),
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


def _find_id(source_url, resume_id=None):
    """Existing resumes.id for this job, or None."""
    if resume_id:
        return int(resume_id)
    if not source_url:
        return None
    params = {"select": "id", "method": f"eq.{method()}", "source_url": f"eq.{source_url}",
              "order": "id.desc", "limit": "1"}
    # the same job can have a resume per profile: only this profile's row (by its email)
    try:
        import resume
        email = resume.profile_contact()["email"]
    except Exception:
        email = ""
    if email:
        params["resume_json->basics->>email"] = f"ilike.{email}"
    rows = supa.request("GET", "resumes", params) or []
    return rows[0]["id"] if rows else None


def push_one(conn, job_id, ai_provider="", ai_model=""):
    """Upsert this job's resume into public.resumes. Returns resumes.id or None."""
    _ensure_resume_id(conn)
    job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not job or not _g(job, "resume_path"):
        return None
    body = _row(job, ai_provider, ai_model)
    rid = _find_id(body["source_url"], _g(job, "resume_id"))
    if rid:
        supa.request("PATCH", "resumes", {"id": f"eq.{rid}"}, body, prefer="return=minimal")
    else:
        out = supa.request("POST", "resumes", None, body, prefer="return=representation")
        if not out:
            return None
        rid = out[0]["id"] if isinstance(out, list) else out["id"]
    conn.execute("UPDATE jobs SET resume_id=? WHERE id=?", (rid, job_id))
    conn.commit()
    return rid


def push_all(conn, say=print, everything=False):
    """Upload the local resumes that are not in public.resumes yet (no resumes.id saved here,
    e.g. the upload failed when the resume was made). A resume already there is kept up to
    date as it happens (set_resume / update_status), so it is not sent again.
    everything=True: send every resume again."""
    _ensure_resume_id(conn)
    sql = "SELECT id FROM jobs WHERE resume_path IS NOT NULL AND resume_path != ''"
    if not everything:
        sql += " AND resume_id IS NULL"
    rows = conn.execute(sql).fetchall()
    if not rows:
        say("  resumes table: nothing new to upload")
        return 0
    ok = fail = 0
    for r in rows:
        try:
            if push_one(conn, r["id"]) is not None:
                ok += 1
            else:
                fail += 1
        except Exception as e:
            fail += 1
            say(f"  ! resume {str(r['id'])[:8]}…: {str(e)[:120]}")
    say(f"  resumes table: {ok} uploaded / updated" + (f", {fail} failed" if fail else ""))
    return ok


def update_status(conn, job_id):
    """After a bid status change: keep resumes.bot_status / applied_at in sync."""
    _ensure_resume_id(conn)
    job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not job:
        return
    rid = _g(job, "resume_id")
    if not rid:
        if _g(job, "resume_path"):
            try:
                push_one(conn, job_id)
            except Exception:
                pass
        return
    body = {
        "bot_status": _bot_status(_g(job, "status")),
        "status": _resume_status(_g(job, "status")),
        "applied_at": _applied_at(job),
        "updated_at": db.now(),
    }
    if _g(job, "resume_path"):
        pdf = Path(job["resume_path"])
        body["pdf_path"] = str(pdf)
        body["resume_dir"] = str(pdf.parent)
        body.update({k: v for k, v in _files(pdf).items() if k == "cover_letter_path"})
    try:
        supa.request("PATCH", "resumes", {"id": f"eq.{rid}"}, body, prefer="return=minimal")
    except Exception:
        pass
