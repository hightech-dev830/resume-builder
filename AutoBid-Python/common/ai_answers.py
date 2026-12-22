"""The AI answers a job's application questions (shared by the Ashby and Greenhouse bots).

The bid pipeline, per job:
  1. the AI writes the tailored resume JSON (common/resume.py) -> PDF + Word + saved to the DB
  2. ONE AI call answers every question that is not a My profile field, from:
       - the bot's Question prompt (Resume tab)
       - My profile
       - the TAILORED resume JSON written for this job (resume.json next to the resume PDF;
         the base resume when there is none yet)
       - the job description, and the questions with the options of each choice question
  3. the form is filled; a required field still empty right before Submit (or named by the
     site's "Missing entry for required field" error) goes to the AI again the same way.
There is no answer bank: every answer is written for this job.

A field is a dict (the Greenhouse gh_fill.scan_form shape):
  {"label": str, "kind": "text"|"textarea"|"select"|"combobox"|"radio"|"checkbox",
   "options": [str], "required": bool, "single": bool (one consent checkbox),
   "hint": str (optional: a note under the question / the format wanted)}
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from prepare_answers import UNKNOWN, match_choice

MAX_OPTIONS = 80          # options listed per field
CHOICE_KINDS = ("select", "combobox", "radio", "checkbox")
_FILE_EXT = (".pdf", ".docx", ".doc")


def _empty(v):
    return v is None or v == "" or v == []


# ------------------------------------------------------------------ the resume


def tailored_resume(pdf):
    """The tailored resume (dict) saved next to this job's resume PDF, or None."""
    if not pdf:
        return None
    try:
        path = Path(str(pdf)).with_name("resume.json")
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) and data else None
    except Exception:
        pass
    return None


def resume_text(pdf=None, limit=12000):
    """(JSON text, where it came from): the tailored resume for this job, else the base profile."""
    data, src = tailored_resume(pdf), "tailored resume.json"
    if data is None:
        try:
            from resume import settings as resume_settings
            data, src = resume_settings()["base"], "base profile"
        except Exception:
            return "", "none"
    text = json.dumps(data, ensure_ascii=False)
    return (text if len(text) <= limit else text[:limit] + "…[truncated]"), src


# ------------------------------------------------------------------ the prompt


def _fmt(v):
    if isinstance(v, list):
        v = " | ".join(map(str, v))
    v = str(v).strip().replace("\n", " ")
    return v if len(v) <= 300 else v[:300] + "…"


def _field_line(n, f):
    kind = {"select": "dropdown", "combobox": "dropdown", "radio": "single choice",
            "checkbox": "single checkbox" if f.get("single") else "multi choice",
            "textarea": "long text", "text": "short text"}.get(f["kind"], f["kind"])
    if f["kind"] == "combobox" and not f.get("options"):
        kind = "type-ahead (type the answer; the closest suggestion is picked)"
    line = f'{n}. key="{n}" [{kind}{", REQUIRED" if f.get("required") else ""}] {f["label"]}'
    if f.get("hint"):
        line += f"\n   note: {str(f['hint']).strip()[:300]}"
    opts = [o for o in f.get("options") or [] if o and not re.match(r"^(select|choose|please select|--)", o, re.I)]
    if opts and not f.get("single"):
        line += "\n   options: " + json.dumps(opts[:MAX_OPTIONS], ensure_ascii=False)
    return line


def answer_prompt():
    """The bot's Question prompt (Resume tab), else the built-in one."""
    try:
        import resume_settings as rs
        try:
            text = (rs.load().get("answer_prompt") or "").strip()
        except Exception:
            text = ""
        return text or rs.DEFAULT_ANSWER_PROMPT
    except Exception:
        return "Answer every job application question below for the candidate."


# Every question gets an answer (never UNKNOWN): the AI picks what this candidate would say
ANSWER_ALL = (
    "Answer EVERY question - never leave one empty, never answer UNKNOWN. When the profile / "
    "resume do not tell, give the answer this candidate would most likely give: "
    "has a security clearance now -> No; able / willing to obtain a clearance, a background "
    "check, a drug test, travel, the job's hours or location terms -> Yes; worked for this "
    "company before, related to / referred by an employee, bound by a non-compete or other "
    "agreement with a former employer, previously applied here -> No; counts and sizes "
    "(users, team size, budget, years) -> a realistic number that fits the resume; "
    "pronouns -> from the name / profile, or the decline option when there is one. "
    "Work authorization and sponsorship always come from the profile. "
    "Open questions (why this company and why now, your most impactful work, your specific "
    "contribution, how you knew it worked, what success looked like): answer from the REAL "
    "projects in the resume - name the project, what you yourself did, and the result with the "
    "resume's numbers - and tie it to this job and company. First person, specific, no "
    "buzzwords. Asked whether you have used this company's product and the resume does not "
    "show it: say so honestly, then name the closest related work you have done and what you "
    "would build with it - never invent experience with it."
)


def build_prompt(fields, profile, job, known, resume, site="job"):
    keys = [str(n) for n in range(len(fields))]
    example = "{" + ", ".join(f'"{k}": "..."' for k in keys) + "}"
    kn = "\n".join(f"- Q: {e['question'].strip()[:250]}\n  A: {_fmt(e['answer'])}"
                   for e in known) or "(none)"
    prof = {k: v for k, v in (profile or {}).items() if str(v or "").strip()}
    return (
        f"<instructions>\n{answer_prompt()}\n</instructions>\n\n"
        f"This is a {site} application form. {ANSWER_ALL}\n\n"
        f"<candidate_profile>\n{json.dumps(prof, indent=1, ensure_ascii=False)}\n</candidate_profile>\n\n"
        f"<resume>\n{resume}\n</resume>\n\n"
        f"<already_filled_on_this_form>\n{kn}\n</already_filled_on_this_form>\n\n"
        f"<job>\nCompany: {job.get('company')}\nRole: {job.get('role')}\n"
        f"Location: {job.get('location') or ''}\n<job_description>\n"
        f"{(job.get('jd') or '')[:6000]}\n</job_description>\n</job>\n\n"
        "<questions>\n" + "\n".join(_field_line(n, f) for n, f in enumerate(fields)) + "\n</questions>\n\n"
        "Reply with ONLY one JSON object inside a ```json code block, one string per key:\n"
        f"{example}\nNo text before or after the JSON."
    )


# ------------------------------------------------------------------ checking an answer


def _bool_word(text):
    t = str(text).strip().lower()
    if t in ("yes", "y", "true", "1", "checked", "agree", "i agree"):
        return "yes"
    if t in ("no", "n", "false", "0", "unchecked", ""):
        return "no"
    return None


def check(f, raw):
    """(value | None, problem | None) for one AI answer.
    value: the option text for a choice, a list of option texts for a multi choice,
    "Yes" for a single checkbox, else the text."""
    text = str(raw if raw is not None else "").strip().strip('"').strip()
    if not text:
        return None, ("no answer" if f.get("required") else None)
    if text.upper().startswith(UNKNOWN):
        return None, "your profile / resume do not tell"
    if f["kind"] == "checkbox" and f.get("single"):
        return ("Yes" if _bool_word(text) != "no" else None), None
    opts = [o for o in f.get("options") or [] if o]
    if f["kind"] in CHOICE_KINDS and opts:
        parts = re.split(r"\s*\|\s*", text) if f["kind"] == "checkbox" else [text]
        picked = list(dict.fromkeys(c for c in (match_choice(p, opts) for p in parts) if c))
        if not picked:
            return None, f"“{text[:50]}” is not one of the options"
        return (picked if f["kind"] == "checkbox" else picked[0]), None
    return text, None


# ------------------------------------------------------------------ the call


def known_answers(items, title_of):
    """This job's questions that already have an answer: [{question, answer}].
    title_of(item) -> the question title."""
    out = []
    for it in items or []:
        v = it.get("value")
        if _empty(v) or str(v).startswith("<") or str(v).lower().endswith(_FILE_EXT):
            continue
        title = title_of(it) or ""
        if title:
            out.append({"question": title, "answer": v})
    return out


def build_followup_prompt(fields, profile, known, site="job"):
    """The answers prompt sent in the SAME chat thread right after the tailored resume: the
    job description, the base resume and the tailored resume JSON are already above it."""
    keys = [str(n) for n in range(len(fields))]
    example = "{" + ", ".join(f'"{k}": "..."' for k in keys) + "}"
    kn = "\n".join(f"- Q: {e['question'].strip()[:250]}\n  A: {_fmt(e['answer'])}"
                   for e in known) or "(none)"
    prof = {k: v for k, v in (profile or {}).items() if str(v or "").strip()}
    return (
        "Next task in this chat: answer the application questions of the SAME job.\n"
        "The <resume> for this application is the tailored resume JSON you just wrote above "
        "(merged into the base profile above); the job description is above too.\n\n"
        f"<instructions>\n{answer_prompt()}\n</instructions>\n\n"
        f"This is a {site} application form. {ANSWER_ALL}\n\n"
        f"<candidate_profile>\n{json.dumps(prof, indent=1, ensure_ascii=False)}\n</candidate_profile>\n\n"
        f"<already_filled_on_this_form>\n{kn}\n</already_filled_on_this_form>\n\n"
        "<questions>\n" + "\n".join(_field_line(n, f) for n, f in enumerate(fields)) + "\n</questions>\n\n"
        "Reply with ONLY one JSON object inside a ```json code block, one string per key:\n"
        f"{example}\nNo text before or after the JSON."
    )


def ask(ai, fields, job, *, bank=None, profile=None, known=(), pdf=None, site="job", log=print,
        thread=False, resume_data=None):
    """One AI call for all `fields`, from the bot's Question prompt, My profile, the tailored
    resume JSON written for this job and the job description. No answer bank: every answer
    is written for this job.

    thread=True: the resume was just written with ask_json(keep_chat=True) in a web chat; the
      questions go into that SAME thread (the resume and the job are already there). Falls
      back to a fresh call when there is no open thread (API / CLI) or it fails.
    resume_data: the resume to show (dict) when it is not rendered yet; else resume.json next
      to `pdf` (the base resume when there is none).
    job: {company, role, location, jd} (db.job_for_ai)
    profile: My profile (dict); bank: {"profile": ...} is accepted too
    Returns (answers, missing): answers {index: value} (checked against the options),
    missing ["label (why)"] for the REQUIRED fields that got no usable answer.
    Raises when the AI call itself fails."""
    if not fields:
        if thread and hasattr(ai, "finish_web_chat"):
            ai.finish_web_chat()
        return {}, []
    if ai is None:
        return {}, [f"{f['label'][:50]} (no AI set up)" for f in fields if f.get("required")]
    if profile is None:
        profile = (bank or {}).get("profile") or {}
    required = [str(n) for n, f in enumerate(fields) if f.get("required")]
    started, data = time.time(), None
    if thread and getattr(ai, "can_follow_up", lambda: False)():
        log(f"    asking {ai.provider} to answer {len(fields)} question(s) in the same chat as the resume ...")
        try:
            data = ai.follow_up_json(build_followup_prompt(fields, profile, list(known), site),
                                     required_keys=required)
        except Exception as e:
            log(f"    ! same-chat answers failed ({str(e).splitlines()[0][:120]}) - asking in a new chat")
    elif thread and hasattr(ai, "finish_web_chat"):
        why = getattr(ai, "follow_up_blocker", lambda: "")()
        if why:
            log(f"    ! cannot use the resume's chat thread ({why}) - asking in a new chat")
        ai.finish_web_chat()
    if data is None:
        try:
            from web_ai import PROVIDERS
            web = ai.provider in PROVIDERS      # web chats choke on very long prompts
        except Exception:
            web = False
        limit = 9000 if web else 20000
        if resume_data is not None:
            resume, src = json.dumps(resume_data, ensure_ascii=False), "tailored resume JSON"
            if len(resume) > limit:
                resume = resume[:limit] + "…[truncated]"
        else:
            resume, src = resume_text(pdf, limit=limit)
        prompt = build_prompt(fields, profile, job, list(known), resume, site)
        log(f"    asking {ai.provider} to answer {len(fields)} question(s) (resume: {src}) ...")
        # only REQUIRED fields must come back non-empty (an optional one may be "")
        data = ai.ask_json(prompt, required_keys=required)
    log(f"    AI answered in {time.time() - started:.0f}s")
    answers, missing = {}, []
    for n, f in enumerate(fields):
        val, problem = check(f, data.get(str(n)))
        if val is not None:
            answers[n] = val
            shown = ", ".join(val) if isinstance(val, list) else str(val)
            log(f"      · {f['label'][:55]}: {shown[:70].replace(chr(10), ' ')}"
                + ("…" if len(shown) > 70 else ""))
        elif problem and f.get("required"):
            missing.append(f"{f['label'][:50]} ({problem})")
    return answers, missing


def missing_entries(message):
    """Question titles from an error like "Missing entry for required field: X | Missing ...: Y"."""
    found = re.findall(r"missing entry for required field:\s*(.+?)(?=\s*(?:\||\n|missing entry for|$))",
                       message or "", re.I)
    return list(dict.fromkeys(t.strip().rstrip("*").strip() for t in found if t.strip()))
