"""AutoBid dashboard: resume generation and auto-bid of every bot, in your browser.

    python dashboard.py            # opens http://127.0.0.1:8765
    python dashboard.py --port 9000 --no-browser

Reads and edits the ONE local DB (data/autobid.db, common/localdb.py) while the bots run:
  Overview   today's numbers per bot, applications and resumes per day, what is running now
  Jobs       every bot's jobs: search, filter (bot, profile, status, posted), set status / note
  Resumes    every tailored resume: open the PDF, Word file or folder, see the resume JSON
  Bots       pause / continue / stop after the current job, open a bot's app

Only this computer can open it (127.0.0.1), and every change needs the page's own token.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "common"))

import activity  # noqa: E402
import localdb  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

WEB = ROOT / "dashboard"
TOKEN = secrets.token_urlsafe(24)
REMOTE = False              # --remote: other computers may open it, after signing in with the password
AUTH_FILE = localdb.DATA_DIR / "dashboard_auth.json"
SESSION_DAYS = 14
SESSIONS = {}               # cookie value -> expiry (epoch seconds); signing in again after a restart
FAILS = {}                  # ip -> [failed sign-in times]
NAMES = {"ashby": "Ashby", "greenhouse": "Greenhouse", "wellfound": "Wellfound"}
BOT_STATUSES = ["new", "ready", "needs_you", "applied", "failed", "skipped"]
MY_STATUSES = ["1Interview", "2Interview", "3Interview", "Offer", "Rejected"]
STATUSES = BOT_STATUSES + MY_STATUSES
APPLIED = ("applied",) + tuple(MY_STATUSES)
PROFILE_STATUSES = ("needs_you", "applied", "failed") + tuple(MY_STATUSES)
BOT_STATUS_WORD = {"applied": "applied", "needs_you": "needs_attention", "failed": "failed",
                   "skipped": "skipped", "ready": "preparing", "new": "preparing"}
_lock = threading.RLock()   # one DB connection, one request at a time


def now():
    return localdb.now()


# ---------------------------------------------------------------- password (remote mode)

def _hash(password, salt):
    import hashlib
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 300_000).hex()


def has_password():
    return AUTH_FILE.exists()


def set_password(password):
    salt = secrets.token_hex(16)
    localdb.DATA_DIR.mkdir(parents=True, exist_ok=True)
    AUTH_FILE.write_text(json.dumps({"salt": salt, "hash": _hash(password, salt)}), encoding="utf-8")


def check_password(password):
    try:
        d = json.loads(AUTH_FILE.read_text(encoding="utf-8"))
    except Exception:
        return False
    return secrets.compare_digest(_hash(password, d["salt"]), d["hash"])


def ask_password():
    import getpass
    while True:
        a = getpass.getpass("New dashboard password (at least 10 characters): ")
        if len(a) < 10:
            print("Too short.")
            continue
        if getpass.getpass("Same password again: ") == a:
            set_password(a)
            print(f"Password saved (as a hash) in {AUTH_FILE}")
            return
        print("The two passwords differ, try again.")


def _blocked(ip):
    import time
    recent = [t for t in FAILS.get(ip, []) if time.time() - t < 900]
    FAILS[ip] = recent
    return len(recent) >= 5          # 5 wrong passwords: 15 minutes without trying


LOGIN_PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>AutoBid Dashboard - sign in</title><link rel="stylesheet" href="/style.css"></head><body>
<form method="post" action="/login" class="card" style="max-width:360px;margin:12vh auto;display:grid;gap:12px">
<h3 style="margin:0">AutoBid Dashboard</h3><div class="dim">Sign in with the dashboard password.</div>
<input type="password" name="password" autofocus autocomplete="current-password" placeholder="Password">
<button class="btn pri" type="submit">Sign in</button>__MSG__</form></body></html>"""


# ---------------------------------------------------------------- DB

_conn = None


def db():
    """One connection for the server (requests are served one at a time on it)."""
    global _conn
    if _conn is None:
        _conn = localdb.open_raw()
        localdb.refresh_all_jobs_view(_conn)
    return _conn


def tables():
    return {r[0] for r in db().execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}


def platforms():
    have = tables()
    return [p for p in localdb.PLATFORMS if f"{p}_jobs" in have]


def cols(table):
    return {r[1] for r in db().execute(f"PRAGMA table_info({table})")}


def active_profile(p):
    if f"{p}_app_meta" not in tables():
        return None
    r = db().execute(f"SELECT value FROM {p}_app_meta WHERE key='jobs_profile'").fetchone()
    return r[0] if r else None


def profiles_of(p):
    """[{id, name, email, active}] from the bot's data/profiles.json."""
    try:
        data = json.loads((ROOT / localdb.PLATFORMS[p] / "data" / "profiles.json").read_text(encoding="utf-8"))
    except Exception:
        return []
    in_db = active_profile(p)
    out = []
    for pr in data.get("profiles") or []:
        pe = pr.get("personal") or {}
        out.append({"id": pr.get("id"), "name": pr.get("name") or "Profile",
                    "email": pe.get("email") or ((pr.get("resume") or {}).get("basics") or {}).get("email") or "",
                    "active": pr.get("id") == (in_db or data.get("active"))})
    return out


def owned_sql(a="j"):
    """A jobs row that holds a profile's own state (profile_state.OWNED_SQL)."""
    ps = ",".join(f"'{s}'" for s in PROFILE_STATUSES)
    return (f"({a}.status IN ({ps}) OR ({a}.status='skipped' AND COALESCE({a}.note,'') NOT LIKE 'not remote%')"
            f" OR COALESCE({a}.resume_path,'') != '' OR {a}.applied_at IS NOT NULL)")


def job_select(p, pid=None):
    """One bot's jobs as the dashboard lists them, with the state of profile `pid`
    (None = the profile the bot uses now)."""
    c = cols(f"{p}_jobs")
    act = active_profile(p)
    pid = pid or act or ""

    def col(name, alt=None):
        if name in c:
            return f"j.{name}"
        return f"j.{alt}" if alt and alt in c else "NULL"
    if pid == act or f"{p}_profile_jobs" not in tables():
        state = ("j.status", "j.note", "j.status_at", "j.applied_at", col("resume_path"))
        join, params = "", []
    else:
        shared = f"CASE WHEN {owned_sql()} THEN 'ready' ELSE j.status END"
        state = (f"COALESCE(pj.status, {shared})", f"CASE WHEN pj.job_id IS NULL AND {owned_sql()} THEN NULL "
                 f"ELSE COALESCE(pj.note, CASE WHEN {owned_sql()} THEN NULL ELSE j.note END) END",
                 "pj.status_at", "pj.applied_at", "pj.resume_path")
        join, params = f" LEFT JOIN {p}_profile_jobs pj ON pj.profile=? AND pj.job_id=j.id", [pid]
    sql = (f"SELECT '{p}' AS platform, j.id AS id, COALESCE({col('company')}, {col('org')}) AS company, "
           f"j.title AS title, {col('location')} AS location, {col('workplace_type')} AS workplace_type, "
           f"{col('job_url')} AS job_url, {col('apply_url')} AS apply_url, {col('compensation')} AS compensation, "
           f"{state[0]} AS status, {state[1]} AS note, {state[2]} AS status_at, {state[3]} AS applied_at, "
           f"{state[4]} AS resume_path, {col('published_at')} AS published_at, {col('first_seen_at')} AS first_seen_at, "
           f"COALESCE({col('is_active')}, 1) AS is_active, COALESCE({col('relevant')}, 1) AS relevant, "
           f"{col('role')} AS role, '{pid}' AS profile_id FROM {p}_jobs j{join}")
    return sql, params


def page_args(q, per=50):
    page = max(1, int((q.get("page") or ["1"])[0] or 1))
    per = min(500, max(10, int((q.get("per") or [str(per)])[0] or per)))
    return page, per


def arg(q, k, d=""):
    return (q.get(k) or [d])[0]


def profile_names():
    out = {}
    for p in localdb.PLATFORMS:
        for pr in profiles_of(p):
            out[(p, pr["id"])] = pr["name"]
    return out


# ---------------------------------------------------------------- API: read

def api_meta(q):
    return {"platforms": [{"key": p, "name": NAMES[p], "profiles": profiles_of(p)} for p in platforms()],
            "statuses": STATUSES, "myStatuses": MY_STATUSES, "db": str(localdb.DB_PATH),
            "imported": (db().execute("SELECT value FROM autobid_meta WHERE key='supabase_import'").fetchone() or [None])[0]}


def _day(days_ago=0):
    return (datetime.now() - timedelta(days=days_ago)).strftime("%Y-%m-%d")


def api_summary(q):
    today = _day()
    out, daily = {}, {}
    ap = ",".join(f"'{s}'" for s in APPLIED)
    for p in platforms():
        c = cols(f"{p}_jobs")
        rel = "relevant=1" if "relevant" in c else "1"
        act = "is_active=1" if "is_active" in c else "1"
        r = db().execute(
            f"SELECT COUNT(*) total, SUM({act} AND {rel}) relevant, SUM(status='ready' AND {act} AND {rel}) ready, "
            f"SUM(status='needs_you') needs_you, SUM(status='failed') failed, SUM(status='new' AND {act} AND {rel}) new "
            f"FROM {p}_jobs").fetchone()
        # applied: every profile (the jobs table holds the active one, profile_jobs the others)
        sources = [f"SELECT status, applied_at FROM {p}_jobs"]
        if f"{p}_profile_jobs" in tables():
            sources.append(f"SELECT status, applied_at FROM {p}_profile_jobs")
        u = " UNION ALL ".join(sources)
        a = db().execute(f"SELECT COUNT(*) n, SUM(substr(applied_at,1,10)=?) today, "
                         f"SUM(status IN ('1Interview','2Interview','3Interview')) interviews, SUM(status='Offer') offers "
                         f"FROM ({u}) WHERE status IN ({ap})", (today,)).fetchone()
        res = db().execute("SELECT COUNT(*) n, SUM(substr(created_at,1,10)=?) today FROM resumes WHERE platform=?",
                           (today, p)).fetchone()
        act_p = active_profile(p)
        out[p] = {"name": NAMES[p], "jobs": r["total"] or 0, "relevant": r["relevant"] or 0, "ready": r["ready"] or 0,
                  "new": r["new"] or 0, "needs_you": r["needs_you"] or 0, "failed": r["failed"] or 0,
                  "applied": a["n"] or 0, "applied_today": a["today"] or 0, "interviews": a["interviews"] or 0,
                  "offers": a["offers"] or 0, "resumes": res["n"] or 0, "resumes_today": res["today"] or 0,
                  "profile": next((x["name"] for x in profiles_of(p) if x["id"] == act_p), "")}
        for d, n in db().execute(f"SELECT substr(applied_at,1,10) d, COUNT(*) FROM ({u}) WHERE status IN ({ap}) "
                                 f"AND applied_at >= ? GROUP BY d", (_day(13),)):
            daily.setdefault(d, {"applied": 0, "resumes": 0})["applied"] += n
    for d, n in db().execute("SELECT substr(created_at,1,10) d, COUNT(*) FROM resumes WHERE created_at >= ? GROUP BY d",
                             (_day(13),)):
        daily.setdefault(d, {"applied": 0, "resumes": 0})["resumes"] += n
    days = [{"day": _day(i), **daily.get(_day(i), {"applied": 0, "resumes": 0})} for i in range(13, -1, -1)]
    names = profile_names()
    recent = [dict(r) | {"profile": names.get((r["platform"], r["profile_id"]), r["profile_name"] or "")}
              for r in db().execute("SELECT id, platform, profile_id, profile_name, company, role, status, bot_status, "
                                    "created_at, updated_at, pdf_path FROM resumes ORDER BY COALESCE(updated_at, created_at) "
                                    "DESC LIMIT 12")]
    return {"bots": out, "days": days, "running": running(), "recent": recent}


def running():
    out = {p: {"tasks": [], "paused": False, "stopping": False} for p in localdb.PLATFORMS}
    for t in activity.current():
        out.setdefault(t["platform"], {"tasks": [], "paused": False, "stopping": False})["tasks"].append(t)
    for p, folder in localdb.PLATFORMS.items():
        d = ROOT / folder / "data"
        out[p]["paused"] = (d / "pause.flag").exists()
        out[p]["stopping"] = (d / "stop.flag").exists()
    return out


def api_jobs(q):
    plats = [p for p in platforms() if not arg(q, "platform") or p == arg(q, "platform")]
    prof = arg(q, "profile")                       # "<platform>:<profile id>" or ""
    if prof:
        pp, pid = prof.split(":", 1)
        plats = [p for p in plats if p == pp]
    parts, params = [], []
    for p in plats:
        s, ps = job_select(p, pid if prof else None)
        parts.append(s)
        params += ps
    if not parts:
        return {"rows": [], "total": 0, "counts": {}}
    where, wp = [], []
    if arg(q, "relevant", "1") == "1":
        where.append("relevant=1")
    if arg(q, "active", "1") == "1":
        where.append("is_active=1")
    text = arg(q, "q").strip()
    if text:
        where.append("(title LIKE ? OR company LIKE ? OR location LIKE ?)")
        wp += [f"%{text}%"] * 3
    posted = arg(q, "posted")
    if posted:
        where.append("substr(COALESCE(NULLIF(published_at,''), first_seen_at),1,10) >= ?")
        wp.append(_day(int(posted)))
    if arg(q, "applied") == "today":
        where.append("substr(applied_at,1,10) = ?")
        wp.append(_day())
    base = " UNION ALL ".join(f"SELECT * FROM ({s})" for s in parts)
    w = f" WHERE {' AND '.join(where)}" if where else ""
    counts = {r[0]: r[1] for r in db().execute(f"SELECT status, COUNT(*) FROM ({base}){w} GROUP BY status", params + wp)}
    status = arg(q, "status")
    if status == "applied+":
        where.append(f"status IN ({','.join('?' * len(APPLIED))})")
        wp += list(APPLIED)
    elif status:
        where.append("status = ?")
        wp.append(status)
    w = f" WHERE {' AND '.join(where)}" if where else ""
    order = {"posted": "COALESCE(NULLIF(published_at,''), first_seen_at) DESC",
             "applied": "applied_at DESC", "status": "status_at DESC",
             "company": "company COLLATE NOCASE, title"}.get(arg(q, "sort"), "COALESCE(NULLIF(published_at,''), first_seen_at) DESC")
    total = db().execute(f"SELECT COUNT(*) FROM ({base}){w}", params + wp).fetchone()[0]
    page, per = page_args(q)
    rows = db().execute(
        f"SELECT x.*, (SELECT r.id FROM resumes r WHERE r.platform=x.platform AND r.job_id=x.id "
        f"AND r.profile_id=x.profile_id ORDER BY r.id DESC LIMIT 1) AS resume_row "
        f"FROM ({base}) x{w} ORDER BY {order} LIMIT ? OFFSET ?", params + wp + [per, (page - 1) * per]).fetchall()
    names = profile_names()
    return {"rows": [dict(r) | {"profile": names.get((r["platform"], r["profile_id"]), "")} for r in rows],
            "total": total, "counts": counts, "page": page, "per": per}


def api_job(q):
    p, jid = arg(q, "platform"), arg(q, "id")
    if p not in platforms():
        raise ValueError("unknown bot")
    j = db().execute(f"SELECT * FROM {p}_jobs WHERE id=?", (jid,)).fetchone()
    if not j:
        raise ValueError("job not found")
    job = {k: j[k] for k in j.keys() if k not in ("description_html", "raw", "sync_hash")}
    try:
        import roles
        if job.get("role"):
            job["role"] = roles.NAMES.get(job["role"], "Not sorted yet" if job["role"] == roles.UNCLEAR else job["role"])
    except Exception:
        pass
    qs = []
    if f"{p}_questions" in tables():
        qc = cols(f"{p}_questions")
        sel = ", ".join(c for c in ("title", "type", "required", "answer", "prepared", "options") if c in qc)
        order = "position" if "position" in qc else "rowid"
        qs = [dict(r) for r in db().execute(f"SELECT {sel} FROM {p}_questions WHERE job_id=? ORDER BY {order}", (jid,))]
    names = profile_names()
    act = active_profile(p)
    states = []
    for pr in profiles_of(p):
        if pr["id"] == act:
            st = {"status": j["status"], "note": j["note"], "applied_at": j["applied_at"]}
        else:
            r = None
            if f"{p}_profile_jobs" in tables():
                r = db().execute(f"SELECT status, note, applied_at FROM {p}_profile_jobs WHERE profile=? AND job_id=?",
                                 (pr["id"], jid)).fetchone()
            st = dict(r) if r else {"status": "ready" if j["status"] in PROFILE_STATUSES else j["status"], "note": None, "applied_at": None}
        states.append({"profile_id": pr["id"], "profile": pr["name"], "active": pr["id"] == act, **st})
    res = [dict(r) | {"profile": names.get((p, r["profile_id"]), r["profile_name"] or "")}
           for r in db().execute("SELECT id, profile_id, profile_name, status, bot_status, created_at, pdf_path, ai_provider, "
                                 "ai_model FROM resumes WHERE platform=? AND job_id=? ORDER BY id DESC", (p, jid))]
    return {"job": job, "questions": qs, "states": states, "resumes": res}


def resume_filters(q):
    where, wp = [], []
    for k in ("platform", "status"):
        if arg(q, k):
            where.append(f"{k}=?")
            wp.append(arg(q, k))
    if arg(q, "profile"):
        p, pid = arg(q, "profile").split(":", 1)
        where.append("platform=? AND profile_id=?")
        wp += [p, pid]
    if arg(q, "bot_status"):
        where.append("bot_status=?")
        wp.append(arg(q, "bot_status"))
    text = arg(q, "q").strip()
    if text:
        where.append("(company LIKE ? OR role LIKE ? OR location LIKE ?)")
        wp += [f"%{text}%"] * 3
    if arg(q, "from"):
        where.append("substr(created_at,1,10) >= ?")
        wp.append(arg(q, "from"))
    if arg(q, "to"):
        where.append("substr(created_at,1,10) <= ?")
        wp.append(arg(q, "to"))
    return (f" WHERE {' AND '.join(where)}" if where else ""), wp


RESUME_LIST_COLS = ("id, platform, job_id, profile_id, profile_name, profile_email, company, role, location, salary, "
                    "job_link, template, pdf_path, resume_dir, cover_letter_path, status, bot_status, note, applied_at, "
                    "ai_provider, ai_model, source, created_at, updated_at")


def api_resumes(q):
    w, wp = resume_filters(q)
    total = db().execute(f"SELECT COUNT(*) FROM resumes{w}", wp).fetchone()[0]
    page, per = page_args(q)
    rows = db().execute(f"SELECT {RESUME_LIST_COLS} FROM resumes{w} ORDER BY COALESCE(created_at, updated_at) DESC, id DESC "
                        f"LIMIT ? OFFSET ?", wp + [per, (page - 1) * per]).fetchall()
    names = profile_names()
    counts = {r[0] or "": r[1] for r in db().execute(f"SELECT bot_status, COUNT(*) FROM resumes{w} GROUP BY bot_status", wp)}
    return {"rows": [dict(r) | {"profile": names.get((r["platform"], r["profile_id"]), r["profile_name"] or ""),
                                "has_pdf": bool(r["pdf_path"]) and Path(r["pdf_path"]).exists()} for r in rows],
            "total": total, "page": page, "per": per, "counts": counts}


def _files(row):
    pdf = Path(row["pdf_path"] or "")
    folder = Path(row["resume_dir"] or "") if row["resume_dir"] else (pdf.parent if pdf.name else None)
    docx = None
    if pdf.name:
        cand = pdf.with_suffix(".docx")
        docx = cand if cand.exists() else None
    if not docx and folder and folder.is_dir():
        docx = next(iter(sorted(folder.glob("*_Resume.docx"))), None) or next(iter(sorted(folder.glob("*.docx"))), None)
    return {"pdf": pdf if pdf.name and pdf.exists() else None, "docx": docx,
            "folder": folder if folder and folder.is_dir() else None,
            "cover": Path(row["cover_letter_path"]) if row["cover_letter_path"] and Path(row["cover_letter_path"]).exists() else None}


def api_resume(q):
    r = db().execute("SELECT * FROM resumes WHERE id=?", (int(arg(q, "id") or 0),)).fetchone()
    if not r:
        raise ValueError("resume not found")
    d = dict(r)
    try:
        d["resume_json"] = json.loads(d["resume_json"]) if d["resume_json"] else None
    except Exception:
        pass
    f = _files(r)
    d["files"] = {k: str(v) if v else "" for k, v in f.items()}
    d["profile"] = profile_names().get((r["platform"], r["profile_id"]), r["profile_name"] or "")
    return d


def api_export(q):
    w, wp = resume_filters(q)
    rows = db().execute(f"SELECT {RESUME_LIST_COLS} FROM resumes{w} ORDER BY created_at DESC", wp).fetchall()
    buf = io.StringIO()
    out = csv.writer(buf)
    out.writerow(rows[0].keys() if rows else RESUME_LIST_COLS.replace(" ", "").split(","))
    for r in rows:
        out.writerow(list(r))
    return buf.getvalue()


# ---------------------------------------------------------------- API: change

def set_status(body):
    p, jid, status = body.get("platform"), body.get("id"), body.get("status")
    note = body.get("note")
    pid = body.get("profile") or active_profile(p) or ""
    if p not in platforms() or status not in STATUSES:
        raise ValueError("bad bot or status")
    t = now()
    applied_t = t if status in APPLIED else None
    c = db()
    with _lock:
        if pid == active_profile(p) or f"{p}_profile_jobs" not in tables():
            sets = "status=?, note=?, applied_at=COALESCE(applied_at, ?)" + (", status_at=?" if "status_at" in cols(f"{p}_jobs") else "")
            vals = [status, note, applied_t] + ([t] if "status_at" in cols(f"{p}_jobs") else [])
            n = c.execute(f"UPDATE {p}_jobs SET {sets} WHERE id=?", vals + [jid]).rowcount
            if not n:
                raise ValueError("job not found")
        else:
            c.execute(f"INSERT INTO {p}_profile_jobs (profile, job_id, status, status_at, note, applied_at) VALUES (?,?,?,?,?,?) "
                      f"ON CONFLICT(profile, job_id) DO UPDATE SET status=excluded.status, status_at=excluded.status_at, "
                      f"note=excluded.note, applied_at=COALESCE({p}_profile_jobs.applied_at, excluded.applied_at)",
                      (pid, jid, status, t, note, applied_t))
        c.execute("UPDATE resumes SET bot_status=?, status=?, note=?, applied_at=COALESCE(applied_at, ?), updated_at=? "
                  "WHERE platform=? AND job_id=? AND profile_id=?",
                  (BOT_STATUS_WORD.get(status, status), "applied" if status in APPLIED else "generated", note,
                   applied_t, t, p, jid, pid))
        c.commit()
    return {"ok": True}


def open_file(body):
    r = db().execute("SELECT * FROM resumes WHERE id=?", (int(body.get("id") or 0),)).fetchone()
    if not r:
        raise ValueError("resume not found")
    f = _files(r).get(body.get("what") or "pdf")
    if not f:
        raise ValueError("that file is not on this computer any more")
    if sys.platform == "win32":
        os.startfile(str(f))                        # noqa: S606 - a path from the DB, opened locally
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(f)])
    return {"ok": True}


def file_of(q):
    """The resume's PDF / Word / cover letter as a download (remote mode: it is on the bot computer)."""
    r = db().execute("SELECT * FROM resumes WHERE id=?", (int(arg(q, "id") or 0),)).fetchone()
    if not r:
        raise ValueError("resume not found")
    what = arg(q, "what", "pdf")
    if what not in ("pdf", "docx", "cover"):
        raise ValueError("only the PDF, Word file or cover letter can be downloaded")
    f = _files(r).get(what)
    if not f:
        raise ValueError("that file is not on the bot computer any more")
    return f


def delete_resume(body):
    with _lock:
        db().execute("DELETE FROM resumes WHERE id=?", (int(body.get("id") or 0),))
        db().commit()
    return {"ok": True}


def bot_flag(body):
    p, flag = body.get("platform"), body.get("flag")
    if p not in localdb.PLATFORMS:
        raise ValueError("unknown bot")
    d = ROOT / localdb.PLATFORMS[p] / "data"
    d.mkdir(parents=True, exist_ok=True)
    if flag == "pause":
        (d / "pause.flag").write_text("dashboard")
    elif flag == "continue":
        (d / "pause.flag").unlink(missing_ok=True)
    elif flag == "stop":
        (d / "stop.flag").write_text("dashboard")
    elif flag == "clear_stop":
        (d / "stop.flag").unlink(missing_ok=True)
    else:
        raise ValueError("unknown action")
    return {"ok": True, "running": running()}


def open_app(body):
    p = body.get("platform")
    if p not in localdb.PLATFORMS:
        raise ValueError("unknown bot")
    folder = ROOT / localdb.PLATFORMS[p]
    exe = sys.executable
    if sys.platform == "win32" and exe.lower().endswith("python.exe") and Path(exe[:-10] + "pythonw.exe").exists():
        exe = exe[:-10] + "pythonw.exe"               # no console window
    subprocess.Popen([exe, "app.py"], cwd=folder)
    return {"ok": True}


GET = {"/api/meta": api_meta, "/api/summary": api_summary, "/api/jobs": api_jobs, "/api/job": api_job,
       "/api/resumes": api_resumes, "/api/resume": api_resume}
POST = {"/api/job/status": set_status, "/api/resume/open": open_file, "/api/resume/delete": delete_resume,
        "/api/bot/flag": bot_flag, "/api/bot/open": open_app}
STATIC = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8")}


class Handler(BaseHTTPRequestHandler):
    server_version = "AutoBidDashboard"

    def log_message(self, fmt, *args):
        pass                                          # quiet console

    def _local(self):
        """Opened on this computer (no password needed)."""
        host = (self.headers.get("Host") or "").split(":")[0]
        # Host check also blocks DNS-rebinding pages
        return self.client_address[0] in ("127.0.0.1", "::1") and host in ("127.0.0.1", "localhost")

    def _session(self):
        import time
        from http.cookies import SimpleCookie
        c = SimpleCookie(self.headers.get("Cookie") or "")
        v = c["ab_session"].value if "ab_session" in c else ""
        exp = SESSIONS.get(v)
        if exp and exp > time.time():
            return v
        return None

    def _authed(self):
        return self._local() or (REMOTE and self._session() is not None)

    def _login(self):
        import time
        ip = self.client_address[0]
        if _blocked(ip):
            return self._send(429, LOGIN_PAGE.replace("__MSG__", '<div class="dim" style="color:#f87171">Too many wrong passwords. Try again in 15 minutes.</div>'), "text/html; charset=utf-8")
        n = int(self.headers.get("Content-Length") or 0)
        form = parse_qs(self.rfile.read(min(n, 4096)).decode("utf-8", "replace"))
        if check_password(arg(form, "password")):
            tok = secrets.token_urlsafe(32)
            SESSIONS[tok] = time.time() + SESSION_DAYS * 86400
            FAILS.pop(ip, None)
            self.send_response(303)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", f"ab_session={tok}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_DAYS * 86400}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        FAILS.setdefault(ip, []).append(time.time())
        time.sleep(1)
        return self._send(401, LOGIN_PAGE.replace("__MSG__", '<div class="dim" style="color:#f87171">Wrong password.</div>'), "text/html; charset=utf-8")

    def _logout(self):
        SESSIONS.pop(self._session() or "", None)
        self.send_response(303)
        self.send_header("Location", "/login")
        self.send_header("Set-Cookie", "ab_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        data = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body, default=str)).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if REMOTE and u.path == "/login":
            return self._send(200, LOGIN_PAGE.replace("__MSG__", ""), "text/html; charset=utf-8")
        if REMOTE and u.path == "/logout":
            return self._logout()
        if REMOTE and u.path == "/style.css":
            pass                                      # the sign-in page needs it
        elif not self._authed():
            if REMOTE and u.path == "/":
                self.send_response(303)
                self.send_header("Location", "/login")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return self._send(401 if REMOTE else 403, {"error": "sign in first" if REMOTE else "local only"})
        try:
            if u.path in STATIC:
                name, ctype = STATIC[u.path]
                text = (WEB / name).read_text(encoding="utf-8")
                if name == "index.html":
                    text = text.replace("__TOKEN__", TOKEN).replace("__REMOTE__", "false" if self._local() else "true")
                return self._send(200, text, ctype)
            if u.path == "/api/file":
                with _lock:
                    f = file_of(q)
                ctype = {".pdf": "application/pdf", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}.get(f.suffix.lower(), "application/octet-stream")
                disp = "inline" if f.suffix.lower() == ".pdf" else "attachment"
                return self._send(200, f.read_bytes(), ctype, {"Content-Disposition": f'{disp}; filename="{f.name}"'})
            if u.path == "/api/export.csv":
                if arg(q, "token") != TOKEN:
                    return self._send(403, {"error": "bad token"})
                return self._send(200, api_export(q), "text/csv; charset=utf-8",
                                  {"Content-Disposition": f'attachment; filename="autobid-resumes-{_day()}.csv"'})
            if u.path in GET:
                with _lock:
                    return self._send(200, GET[u.path](q))
            return self._send(404, {"error": "not found"})
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        except Exception as e:
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def do_POST(self):
        u = urlparse(self.path)
        if REMOTE and u.path == "/login":
            return self._login()
        if not self._authed() or self.headers.get("X-Token") != TOKEN:
            return self._send(403, {"error": "sign in first" if REMOTE else "local only"})
        if u.path in ("/api/resume/open", "/api/bot/open") and not self._local():
            return self._send(400, {"error": "that opens on the bot computer; use the download buttons"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            if u.path in POST:
                with _lock:
                    return self._send(200, POST[u.path](body))
            return self._send(404, {"error": "not found"})
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        except Exception as e:
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})


def main():
    ap = argparse.ArgumentParser(description="AutoBid dashboard (local web page)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--remote", action="store_true",
                    help="let other computers open it (http://<this computer's address>:<port>/), with a password")
    ap.add_argument("--set-password", action="store_true", help="set the password for --remote, then exit")
    args = ap.parse_args()
    global REMOTE
    if args.set_password:
        ask_password()
        return
    if args.remote:
        REMOTE = True
        if not has_password():
            print("Remote mode needs a password (other computers sign in with it).")
            ask_password()
    # bots not started since the switch to one DB: move their old job files in now
    for p, folder in localdb.PLATFORMS.items():
        if (ROOT / folder / "data" / localdb.OLD_FILES[p]).exists():
            try:
                localdb.connect(p).close()
            except Exception as e:
                print(f"! {folder}: old job file not moved yet ({str(e)[:160]})")
    db()
    srv = ThreadingHTTPServer(("0.0.0.0" if REMOTE else "127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"AutoBid dashboard: {url}\nDB: {localdb.DB_PATH}\nPress Ctrl+C to stop.")
    if REMOTE:
        print(f"Remote mode: other computers open http://<this computer's public IP>:{args.port}/ and sign in "
              f"with the dashboard password. Port {args.port} must be open in the firewall.")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
