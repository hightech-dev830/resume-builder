"""Resume settings of ONE bot, edited in that bot's Resume tab (nothing is read from other apps).

    AutoBid-Python/resume_settings-ashby.json        (…-greenhouse.json, …)
    {
      "prompt":       the resume prompt (what the tailored resume should say)
      "cover_prompt": the cover-letter prompt
      "answer_prompt": the question prompt (how the application questions are answered,
                      from the tailored resume JSON + My profile + the job)
      "base_resume":  the base resume JSON (basics, work, education, skills, …)   } fallback only:
      "template":     PDF template id (kevin, professional, …)                     } the ACTIVE
      "file_base":    (see below)                                                  } profile's win
      "output_dir":   folder for the bids: <output_dir>/<bot>/<date>/<Company>/<Role>/
      "file_base":    file name start: <file_base>_Resume.pdf / <file_base>_CoverLetter.pdf
    }

Created on first use: from this PC's earlier settings when it can (one time only: Resume
Builder's saved prompt / base resume / template / folder, and an old local resume_prompt file),
else from the built-in defaults of the bot's own resume engine (common/engine).
"""
import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = Path(__file__).resolve().parent / "resume_bridge.js"
FIELDS = ("prompt", "cover_prompt", "answer_prompt", "base_resume", "template", "output_dir",
          "file_base")
DEFAULT_DIR = Path.home() / "Documents" / "Resume_bot"

# How the AI answers the application questions of a job (common/ai_answers.py adds the
# candidate profile, the tailored resume JSON, the job and the questions after it).
DEFAULT_ANSWER_PROMPT = """You fill in a job application form for the candidate. Answer every question below.

Rules:
- The <resume> is the tailored resume sent with THIS application. Answers about experience, skills, projects, employers, education and years must agree with it.
- <candidate_profile> facts are exact: name, contact details, location, work authorization, visa sponsorship, salary and links come from it.
- Work authorization, visa sponsorship, citizenship, criminal history, disability, veteran status, gender, race and other personal facts: ONLY from the profile. Demographic questions with a "decline / prefer not to say" option use it when the profile does not tell.
- Questions with options: the answer MUST be one of the listed options, copied exactly. Multi choice: join several options with " | ".
- Single checkbox (consent / agree / certify / acknowledge): "Yes".
- Free-text questions (why this company, about a project, motivation): 2-5 plain, specific first-person sentences from the resume and this job. No hype, no em dashes.
- Salary / compensation: the profile value, else the job's posted range. A number field gets a plain number (e.g. 150000), no currency sign or text.
- Start date / availability: "2 weeks" (or the closest option).
- Years with a skill: a realistic number from the resume dates.
- Never invent employers, degrees, licenses, URLs or contact details that are not in the profile / resume. Do not refuse; answer every REQUIRED question."""

_defaults_cache = None


def bot():
    import ai_settings
    return ai_settings._bot_key() or "autobid"


def path():
    return ROOT / f"resume_settings-{bot()}.json"


def _node(*args):
    res = subprocess.run(["node", str(BRIDGE), *args], capture_output=True, text=True,
                         encoding="utf-8", timeout=300,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if res.returncode != 0:
        raise RuntimeError(f"resume_bridge.js {args[0]} failed: {res.stderr.strip()[-500:]}")
    return json.loads(res.stdout)


def defaults():
    """Built-in values of the bot's resume engine: prompt, coverPrompt, base, rules, schema, templates."""
    global _defaults_cache
    if _defaults_cache is None:
        _defaults_cache = _node("defaults")
    return _defaults_cache


def _file_base(base_resume):
    name = ((base_resume or {}).get("basics") or {}).get("name") or ""
    return re.sub(r"[^A-Za-z0-9]+", "", name) or "Resume"


def _seed():
    """First start: this PC's earlier settings (one time), else the built-in defaults."""
    d = defaults()
    s = {"prompt": d["prompt"], "cover_prompt": d["coverPrompt"], "answer_prompt": DEFAULT_ANSWER_PROMPT,
         "base_resume": d["base"], "template": "kevin", "output_dir": str(DEFAULT_DIR), "file_base": ""}
    try:   # what the bot used before it had its own settings (Resume Builder, Supabase)
        import supabase_db as supa
        keys = ["prompt_resume", "prompt_cover", "base_resume", "default_template",
                f"local_output_dir_{'win32' if os.name == 'nt' else 'linux'}"]
        rows = supa.request("GET", "settings", {"select": "key,value", "key": supa.in_list(keys)}) or []
        old = {r["key"]: (r["value"] or "").strip() for r in rows}
        if old.get("prompt_resume"):
            s["prompt"] = old["prompt_resume"]
        if old.get("prompt_cover"):
            s["cover_prompt"] = old["prompt_cover"]
        if old.get("base_resume"):
            s["base_resume"] = json.loads(old["base_resume"])
        if old.get("default_template"):
            s["template"] = old["default_template"]
        if old.get(keys[-1]):
            s["output_dir"] = old[keys[-1]]
        print(f"  {path().name}: copied your earlier Resume Builder resume settings (one time)")
    except Exception:
        pass
    try:   # an earlier "local prompt (AutoBid only)" wins over the shared one
        import ai_settings
        if ai_settings.load().get("prompt_source") == "local" and ai_settings.local_prompt():
            s["prompt"] = ai_settings.local_prompt()
    except Exception:
        pass
    s["file_base"] = _file_base(s["base_resume"])
    return s


# Per profile (Profiles tab, common/profiles.py), not in this file any more:
PROFILE_FIELDS = ("base_resume", "template", "file_base")


def _profile_part():
    """base_resume / template / file_base / stack_mode / instructions of the ACTIVE profile
    ({} when it has no usable base resume yet: the bot-wide values are used)."""
    try:
        import profiles
        p = profiles.active(bot())
    except Exception:
        return {}
    out = {"profile_name": p["name"], "profile_id": p["id"],
           "stack_mode": p["prefs"].get("stack_mode") or "adjacent",
           "instructions": p["prefs"].get("instructions") or ""}
    if p["prefs"].get("template"):
        out["template"] = p["prefs"]["template"]
    if p["prefs"].get("file_base"):
        out["file_base"] = p["prefs"]["file_base"]
    if not check_base_resume(p.get("resume")):
        out["base_resume"] = p["resume"]
    return out


def load():
    """The bot's prompts + output folder, with the ACTIVE profile's base resume, template and
    file name (and its stack_mode / instructions / profile_name)."""
    s = _load_file()
    s.update(_profile_part())
    return s


def _load_file():
    p = path()
    try:
        s = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        s = _write_file(_seed())        # the file only: the profile's resume is not touched
    except Exception as e:
        raise RuntimeError(f"{p.name} is not valid JSON ({e}); fix or delete it") from e
    d = None
    for k in FIELDS:
        if s.get(k) in (None, "", {}):
            d = d or _seed_light()
            s[k] = d[k]
    return s


def _seed_light():
    d = defaults()
    return {"prompt": d["prompt"], "cover_prompt": d["coverPrompt"],
            "answer_prompt": DEFAULT_ANSWER_PROMPT, "base_resume": d["base"],
            "template": "kevin", "output_dir": str(DEFAULT_DIR), "file_base": _file_base(d["base"])}


def check_base_resume(base):
    """A problem text, or None when the base resume JSON can be used."""
    if not isinstance(base, dict):
        return "the base resume must be a JSON object { ... }"
    basics = base.get("basics")
    if not isinstance(basics, dict) or not str(basics.get("name") or "").strip():
        return 'it needs "basics" with your "name"'
    if not isinstance(base.get("work"), list) or not base["work"]:
        return 'it needs "work": [ ... ] with at least one job'
    return None


def save(s):
    """Save the bot-wide settings (prompts, output folder). base_resume / template / file_base
    given here go to the ACTIVE profile."""
    prof = {k: s[k] for k in PROFILE_FIELDS if k in s}
    if prof:
        problem = check_base_resume(prof.get("base_resume")) if "base_resume" in prof else None
        if problem:
            raise ValueError(f"Base resume JSON: {problem}")
        import profiles
        fields = {"prefs": {k: prof[k] for k in ("template", "file_base") if k in prof}}
        if "base_resume" in prof:
            fields["resume"] = prof["base_resume"]
        profiles.update_active(fields, bot())
    _write_file({**_load_file(), **{k: s[k] for k in FIELDS if k in s and k not in PROFILE_FIELDS}})
    return load()


def _write_file(s):
    """resume_settings-<bot>.json as given (bot-wide values + fallback base resume)."""
    s = {k: s[k] for k in FIELDS if k in s}
    problem = check_base_resume(s.get("base_resume"))
    if problem:
        raise ValueError(f"Base resume JSON: {problem}")
    if not str(s.get("file_base") or "").strip():
        s["file_base"] = _file_base(s["base_resume"])
    s["file_base"] = re.sub(r'[<>:"/\\|?*]+', "", s["file_base"]).strip() or "Resume"
    path().write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")
    return s
