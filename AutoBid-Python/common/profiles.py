"""Profiles of ONE bot: every candidate you bid for, and which one is active.

    AutoBid-Python/Ashbyhq/data/profiles.json      (Greenhouse/…, Wellfound/…)
    {
      "active": "<profile id>",
      "profiles": [
        {
          "id": "p-…", "name": "Kevin Burgess", "created_at": …, "updated_at": …,
          "personal": {name, email, phone, linkedin, …}      the form answers (profile_fields.py)
          "resume":   {basics, work, education, skills, …}   the base resume the AI tailors;
                      work[] may also hold "industry" and "stack" (not printed: evidence for
                      the resume writer)
          "prefs":    {template, file_base, stack_mode, instructions}
          "browser":  ""  -> the bot's own Chrome folders; else a suffix for this profile's own
                      folders (Wellfound account / Greenhouse mailbox belong to one person)
        }, …
      ]
    }

Everything that reads "My profile" (autobid_qbank.fetch_profile) or the base resume /
template (resume_settings.load) gets the ACTIVE profile. Job statuses are kept per profile
in the bot's job DB (profile_state.py), so a job applied for one profile is still open
for the others.

The first time, the file is made from this bot's earlier My profile (data/answer_bank.json)
and base resume (resume_settings-<bot>.json), so nothing is lost.
"""
from __future__ import annotations

import copy
import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOT_DIRS = {"ashby": "Ashbyhq", "ashbyhq": "Ashbyhq", "greenhouse": "Greenhouse", "wellfound": "Wellfound"}
FILE_NAME = "profiles.json"

STACK_MODES = {
    "strict": "Strict: each job keeps to the technologies listed in its stack",
    "adjacent": "Adjacent: close equivalents of the listed stack are allowed when the JD asks for them (default)",
}
DEFAULT_PREFS = {"template": "kevin", "file_base": "", "stack_mode": "adjacent", "instructions": ""}

_lock = threading.Lock()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _bot(bot=None):
    b = (bot or os.environ.get("AUTOBID_BOT") or "").strip().lower()
    if b not in BOT_DIRS:
        raise RuntimeError(f"unknown bot {b!r} for profiles (AUTOBID_BOT not set?)")
    return "ashby" if b == "ashbyhq" else b


def path(bot=None) -> Path:
    return ROOT / BOT_DIRS[_bot(bot)] / "data" / FILE_NAME


def new_id():
    return "p-" + uuid.uuid4().hex[:10]


def file_base_for(name):
    return re.sub(r"[^A-Za-z0-9]+", "", str(name or "")) or "Resume"


def slug(name):
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(name or "")).strip("_")
    return s[:40] or "profile"


def empty_resume():
    return {"basics": {"name": "", "label": "", "email": "", "phone": "",
                       "location": {"city": "", "region": "", "countryCode": "US"},
                       "profiles": [], "summary": ""},
            "work": [], "skills": [], "education": [],
            "languages": [{"language": "English", "fluency": "Native"}]}


def empty_profile(name="New profile"):
    import profile_fields as pf
    t = _now()
    return {"id": new_id(), "name": name, "created_at": t, "updated_at": t,
            "personal": dict(pf.DEFAULT_PROFILE), "resume": empty_resume(),
            "prefs": dict(DEFAULT_PREFS), "browser": ""}


# ------------------------------------------------------------------ first start

def _seed(bot):
    """This bot's earlier My profile + base resume become profile #1."""
    p = empty_profile()
    bot_dir = ROOT / BOT_DIRS[bot]
    try:
        bank = json.loads((bot_dir / "data" / "answer_bank.json").read_text(encoding="utf-8"))
        p["personal"].update({k: "" if v is None else str(v)
                              for k, v in (bank.get("profile") or {}).items()})
    except Exception:
        pass
    try:
        rs = json.loads((ROOT / f"resume_settings-{bot}.json").read_text(encoding="utf-8"))
        if isinstance(rs.get("base_resume"), dict) and rs["base_resume"].get("basics"):
            p["resume"] = rs["base_resume"]
        for k in ("template", "file_base"):
            if rs.get(k):
                p["prefs"][k] = rs[k]
    except Exception:
        pass
    pe = p["personal"]
    p["name"] = (pe.get("name") or ((p["resume"].get("basics") or {}).get("name")) or "My profile").strip()
    return {"active": p["id"], "profiles": [p]}


# ------------------------------------------------------------------ the file

def _read(bot):
    f = path(bot)
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = _seed(bot)
        _write(bot, data)
        print(f"  {BOT_DIRS[bot]}: made {FILE_NAME} with your current profile "
              f"\"{data['profiles'][0]['name']}\"")
    except Exception as e:
        raise RuntimeError(f"{f} is not valid JSON ({e}); fix it or restore a backup") from e
    if not data.get("profiles"):
        data = _seed(bot)
    ids = [p["id"] for p in data["profiles"]]
    if data.get("active") not in ids:
        data["active"] = ids[0]
    for p in data["profiles"]:
        p.setdefault("personal", {})
        p.setdefault("resume", empty_resume())
        p["prefs"] = {**DEFAULT_PREFS, **(p.get("prefs") or {})}
        p.setdefault("browser", "")
    return data


def _write(bot, data):
    f = path(bot)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, f)


def _change(bot, fn):
    bot = _bot(bot)
    with _lock:
        data = _read(bot)
        out = fn(data)
        _write(bot, data)
        return out


# ------------------------------------------------------------------ reading

def all_profiles(bot=None):
    return copy.deepcopy(_read(_bot(bot))["profiles"])


def active_id(bot=None):
    return _read(_bot(bot))["active"]


def get(pid, bot=None):
    for p in _read(_bot(bot))["profiles"]:
        if p["id"] == pid:
            return copy.deepcopy(p)
    return None


def active(bot=None):
    data = _read(_bot(bot))
    return copy.deepcopy(next(p for p in data["profiles"] if p["id"] == data["active"]))


def primary_id(bot=None):
    """The profile your jobs belonged to before profiles existed (owns the old shared
    statuses in the job DB): the first one with the bot's own browser folders."""
    ps = _read(_bot(bot))["profiles"]
    return next((p["id"] for p in ps if not p.get("browser")), ps[0]["id"])


def email_of(p):
    return str(((p or {}).get("personal") or {}).get("email") or "").strip().lower()


# ------------------------------------------------------------------ writing

def save(profile, bot=None):
    """Add or replace a profile (by id). Returns the saved copy."""
    p = copy.deepcopy(profile)
    p.setdefault("id", new_id())
    p["name"] = str(p.get("name") or "").strip() or "Profile"
    p["updated_at"] = _now()
    p["prefs"] = {**DEFAULT_PREFS, **(p.get("prefs") or {})}
    if not str(p["prefs"].get("file_base") or "").strip():
        p["prefs"]["file_base"] = file_base_for(p["personal"].get("name") or p["name"])
    p["prefs"]["file_base"] = re.sub(r'[<>:"/\\|?*]+', "", p["prefs"]["file_base"]).strip() or "Resume"

    def apply(data):
        for i, q in enumerate(data["profiles"]):
            if q["id"] == p["id"]:
                p.setdefault("created_at", q.get("created_at") or _now())
                data["profiles"][i] = p
                return
        p.setdefault("created_at", _now())
        if p.get("browser") is None or (p.get("browser") == "" and data["profiles"]):
            p["browser"] = "-" + slug(p["name"]).lower() + "-" + p["id"][-4:]
        data["profiles"].append(p)
    _change(bot, apply)
    return copy.deepcopy(p)


def update_personal(values, bot=None):
    """Change fields of the ACTIVE profile's personal info (only the given keys)."""
    def apply(data):
        p = next(q for q in data["profiles"] if q["id"] == data["active"])
        for k, v in (values or {}).items():
            p["personal"][k] = "" if v is None else str(v)
        p["updated_at"] = _now()
    _change(bot, apply)


def update_active(fields, bot=None):
    """Change top-level parts of the ACTIVE profile, e.g. {"resume": {...}, "prefs": {...}}."""
    def apply(data):
        p = next(q for q in data["profiles"] if q["id"] == data["active"])
        for k, v in fields.items():
            if k == "prefs":
                p["prefs"] = {**p["prefs"], **v}
            else:
                p[k] = v
        p["updated_at"] = _now()
    _change(bot, apply)


def set_active(pid, bot=None):
    def apply(data):
        if pid not in [p["id"] for p in data["profiles"]]:
            raise KeyError(f"no profile {pid}")
        data["active"] = pid
    _change(bot, apply)


def delete(pid, bot=None):
    def apply(data):
        if len(data["profiles"]) <= 1:
            raise ValueError("the last profile cannot be deleted")
        data["profiles"] = [p for p in data["profiles"] if p["id"] != pid]
        if data["active"] == pid:
            data["active"] = data["profiles"][0]["id"]
    _change(bot, apply)


def duplicate(pid, bot=None):
    src = get(pid, bot)
    if not src:
        raise KeyError(f"no profile {pid}")
    p = copy.deepcopy(src)
    p.update({"id": new_id(), "name": f"{src['name']} (copy)", "browser": None})
    p.pop("created_at", None)
    return save(p, bot)


# ------------------------------------------------------------------ import / export

def import_json(data, bot=None):
    """A profile exported here or by the Chrome extension ({name, personal, resume, prefs}),
    or a bare JSON Resume ({basics, work, …}). Returns the saved profile (not active yet)."""
    import profile_fields as pf
    if isinstance(data, str):
        data = json.loads(data)
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    p = empty_profile()
    if data.get("resume") or data.get("personal"):
        p["resume"] = {**p["resume"], **(data.get("resume") or {})}
        p["personal"].update(pf.from_extension(data.get("personal") or {}))
        prefs = data.get("prefs") or {}
        p["prefs"].update({k: prefs[k] for k in DEFAULT_PREFS if prefs.get(k)})
        if prefs.get("stackMode"):
            p["prefs"]["stack_mode"] = prefs["stackMode"]
        p["name"] = data.get("name") if isinstance(data.get("name"), str) else ""
    elif data.get("basics") or data.get("work"):
        p["resume"] = {**p["resume"], **data}
    else:
        raise ValueError("not a profile: expected {personal, resume} or a JSON Resume with basics and work")
    b = p["resume"].get("basics") or {}
    pe = p["personal"]
    for k in ("name", "email", "phone"):
        if b.get(k) and not pe.get(k):
            pe[k] = b[k]
    loc = b.get("location") or {}
    if loc.get("city") and not pe.get("city"):
        pe["city"], pe["state"] = loc.get("city", ""), loc.get("region", "")
    p["name"] = p["name"] or pe.get("name") or b.get("name") or "Imported profile"
    p["browser"] = None
    return save(sync_basics(p), bot)


def export_json(pid, bot=None):
    p = get(pid, bot)
    return {k: p[k] for k in ("name", "personal", "resume", "prefs")}


# ------------------------------------------------------------------ helpers

_DEGREES = [("Doctorate", r"ph\.?\s?d|doctor"),
            ("Master's", r"master|mba|\bm\.?s\.?c?\b|\bm\.?a\.?\b|\bm\.?eng"),
            ("Bachelor's", r"bachelor|\bb\.?s\.?c?\b|\bb\.?a\.?\b|\bb\.?eng"),
            ("Associate", r"associate")]


def _rank(e):
    for i, (_, rx) in enumerate(_DEGREES):
        if re.search(rx, e.get("studyType") or "", re.I):
            return i
    return len(_DEGREES)


def sync_basics(p):
    """Keep the resume header and the form answers in step, like the Chrome extension:
    empty resume name / email / phone / city come from the personal info and back; the
    education form answers (school, degree, major, year) come from the Education list."""
    pe = p.setdefault("personal", {})
    r = p.setdefault("resume", empty_resume())
    b = r.setdefault("basics", {})
    full = pe.get("name") or " ".join(x for x in (pe.get("first_name"), pe.get("last_name")) if x)
    b["name"] = b.get("name") or full or ""
    b["email"] = b.get("email") or pe.get("email") or ""
    b["phone"] = b.get("phone") or pe.get("phone") or ""
    loc = b.setdefault("location", {})
    loc["city"] = loc.get("city") or pe.get("city") or ""
    loc["region"] = loc.get("region") or pe.get("state") or ""
    if not b.get("profiles") and pe.get("linkedin"):
        b["profiles"] = [{"network": "LinkedIn", "url": pe["linkedin"]}]
    for k in ("name", "email", "phone"):
        if not pe.get(k) and b.get(k):
            pe[k] = b[k]
    r["education"] = [e for e in (r.get("education") or []) if isinstance(e, dict)
                      and (e.get("institution") or e.get("studyType") or e.get("area"))]
    if r["education"]:
        top = sorted(r["education"], key=lambda e: (_rank(e), -int((e.get("endDate") or "0")[:4] or 0)))[0]
        level = next((n for n, rx in _DEGREES if re.search(rx, top.get("studyType") or "", re.I)), "")
        pe.setdefault("school", "")
        pe["school"] = pe["school"] or top.get("institution") or ""
        pe["degree"] = pe.get("degree") or level or top.get("studyType") or ""
        pe["major"] = pe.get("major") or top.get("area") or ""
        m = re.match(r"\d{4}", top.get("endDate") or "")
        pe["graduation_year"] = pe.get("graduation_year") or (m.group(0) if m else "")
    work = [w for w in (r.get("work") or []) if isinstance(w, dict)]
    if work:
        cur = work[0]
        pe["current_company"] = pe.get("current_company") or cur.get("name") or ""
        pe["current_title"] = pe.get("current_title") or cur.get("position") or ""
        if not pe.get("years_experience"):
            starts = [s for s in (_ym(w.get("startDate")) for w in work) if s]
            if starts:
                pe["years_experience"] = str(max(0, (_ym(None) - min(starts)) // 12))
    return p


def _ym(d):
    if not d:
        n = datetime.now()
        return n.year * 12 + n.month - 1
    m = re.match(r"(\d{4})(?:-(\d{1,2}))?", str(d))
    return int(m.group(1)) * 12 + (int(m.group(2)) - 1 if m.group(2) else 0) if m else None


def check_resume(base):
    """A problem text, or None when the base resume JSON can be used."""
    if not isinstance(base, dict):
        return "the base resume must be a JSON object { ... }"
    basics = base.get("basics")
    if not isinstance(basics, dict) or not str(basics.get("name") or "").strip():
        return 'it needs "basics" with the candidate\'s "name"'
    if not isinstance(base.get("work"), list) or not base["work"]:
        return 'it needs "work": [ ... ] with at least one job'
    return None
