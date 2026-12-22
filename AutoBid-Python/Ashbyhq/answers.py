"""Answer bank: answer each distinct REQUIRED Ashby question ONCE, reuse it on every job.

Only required questions are collected and filled. Optional ones (LinkedIn when it
is optional, the Diversity Survey, ...) are left empty.

The same question ("Will you now or in the future require sponsorship...",
the Diversity Survey, ...) appears on many jobs with a different field id each time,
so answers are matched by question text + type.

The bank and your profile are stored in this bot's own file, data/answer_bank.json
(not shared with the other bots).

Usage:
    python answers.py              # add new questions from the DB to the bank, show coverage
    python answers.py <job-id>     # preview how one job's form would be autofilled
    python answers.py --import-backup path/to/autobid_questions.json
                                   # fill EMPTY answers on this Supabase from a backup
                                   # (match by key or same question text + type; never overwrite)

Workflow:
    1. python collect.py
    2. python answers.py           -> adds new questions to the bank in Supabase
    3. in the desktop app's Answers tab, fill "My profile" and answer the questions
    4. python answers.py           -> shows how many jobs can now be filled fully
"""
import csv
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import db
from config import BASE_DIR, TAILORED_RESUME
import autobid_qbank as qbank
import profile_fields as pf

PLATFORM = "ashby"                       # autobid_questions.platform for this bot
LEGACY_PATH = BASE_DIR / "answers.json"  # old local bank: imported into Supabase once
STORAGE_NAME = "this bot's answer bank (data/answer_bank.json)"
TAILORED_PLACEHOLDER = "<tailored resume>"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DEFAULT_PROFILE = {
    "name": "",
    "email": "",
    "phone": "",
    "linkedin": "",
    "github": "",
    "website": "",
    "location": "",          # e.g. "Austin, Texas, United States"
    "resume_file": "",       # only used when TAILORED_RESUME = False in config.py
}
# every bot asks for the same My profile fields (common/profile_fields.py), plus its own
DEFAULT_PROFILE = {**pf.DEFAULT_PROFILE, **DEFAULT_PROFILE}

# Questions answered straight from "profile" (never listed in the bank).
PROFILE_BY_PATH = {
    "_systemfield_name": "name",
    "_systemfield_email": "email",
    "_systemfield_phone": "phone",
    "_systemfield_location": "location",
    "_systemfield_resume": "resume_file",
}
PROFILE_BY_TITLE = [  # (regex on question title, profile key) for plain text fields
    (r"^linked ?in( profile| url)?$", "linkedin"),
    (r"^github( profile| url)?$", "github"),
    (r"^(personal )?(website|portfolio)( url)?$", "website"),
    (r"^(phone|phone number|mobile)$", "phone"),
    (r"^(full )?name$", "name"),
    (r"^e-?mail( address)?$", "email"),
]

# Question types that are answered with a free-form text by the bid step (AI) when
# no saved answer exists.
TEXT_TYPES = {"String", "LongText"}


def profile_key(q):
    if q["path"] in PROFILE_BY_PATH:
        return PROFILE_BY_PATH[q["path"]]
    if q["type"] == "Location":       # a place picker: always the profile's own location
        return "location"
    if q["type"] in ("String", "Email", "Phone"):
        title = q["title"].strip().lower().rstrip("?:*").strip()
        for pattern, key in PROFILE_BY_TITLE:
            if re.match(pattern, title):
                return key
    return _pf_match(q)

def _pf_match(q):
    """The shared My profile rules (common/profile_fields.py) for any question shape."""
    if isinstance(q, dict):
        title, qtype = q.get("title") or q.get("question") or "", q.get("type") or ""
    else:
        keys = q.keys()
        title = (q["title"] if "title" in keys else "") or ""
        qtype = (q["type"] if "type" in keys else "") or ""
    return pf.match(title, qtype)


def profile_answer(q, profile):
    """(profile key, value) when My profile answers this question, else (None, None).
    An empty profile field leaves the question to the answer bank / the AI, except the
    core ones (name, email, phone, resume): a form is never sent without them."""
    pkey = profile_key(q)
    if not pkey:
        return None, None
    raw = pf.value(profile, pkey) if pkey in pf.DEFAULT_PROFILE else (profile or {}).get(pkey)
    if _is_empty(raw) and pkey not in pf.CORE:
        return None, None
    return pkey, raw



try:
    from start_date import is_start_date_question, start_date_answer
except ImportError:
    def is_start_date_question(_title):
        return False

    def start_date_answer(_q=None):
        return None


# ---------------------------------------------------------------- storage: this bot only
# The bank + My profile live in Ashbyhq/data/answer_bank.json (common/autobid_qbank.py), not
# shared with the other bots. The first time, the old shared Supabase bank is copied in.
# An old local answers.json is imported once, then renamed.

META_FIELDS = ("question", "type", "form", "note", "choices", "asked_in_jobs")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sort(questions):
    """Survey last; within a form, most common questions first."""
    return sorted(questions, key=lambda e: (e.get("form") == "survey", -e.get("asked_in_jobs", 0),
                                            e["question"]))


def _entry(row):
    """Supabase row -> bank entry (same shape as the old answers.json entries)."""
    import autobid_qbank as qbank
    e = {"key": row["key"], "question": row["question"], "type": row["type"], "form": row["form"]}
    if row.get("note"):
        e["note"] = row["note"]
    if row.get("choices"):
        e["choices"] = row["choices"]
    e["asked_in_jobs"] = row.get("asked_in_jobs") or 0
    e["answer"] = row.get("answer")
    e["platforms"] = qbank.normalize_platforms(row.get("platform"), ensure=PLATFORM)
    return e


def _meta(e):
    """Bank entry -> the question columns (never the answer). platform is TEXT[]."""
    import autobid_qbank as qbank
    plats = qbank.normalize_platforms(e.get("platforms") or e.get("platform"), ensure=PLATFORM)
    return {"platform": plats, "key": e["key"], "question": e.get("question") or "",
            "type": e.get("type") or "", "form": e.get("form") or "", "note": e.get("note") or None,
            "choices": e.get("choices") or None, "asked_in_jobs": int(e.get("asked_in_jobs") or 0)}


def _fetch_questions():
    import autobid_qbank as qbank
    return qbank.shared_fetch_questions(PLATFORM)


def _fetch_profile():
    profile = dict(DEFAULT_PROFILE)
    profile.update(qbank.fetch_profile(PLATFORM))
    return profile


def _import_local_file():
    """One time: copy an old local answers.json into Supabase, then rename the file."""
    if not LEGACY_PATH.exists():
        return
    try:
        old = json.loads(LEGACY_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"Could not read {LEGACY_PATH.name} to import it: {e}")
        return
    remote = {r["key"]: r for r in _fetch_questions()}
    rows = []
    for q in old.get("questions", []):
        if not q.get("key"):
            continue
        r = _meta(q)
        have = remote.get(q["key"])
        # an answer already in Supabase wins over the old file
        r["answer"] = have["answer"] if have and not _is_empty(have.get("answer")) else q.get("answer")
        r["updated_at"] = _now()
        rows.append(r)
    import autobid_qbank as qbank
    qbank.upsert_rows(rows, PLATFORM)
    profile = _fetch_profile()
    prows = [{"key": k, "value": str(v), "updated_at": _now()}
             for k, v in (old.get("profile") or {}).items() if not _is_empty(v) and _is_empty(profile.get(k))]
    if prows:
        qbank.upsert_profile({r["key"]: r["value"] for r in prows}, PLATFORM)
    done = LEGACY_PATH.with_name("answers.json.imported")
    if done.exists():
        done.unlink()
    LEGACY_PATH.rename(done)
    print(f"Imported {len(rows)} questions and {len(prows)} profile fields from answers.json "
          f"into Supabase (old file kept as {done.name}; you can delete it).")


def load_bank():
    """The whole bank from Supabase: {"profile": {...}, "questions": [...]}."""
    _import_local_file()
    return {"profile": _fetch_profile(), "questions": _sort(_entry(r) for r in _fetch_questions())}


def save_bank(bank):
    """Save the questions after sync_bank: new questions are added, changed question
    details updated, dropped unanswered ones deleted. Answers and the profile are never
    written here (only set_answer / set_profile do), so an answer saved meanwhile on
    another computer is never lost - it is copied into `bank` instead."""
    remote = {r["key"]: r for r in _fetch_questions()}
    changed = []
    for q in bank["questions"]:
        r = remote.get(q["key"])
        if r and _is_empty(q.get("answer")) and not _is_empty(r.get("answer")):
            q["answer"] = r["answer"]
        m = _meta(q)
        if r is None or any(m[f] != (r.get(f) if f != "asked_in_jobs" else int(r.get(f) or 0))
                            for f in META_FIELDS):
            m["updated_at"] = _now()
            changed.append(m)
    if changed:
        import autobid_qbank as qbank
        qbank.upsert_rows(changed, PLATFORM)
    keys = {q["key"] for q in bank["questions"]}
    gone = [k for k, r in remote.items() if k not in keys and _is_empty(r.get("answer"))]
    if gone:
        import autobid_qbank as qbank
        qbank.delete_unanswered(gone, PLATFORM)
    # answered questions only another computer knows about: keep them in this bank too
    for k, r in remote.items():
        if k not in keys and not _is_empty(r.get("answer")):
            bank["questions"].append(_entry(r))
    bank["questions"] = _sort(bank["questions"])


def set_answer_local(key, answer, bank):
    """Update ONE answer in the in-memory bank only (no Supabase write).

    The app batches these and calls flush_answers() on tab change / Sync to DB.
    """
    found = False
    for q in bank["questions"]:
        if q["key"] == key:
            q["answer"] = None if _is_empty(answer) else answer
            found = True
            break
    if not found:
        raise KeyError(f"question not in the answer bank: {key}")
    return bank


def flush_answers(changes, bank=None):
    """Multi-save pending answers to Supabase. changes: {key: answer}.

    Uses upsert so only listed keys change. Returns bank (unchanged shape).
    """
    if not changes:
        return bank
    by_key = {q["key"]: q for q in (bank or {}).get("questions", [])}
    rows = []
    for key, answer in changes.items():
        q = by_key.get(key)
        if not q:
            continue
        row = _meta(q)
        row["answer"] = None if _is_empty(answer) else answer
        row["updated_at"] = _now()
        rows.append(row)
    if rows:
        import autobid_qbank as qbank
        qbank.upsert_rows(rows, PLATFORM)
    return bank


def set_answer(key, answer, bank=None):
    """Save ONE answer in Supabase immediately (only this question changes). answer=None clears it.
    Prefer set_answer_local + flush_answers from the UI for batching."""
    import autobid_qbank as qbank
    ans = None if _is_empty(answer) else answer
    rows = qbank.patch_answer(key, ans, PLATFORM)
    if not rows:
        q = next((x for x in (bank or {}).get("questions", []) if x["key"] == key), None)
        if not q:
            raise KeyError(f"question not in the answer bank: {key}")
        qbank.upsert_rows([{**_meta(q), "answer": ans, "updated_at": _now()}], PLATFORM)
    if bank is None:
        return load_bank()
    for q in bank["questions"]:
        if q["key"] == key:
            q["answer"] = ans if not rows else rows[0].get("answer", ans)
    return bank


def _parse_backup_answer(raw):
    """Normalize a backup cell into a bank answer (str / list / bool / None)."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, (dict, list, bool, int, float)):
        return raw
    text = str(raw).strip()
    if not text or text.lower() in ("null", "none"):
        return None
    if text[0] in "[{":
        try:
            return json.loads(text)
        except Exception:
            pass
    return text


def _backup_rows_from_file(path):
    """Load a Supabase table export (JSON or CSV) into a list of row dicts."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(str(path))
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".csv" or (not text.lstrip().startswith(("[", "{")) and "," in text[:200]):
        rows = list(csv.DictReader(text.splitlines()))
        return rows
    data = json.loads(text)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("autobid_questions", "questions", "data", "rows"):
            if isinstance(data.get(k), list):
                return data[k]
        # single-row object accidentally exported
        if data.get("key") or data.get("question"):
            return [data]
    raise ValueError("backup must be a JSON array/object of autobid_questions rows, or a CSV export")


def _backup_lookup(rows):
    """Index backup answers by bank key and by (type, normalized question text)."""
    by_key, by_text = {}, {}
    for r in rows:
        ans = _parse_backup_answer(r.get("answer"))
        if _is_empty(ans):
            continue
        key = (r.get("key") or "").strip()
        qtext = (r.get("question") or "").strip()
        qtype = (r.get("type") or "").strip()
        if key:
            by_key[key] = {"answer": ans, "question": qtext, "type": qtype, "key": key}
        if qtext and qtype:
            # same matching as db.bank_key / Ashby field matching
            nk = db.bank_key(qtext, qtype)
            by_text[nk] = {"answer": ans, "question": qtext, "type": qtype, "key": key or nk}
            by_key.setdefault(nk, by_text[nk])
    return by_key, by_text


def import_matched_answers_from_backup(path, bank=None, dry_run=False):
    """Fill EMPTY answers on THIS Supabase from a backup file of autobid_questions.

    Match order:
      1. exact `key` (type:normalized question)
      2. same question text + type (rebuilt key)
    Never overwrites an answer that is already set.
    Returns (bank, stats) where stats has filled / skipped_has_answer / no_match / backup_answered.
    """
    rows = _backup_rows_from_file(path)
    by_key, by_text = _backup_lookup(rows)
    if bank is None:
        bank = load_bank()
    stats = {"filled": 0, "skipped_has_answer": 0, "no_match": 0, "backup_answered": len(by_key),
             "examples": []}
    updates = []
    for q in bank["questions"]:
        if not _is_empty(q.get("answer")):
            # already answered on this board - leave alone
            if q["key"] in by_key or db.bank_key(q.get("question") or "", q.get("type") or "") in by_text:
                stats["skipped_has_answer"] += 1
            continue
        hit = by_key.get(q["key"]) or by_text.get(db.bank_key(q.get("question") or "", q.get("type") or ""))
        if not hit or _is_empty(hit.get("answer")):
            stats["no_match"] += 1
            continue
        q["answer"] = hit["answer"]
        updates.append({"key": q["key"], "answer": hit["answer"], "updated_at": _now()})
        stats["filled"] += 1
        if len(stats["examples"]) < 8:
            stats["examples"].append(q.get("question") or q["key"])
    if updates and not dry_run:
        import autobid_qbank as qbank
        remote = {r["key"]: r for r in _fetch_questions()}
        payload = []
        for u in updates:
            r = remote.get(u["key"])
            if not r:
                continue
            payload.append({
                "platform": r.get("platform"), "key": u["key"],
                "question": r.get("question") or "", "type": r.get("type") or "",
                "form": r.get("form") or "", "note": r.get("note"),
                "choices": r.get("choices"), "asked_in_jobs": int(r.get("asked_in_jobs") or 0),
                "answer": u["answer"], "updated_at": u["updated_at"],
            })
        qbank.upsert_rows(payload, PLATFORM)
    return bank, stats


def set_profile(values, bank=None):
    """Save profile fields (dict) in Supabase. Returns `bank` with the profile refreshed
    (or a freshly loaded bank)."""
    qbank.upsert_profile(values, PLATFORM)
    if bank is None:
        return load_bank()
    bank["profile"] = _fetch_profile()
    return bank


def sync_bank(conn, bank):
    """Bank = every distinct REQUIRED question of the relevant jobs (optional ones never),
    keeping existing answers."""
    existing = {q["key"]: q for q in bank["questions"]}
    stats = {}
    rows = conn.execute("""
        SELECT q.* FROM questions q JOIN jobs j ON j.id = q.job_id
        WHERE j.is_active = 1 AND j.relevant = 1 AND q.required = 1 ORDER BY q.position""").fetchall()
    for q in rows:
        if profile_answer(q, bank.get("profile"))[0] or is_start_date_question(q["title"] or ""):
            continue
        s = stats.setdefault(q["bank_key"], {"row": q, "jobs": set()})
        s["jobs"].add(q["job_id"])

    added = 0
    for key, s in stats.items():
        q = s["row"]
        entry = existing.get(key)
        if entry is None:
            entry = {"key": key, "answer": None}
            existing[key] = entry
            added += 1
        entry.update({
            "question": q["title"],
            "type": q["type"],
            "form": q["form"],
            "note": q["description"] or "",
            "choices": [o["label"] for o in json.loads(q["options"] or "[]")],
            "asked_in_jobs": len(s["jobs"]),
        })
        if not entry["choices"]:
            del entry["choices"]
        if not entry["note"]:
            del entry["note"]
        # keep "answer" last so it is easy to spot when editing
        entry["answer"] = entry.pop("answer")

    # Only REQUIRED questions are kept. One that no relevant job requires (any more) is
    # removed - unless you already answered it: then it stays (hidden, asked_in_jobs = 0)
    # so the answer is not lost if such a job comes back.
    # No relevant jobs here at all (e.g. a new computer before its first 'Sync from DB'): remove
    # nothing, other computers still need these questions.
    for key in list(existing) if stats else []:
        if key not in stats:
            if _is_empty(existing[key].get("answer")):
                del existing[key]
            else:
                existing[key]["asked_in_jobs"] = 0

    # Survey last; within a form, most common questions first.
    bank["questions"] = sorted(
        existing.values(),
        key=lambda e: (e.get("form") == "survey", -e.get("asked_in_jobs", 0), e["question"]),
    )
    return added


# ---------------------------------------------------------------- resolving answers

def _is_empty(v):
    return v is None or v == "" or v == []


def yes_no(answer):
    """True / False for a Yes/No answer: a bool, "Yes", "no", "true", or a sentence that starts
    with one ("No, I do not need sponsorship"). None when it is neither."""
    if isinstance(answer, bool):
        return answer
    m = re.match(r"(yes|no|true|false)\b(?!/)|(y|n)$", str(answer or "").strip().lower())
    return None if not m else (m.group(1) or m.group(2)) in ("yes", "true", "y")


def to_form_value(q, answer):
    """Convert a human answer from the bank into the value Ashby expects.

    Returns (value, error). Boolean -> True/False, ValueSelect -> option value,
    MultiValueSelect -> list of option values, everything else -> text.
    """
    ftype = q["type"]
    options = json.loads(q["options"] or "[]")

    def norm(x):            # "Pre-seed/seed-stage startup " = "pre-seed / seed-stage startup"
        return " ".join(re.sub(r"\s*([/,&()-])\s*", r" \1 ", str(x)).lower().split()).rstrip(".")

    def match_option(a):
        a_norm = norm(a)
        for o in options:
            if a_norm in (norm(o["label"]), norm(o["value"])):
                return o["value"]
        return None

    if ftype == "Boolean":
        v = yes_no(answer)
        return (v, None) if v is not None else (None, f"expected Yes/No, got {answer!r}")
    if ftype == "ValueSelect":
        v = match_option(answer)
        return (v, None) if v is not None else (None, f"{answer!r} is not one of the choices")
    if ftype == "MultiValueSelect":
        items = answer if isinstance(answer, list) else [answer]
        values = [match_option(a) for a in items]
        bad = [a for a, v in zip(items, values) if v is None]
        return (values, None) if not bad else (None, f"not a choice: {bad}")
    return str(answer), None


def resolve_job(conn, job_id, bank):
    """The REQUIRED questions of one job. My profile fields (name, email, phone, links, work
    authorization, ...) and the start date are answered here; every other question is left
    for the AI (source 'AI', missing=True), which answers them all in one call from the
    tailored resume JSON (bid.write_answers). The answer bank is not used.
    Optional questions (incl. the Diversity Survey) are left empty.

    bank: {"profile": My profile, ...} (load_bank()).
    Returns a list of dicts: question row, value, source, or missing=True / error=...
    """
    # Exception: the resume is always uploaded, even when the job marks it optional.
    rows = conn.execute("SELECT * FROM questions WHERE job_id=? AND (required=1 "
                        "OR path='_systemfield_resume') ORDER BY position", (job_id,)).fetchall()
    return _resolve_rows(rows, bank, {q["key"]: q for q in bank["questions"]})


def resolve_all(conn, bank):
    """resolve_job() for every active job with ONE query: {job_id: items}."""
    by_key = {q["key"]: q for q in bank["questions"]}
    grouped = {}
    for q in conn.execute("SELECT q.* FROM questions q JOIN jobs j ON j.id = q.job_id "
                          "WHERE j.is_active=1 AND j.relevant=1 AND (q.required=1 OR q.path='_systemfield_resume') "
                          "ORDER BY q.job_id, q.position"):
        grouped.setdefault(q["job_id"], []).append(q)
    return {jid: _resolve_rows(rows, bank, by_key) for jid, rows in grouped.items()}


def _resolve_rows(rows, bank, by_key):
    result = []
    for q in rows:
        item = {"q": q, "value": None, "source": None, "missing": False, "error": None}
        # “When can you start?” / available start day / … → tomorrow (or soonest choice)
        if is_start_date_question(q["title"] or ""):
            raw = start_date_answer(dict(q))
            item["source"] = "auto.start_date"
            if _is_empty(raw):
                item["missing"] = True
            else:
                item["value"], item["error"] = to_form_value(q, raw)
                # Dropdown match failed: still send the raw label/date so fill can try
                if item["error"] and raw:
                    item["value"], item["error"] = str(raw), None
            result.append(item)
            continue
        pkey, praw = profile_answer(q, bank["profile"])
        if pkey == "resume_file" and TAILORED_RESUME:
            # made per job by bid.py (common/resume.py) right before filling the form
            item["value"], item["source"] = TAILORED_PLACEHOLDER, "tailored resume (AI)"
            result.append(item)
            continue
        if not pkey:
            # written by the AI for this job, from the tailored resume JSON
            item["source"], item["missing"] = "AI", True
            result.append(item)
            continue
        raw, item["source"] = praw, f"profile.{pkey}"
        if _is_empty(raw):
            item["missing"] = True
        else:
            item["value"], item["error"] = to_form_value(q, raw)
        result.append(item)
    return result


def prepared_answer(q):
    """The per-job answer saved by Prepare answers (questions.prepared), or None."""
    try:
        raw = q["prepared"]
    except (KeyError, IndexError):
        return None
    if raw in (None, ""):
        return None
    try:
        v = json.loads(raw)
    except Exception:
        v = raw
    return None if _is_empty(v) else v


def blocking(items):
    """Required questions that still have no usable answer."""
    return [i for i in items if i["missing"] or i["error"]]


# My profile fields the AI must never make up: an empty one blocks the job
CONTACT_KEYS = {"name", "first_name", "last_name", "email", "phone", "resume_file"}


def ai_writable(item):
    """A question the AI answers for this job: every non-profile question, a profile answer
    that matches none of the choices, and an empty profile field that is not contact data
    (salary, address, ...). Missing Name / Email / Phone / Resume never go to the AI."""
    src = item.get("source") or ""
    if src == "AI":
        return bool(item["missing"] or item["error"])
    if src.startswith("profile."):
        key = src.split(".", 1)[1]
        return bool(item["error"]) or (item["missing"] and key not in CONTACT_KEYS)
    return False


# ---------------------------------------------------------------- CLI

def print_coverage(conn, bank):
    jobs = conn.execute(
        "SELECT id, title FROM jobs WHERE is_active=1 AND relevant=1 AND status IN ('ready','needs_you')").fetchall()
    ready, need_text, need_other = 0, 0, 0
    for job in jobs:
        missing = blocking(resolve_job(conn, job["id"], bank))
        if not missing:
            ready += 1
        elif all(ai_writable(i) for i in missing):
            need_text += 1
        else:
            need_other += 1

    qs = bank["questions"]
    answered = sum(not _is_empty(q["answer"]) for q in qs)
    profile_missing = [k for k, v in bank["profile"].items() if _is_empty(v)
                       and not (k == "resume_file" and TAILORED_RESUME)]
    print(f"Answer bank: {answered}/{len(qs)} questions answered  ->  {STORAGE_NAME}")
    if profile_missing:
        print(f"Profile still empty: {', '.join(profile_missing)}")
    print(f"\nJobs to bid: {len(jobs)}")
    print(f"  {ready:>4}  can be autofilled fully right now")
    print(f"  {need_text:>4}  only missing text/essay answers (AI can write these per job)")
    print(f"  {need_other:>4}  missing yes/no, choice or profile answers -> answer them in the app")

    todo = [q for q in qs if _is_empty(q["answer"]) and q.get("asked_in_jobs")
            and q["type"] not in TEXT_TYPES]
    if todo:
        print("\nMost useful to answer next (non-text):")
        for q in todo[:15]:
            print(f"  [{q['asked_in_jobs']:>3} jobs] [{q['type']}] {q['question'][:90]}")


def print_job(conn, job_id, bank):
    job = conn.execute("SELECT title FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not job:
        sys.exit(f"No job with id {job_id}")
    print(job["title"], "\n")
    print("(required questions only - optional ones are left empty)\n")
    for i in resolve_job(conn, job_id, bank):
        q = i["q"]
        mark = "*"
        if i["error"]:
            shown = f"!! {i['error']}"
        elif i["missing"]:
            shown = "-- (AI will write)" if ai_writable(i) else "-- MISSING"
        else:
            shown = json.dumps(i["value"], ensure_ascii=False)
            shown = shown if len(shown) < 70 else shown[:67] + '..."'
            shown += f"   <- {i['source']}"
        print(f"{mark} {q['title'][:70]:<70} {shown}")


def main():
    args = sys.argv[1:]
    if args and args[0] in ("--import-backup", "--import"):
        if len(args) < 2:
            sys.exit("Usage: python answers.py --import-backup path/to/autobid_questions.json|.csv")
        path = args[1]
        dry = "--dry-run" in args
        conn = db.connect()
        bank = load_bank()
        sync_bank(conn, bank)   # ensure this board's questions exist before matching
        save_bank(bank)
        bank, stats = import_matched_answers_from_backup(path, bank, dry_run=dry)
        print(f"Backup answers available: {stats['backup_answered']}")
        print(f"Filled empty matches:     {stats['filled']}"
              + (" (dry-run, not saved)" if dry else " → saved to the answer bank"))
        print(f"Skipped (already had answer): {stats['skipped_has_answer']}")
        print(f"No match in backup:      {stats['no_match']}")
        if stats["examples"]:
            print("Examples filled:")
            for t in stats["examples"]:
                print(f"  · {t[:90]}")
        return

    conn = db.connect()
    bank = load_bank()
    added = sync_bank(conn, bank)
    save_bank(bank)
    if added:
        print(f"Added {added} new questions to the answer bank\n")
    if args:
        print_job(conn, args[0], bank)
    else:
        print_coverage(conn, bank)


if __name__ == "__main__":
    main()
