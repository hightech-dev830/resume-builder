"""Tailored resume per job, made by this bot alone.

Everything comes from the bot's own Resume tab (resume_settings-<bot>.json, see
common/resume_settings.py) and its own resume engine (common/engine via resume_bridge.js):
  - the resume prompt, plus the engine's JSON output rules
  - the base resume JSON, the JSON schema and the merge rules
  - the PDF template and the output folder / file name
  - the folder:  <output_dir>/<platform>/<profile>/<date>/<Company>/<Role>/<file_base>_Resume.pdf
                 + resume.json + job.txt
The AI is the one chosen in the bot's AI tab (a CLI, an API key, or a chat page in the browser).
"""
import json
import re
import tempfile
import unicodedata
from datetime import date
from pathlib import Path

import resume_settings as rs
from web_ai import API

FALLBACK_DIR = rs.DEFAULT_DIR
REQUIRED = ["label", "summary", "highlights", "skills", "work", "keywords_matched"]

_settings_cache = None
_node = rs._node


_STACK_RULES = {
    "strict": ("Each job in <base_profile> may list \"stack\" (the technologies really used there) and "
               "\"industry\" (what that company / product was). Keep every job to the technologies in its "
               "stack: do not add a technology a job does not list."),
    "adjacent": ("Each job in <base_profile> may list \"stack\" (the technologies really used there) and "
                 "\"industry\" (what that company / product was). Build each job on its stack; close "
                 "equivalents of the listed technologies are allowed when the job description asks for them."),
}


def _profile_rules(own):
    """The active profile's stack flexibility + extra instructions, added to the prompt."""
    base = own.get("base_resume") or {}
    has_facts = any(isinstance(w, dict) and (w.get("stack") or w.get("industry")) for w in base.get("work") or [])
    parts = []
    if has_facts:
        parts.append(_STACK_RULES.get(own.get("stack_mode") or "adjacent", _STACK_RULES["adjacent"])
                     + " \"stack\" and \"industry\" are evidence only: never print them as fields.")
    if (own.get("instructions") or "").strip():
        parts.append("<extra_instructions>\n" + own["instructions"].strip() + "\n</extra_instructions>")
    return ("\n\n" + "\n\n".join(parts)) if parts else ""


def _active_profile_id():
    try:
        import profiles
        return profiles.active_id(rs.bot())
    except Exception:
        return None


def settings(reload=False):
    """Prompt, base resume, schema, template and output folder of THIS bot and the ACTIVE
    profile (cached per run; made again when the active profile changes)."""
    global _settings_cache
    if (_settings_cache is None or reload
            or _settings_cache.get("profileId") != _active_profile_id()):
        own = rs.load()
        d = rs.defaults()
        out = Path(own["output_dir"]).expanduser()
        # the saved folder may belong to another PC (e.g. C:/Users/<someone else>/...)
        if not out.exists() and not out.parent.exists():
            print(f"  ! resume folder {out} does not exist on this PC; using {FALLBACK_DIR}")
            out = FALLBACK_DIR
        prompt = own["prompt"] + _profile_rules(own)
        _settings_cache = {
            "instructions": prompt,
            "rules": d["rules"],
            "prompt": prompt + d["rules"],
            "coverPrompt": own["cover_prompt"],
            "base": own["base_resume"],
            "schema": d["schema"],
            "template": own["template"],
            "outputDir": str(out),
            "fileBase": own["file_base"],
            "profileId": own.get("profile_id"),
            "profileName": own.get("profile_name") or "",
            "source": f"this bot's Resume tab ({rs.path().name}) + profile {own.get('profile_name') or '-'}",
        }
    return _settings_cache


def slug(s, max_len=40):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    s = re.sub(r"[^\w\s-]", "", s).strip()
    return re.sub(r"[\s-]+", "_", s)[:max_len] or "x"


def safe_name(s, max_len=60):
    """Readable but safe for Windows file names: "Lead, Partnerships - AMER" -> "Lead Partnerships AMER"."""
    s = re.sub(r'[<>:"/\\|?*,;()\[\]{}]+', " ", str(s or ""))
    s = re.sub(r"\s+-\s+|\s+", " ", s).strip(" .-")
    return s[:max_len].strip() or "x"


def job_block(job, jd_limit=None):
    """Same layout as jobBlock() in lib/shared/ai.js.
    jd_limit: optional max chars for the job description (web ChatGPT Free handles shorter prompts better)."""
    head = [
        f"Company: {job.get('company') or '(not given)'}",
        f"Role: {job.get('role') or '(not given)'}",
        f"Location: {job['location']}" if job.get("location") else None,
        f"Salary: {job['salary']}" if job.get("salary") else None,
        f"Job link: {job['job_link']}" if job.get("job_link") else None,
    ]
    jd = job.get("jd") or "(no job description provided)"
    if jd_limit and len(jd) > jd_limit:
        jd = jd[:jd_limit] + "\n…[truncated for chat length]"
    return "\n".join([l for l in head if l] + [
        "<job_description>", jd, "</job_description>"])


def build_prompt(s, job, jd_limit=None):
    """The extension sends system + user + a JSON schema to the API. A web chat has one
    message box, so everything goes in one message, with the schema spelled out."""
    schema = s["schema"]
    schema_txt = json.dumps(schema, ensure_ascii=False)
    # Keep web prompts smaller: full schema can be huge and ChatGPT Free truncates/refuses.
    if jd_limit and len(schema_txt) > 8000:
        schema_txt = schema_txt[:8000] + "…[schema truncated]"
    return (
        "<instructions>\n" + s["prompt"] + "\n</instructions>\n\n"
        "<base_profile>\n" + json.dumps(s["base"], indent=2, ensure_ascii=False) + "\n</base_profile>\n\n"
        + job_block(job, jd_limit=jd_limit) + "\n\n"
        "<json_schema>\n" + schema_txt + "\n</json_schema>\n\n"
        "Write the resume for this job exactly as the instructions say. Reply with ONLY one JSON "
        "object that matches <json_schema>, inside a single ```json code block. No text before or after it."
    )


def api_user_message(s, job):
    """Same user message as tailorResume() in lib/shared/ai.js."""
    return ("<base_profile>\n" + json.dumps(s["base"], indent=2, ensure_ascii=False) + "\n</base_profile>\n\n"
            + job_block(job)
            + "\n\nWrite the resume for this job exactly as the system instructions say, and return it as JSON.")


def write_resume_json(ai, job, keep_chat=False):
    """Step 1 of a bid: the AI writes the tailored resume JSON (nothing is rendered yet).
    Returns {"tailored": the AI answer, "base": the base resume used (My profile contact)}.

    keep_chat=True (web AI): the chat thread stays open, so the answers to the application
    questions are asked next in the SAME thread (ai_answers.ask(..., thread=True)).
    """
    s = dict(settings())
    s["base"] = with_profile(s["base"])     # name / email / phone as in My profile
    if ai.provider in API:
        # API key: the exact request of the extension / web app (lib/shared/ai.js tailorResume):
        # system = prompt + output rules, user = base profile + job, JSON schema enforced
        tailored = ai.ask_json(api_user_message(s, job), required_keys=REQUIRED, system=s["prompt"],
                               schema=s["schema"], max_tokens=32000, effort="high")
    else:
        # Web ChatGPT (Free or Plus): shorter JD so the composer accepts the prompt.
        # Free does not need a special OpenAI permission - same chat UI as Plus.
        from web_ai import PROVIDERS
        jd_limit = 6000 if ai.provider in PROVIDERS else None
        tailored = ai.ask_json(build_prompt(s, job, jd_limit=jd_limit), required_keys=REQUIRED,
                               keep_chat=keep_chat)
    if len(tailored.get("work") or []) != len(s["base"]["work"]):
        print(f"  ! AI returned {len(tailored.get('work') or [])} jobs, base profile has "
              f"{len(s['base']['work'])}; missing ones keep the base text")
    return {"tailored": tailored, "base": s["base"]}


def resume_for_answers(written):
    """What the answer step shows the AI as <resume> when it is not in the same chat thread:
    the base resume and the tailored parts the AI wrote for this job."""
    return {"base_resume": written["base"], "tailored_for_this_job": written["tailored"]}


def render_resume(ai, job, written, source="bot"):
    """Step 3 of a bid (after the answers): render the resume JSON from write_resume_json()
    as <file_base>_Resume.pdf + .docx (template style) + resume.json + job.txt.
    Returns the PDF path."""
    s = settings()
    tailored = written["tailored"]
    company = job.get("company") or "Company"
    role = job.get("role") or "Role"
    platform = (source or "bot").strip().lower() or "bot"
    # <output_dir>/<platform>/<profile>/<date>/<Company>/<Role>/<file_base>_Resume.pdf
    #   e.g. .../Resume/ashby/2026-11-22/Titan_AI/Principal_Forward_Deployed_Engineer/KevinBurgess_Resume.pdf  (file_base KevinBurgess)
    # each profile has its own folder: <output_dir>/<platform>/<profile>/<date>/...
    out_dir = (Path(s["outputDir"]) / platform / safe_name(s.get("profileName") or "profile")
               / date.today().isoformat()
               / safe_name(company) / safe_name(role, 90))
    file_base = s["fileBase"]

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump({"base": written["base"], "tailored": tailored, "template": s["template"],
                   "outDir": str(out_dir), "fileBase": file_base}, f, ensure_ascii=False)
        req = f.name
    try:
        result = _node("build", req)
    finally:
        Path(req).unlink(missing_ok=True)

    (out_dir / "job.txt").write_text("\n".join([
        f"Source:    {source}",
        f"Job ID:    {job.get('id', '')}",
        f"Company:   {company}",
        f"Role:      {job.get('role', '')}",
        f"Location:  {job.get('location', '')}",
        f"Salary:    {job.get('salary', '')}",
        f"Link:      {job.get('job_link', '')}",
        f"AI:        {ai.provider}" + (f" / {ai.last_model or ai.model}" if ai.provider in API else
                                       (f" / {ai.model}" if ai.model else "")),
        f"Keywords:  {', '.join(tailored.get('keywords_matched') or [])}",
        "", job.get("jd") or "",
    ]), encoding="utf-8")
    return result["pdf"]


def make_resume(ai, job, source="bot"):
    """Generate, render and save a tailored resume in one go (the app's Make resume).
    Returns the PDF path.

    job: {id, company, role, location, salary, job_link, jd}
    ai:  a web_ai.WebAI
    """
    return render_resume(ai, job, write_resume_json(ai, job), source)


def make_cover_letter(ai, job, resume_pdf, source="bot"):
    """Write a cover letter for this job and render it next to the tailored resume.

    Uses this bot's cover-letter prompt (Resume tab) and the tailored resume.json from the
    same folder, so the letter matches the resume sent.
    Reuses <folder>/<file_base>_CoverLetter.pdf when it is newer than the resume. Returns the PDF path.
    """
    s = settings()
    out_dir = Path(resume_pdf).parent
    file_base = s["fileBase"]
    pdf = out_dir / f"{file_base}_CoverLetter.pdf"
    resume_json = out_dir / "resume.json"
    # reuse a letter only when it was written after the resume (a resume written again, e.g.
    # after My profile changed, gets a new letter too)
    if pdf.is_file() and (not resume_json.is_file()
                          or pdf.stat().st_mtime >= resume_json.stat().st_mtime):
        return str(pdf)
    resume = (json.loads(resume_json.read_text(encoding="utf-8"))
              if resume_json.is_file() else s["base"])
    prompt = s.get("coverPrompt") or ""
    user = (f"<resume>\n{json.dumps(resume, indent=2, ensure_ascii=False)}\n</resume>\n\n"
            f"{job_block(job)}\n\nWrite the cover letter. Output only the letter text.")
    if ai.provider in API:
        text = ai.ask(user, system=prompt, max_tokens=4000, effort="medium")
    else:
        try:
            text = ai.ask(f"{prompt}\n\n{user}")
        finally:
            ai.finish_web_chat()
    text = re.sub(r"^```[a-z]*\s*|\s*```$", "", (text or "").strip()).strip()
    if len(text) < 200:
        raise RuntimeError(f"{ai.provider} returned no usable cover letter")
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump({"resume": resume, "letter": text, "template": s["template"],
                   "job": {"company": job.get("company") or "", "role": job.get("role") or ""},
                   "outDir": str(out_dir), "fileBase": file_base}, f, ensure_ascii=False)
        req = f.name
    try:
        result = _node("cover", req)
    finally:
        Path(req).unlink(missing_ok=True)
    return result["pdf"]


# ------------------------------------------------------------------ My profile on the resume
# The resume header (name, email, phone) must match My profile: the form is filled from My
# profile, so after you change it the resume must say the same.

def _digits(s):
    return re.sub(r"\D", "", str(s or ""))


def _norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def profile_contact():
    """{name, email, phone} from this bot's My profile ("" when not set)."""
    try:
        import autobid_qbank as qbank
        p = qbank.fetch_profile()
    except Exception:
        return {"name": "", "email": "", "phone": ""}
    name = str(p.get("name") or "").strip() or " ".join(
        x for x in (str(p.get("first_name") or "").strip(), str(p.get("last_name") or "").strip()) if x)
    return {"name": name, "email": str(p.get("email") or "").strip(),
            "phone": str(p.get("phone") or "").strip()}


def _differs(key, have, want):
    if not want:
        return False
    if key == "phone":
        return _digits(have) != _digits(want)
    return _norm(have) != _norm(want)


def with_profile(base):
    """A copy of the base resume whose name / email / phone are My profile's (a value that
    only differs in format, e.g. 310-981-3618 vs 3109813618, keeps the resume's format)."""
    contact = profile_contact()
    basics = dict((base or {}).get("basics") or {})
    changed = [k for k in ("name", "email", "phone") if _differs(k, basics.get(k), contact[k])]
    if not changed:
        return base
    for k in changed:
        basics[k] = contact[k]
    return {**base, "basics": basics}


def resume_is_current(pdf):
    """False when the resume made earlier for this job shows another name / email / phone than
    My profile now (you changed My profile): it must be written again."""
    try:
        data = json.loads(Path(str(pdf)).with_name("resume.json").read_text(encoding="utf-8"))
        basics = data.get("basics") or {}
    except Exception:
        return True      # no resume.json to compare with: keep the old behaviour
    contact = profile_contact()
    return not any(_differs(k, basics.get(k), contact[k]) for k in ("name", "email", "phone"))
