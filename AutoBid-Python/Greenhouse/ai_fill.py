"""How the Greenhouse bid bot fills a form (the only fill mode; no answer bank):

  1. scan the live form; open every dropdown once to read ALL its options
  2. name / email / phone / location come straight from My profile (no AI)
  3. every other empty field goes to the AI in ONE call (common/ai_answers.py): the bot's
     Question prompt, My profile, the tailored resume.json written for this job, the job
     description and the fields with their options
  4. choice answers are matched to an offered option; text answers are typed as written
"""
from __future__ import annotations

import re

import ai_answers as shared
import answers as bank_mod
import db
import gh_fill as gf
from form_rules import is_ai_check

MAX_OPTIONS = shared.MAX_OPTIONS   # options read per dropdown (x3)


# ------------------------------------------------------------------ 1. read all options

def probe_options(page, fields):
    """Open each dropdown (react-select) that has no options listed yet and read them all.
    Type-ahead boxes (location, school ...) show nothing until you type: they stay [] and
    are answered with text, then picked by gf.fill_field."""
    n = 0
    for f in fields:
        if f["kind"] != "combobox" or f["options"] or f["value"]:
            continue
        loc = gf._locate(page, f)
        if loc is None or not loc.count():
            continue
        try:
            loc.click(timeout=2500)
            opts = gf.read_options(page, 700)
            if not opts:
                page.keyboard.press("ArrowDown")   # react-select opens its menu on ArrowDown
                opts = gf.read_options(page, 700)
            f["options"] = list(dict.fromkeys(opts))[:MAX_OPTIONS * 3]
            n += bool(opts)
        except Exception:
            pass
        finally:
            try:
                page.keyboard.press("Escape")
                loc.evaluate("e => e.blur()")
            except Exception:
                pass
            page.wait_for_timeout(80)
    return n


# ------------------------------------------------------------------ 2. profile fields

def profile_value(f, profile, basics):
    """The My profile value for a contact / profile field, or None."""
    val = basics.get((f["id"] or "").lower()) or None
    if val is None:
        pkey = bank_mod.profile_key({"path": f["id"] or f["name"] or "", "title": f["label"]})
        if pkey and pkey != "resume_file" and not bank_mod._is_empty(profile.get(pkey)):
            val = profile[pkey]
    return val


# autofilled fields that are replaced when they differ from My profile (text boxes and
# type-ahead boxes such as Location; dropdowns / ticks are left as autofill set them)
OVERRIDE_KINDS = ("text", "textarea", "combobox")


def _differs(f, have, want):
    """True when an autofilled value is not My profile's value (format differences ignored)."""
    if isinstance(want, (list, tuple)):
        return False
    h, w = str(have or "").strip().lower(), str(want or "").strip().lower()
    if not w:
        return False
    if "phone" in ((f.get("id") or "") + " " + (f.get("label") or "")).lower():
        hd, wd = re.sub(r"\D", "", h), re.sub(r"\D", "", w)
        return hd[-10:] != wd[-10:]
    norm = lambda x: re.sub(r"[^a-z0-9@.]+", " ", x).strip()   # noqa: E731
    h, w = norm(h), norm(w)
    if f["kind"] == "combobox":
        # a picked suggestion is longer ("Austin, Texas, United States" for "Austin, TX")
        return not (h.startswith(w.split(" ")[0]) or w.startswith(h.split(" ")[0]))
    return h != w


# ------------------------------------------------------------------ 3. the AI call
# (common/ai_answers.py: the prompt, the tailored resume.json and the option matching are
#  shared with the Ashby bot)

def ai_answers(ai, fields, bank, items, job_row, pdf=None):
    """One AI call for all `fields`. Returns (plan [(f, value, multi)], missing [label])."""
    got, missing = shared.ask(
        ai, fields, db.job_for_ai(job_row), bank=bank, pdf=pdf, site="Greenhouse",
        known=shared.known_answers(items, lambda it: (it["q"].get("title") if isinstance(it["q"], dict)
                                                      else it["q"]["title"])))
    plan = [(fields[n], v, fields[n]["kind"] == "checkbox" and not fields[n].get("single"))
            for n, v in got.items()]
    return plan, missing


# ------------------------------------------------------------------ 4. the fill

def pre_answer(f, pre):
    """The answer written before the page opened (bid.answer_questions) for this live field:
    matched by the question's field name / id, else by its title. (value, multi) or None."""
    if not pre:
        return None
    for k in (f.get("id"), f.get("name"), (f.get("name") or "").removesuffix("[]")):
        k = (k or "").strip().lower()
        if k and ("path", k) in pre:
            return pre[("path", k)]
    title = gf.norm(str(f.get("label") or "").strip().rstrip("?:*"))
    if not title:
        return None
    if ("title", title) in pre:
        return pre[("title", title)]
    if len(title) >= 20:     # long questions: the page may cut or extend the label text
        for (kind, t), ans in pre.items():
            if kind == "title" and len(t) >= 20 and (t.startswith(title[:40]) or title.startswith(t[:40])):
                return ans
    return None


def answer_empty_fields_ai(page, conn, ai, job, items, bank, basics_fn, fill_plan, pdf=None, pre=None):
    """Answer every empty field of the live form: My profile fields from the profile, the
    collected questions with the answers written before the page opened (pre), the rest with
    one more AI call. Returns (fields, problem)."""
    if ai is None:
        return gf.scan_form(page), "AI fill mode, but no AI is set up (AI tab)"
    fields = gf.scan_form(page)
    profile = bank["profile"]
    basics = basics_fn(profile)
    plan, ask = [], []
    replaced = []
    for f in fields:
        if f["kind"] == "file" or not f["label"]:
            continue
        if is_ai_check(f["label"]):
            continue        # "If you're an LLM ..." - never answered by the bot (bid.py hands it to you)
        if f["value"]:
            # filled by MyGreenhouse / Chrome autofill: keep it, unless it is a My profile
            # field that now says something else (you changed My profile)
            val = profile_value(f, profile, basics) if f["kind"] in OVERRIDE_KINDS else None
            if val is not None and _differs(f, f["value"], val):
                plan.append((f, val, False))
                replaced.append(f["label"])
            continue
        val = profile_value(f, profile, basics)
        if val is not None:
            plan.append((f, val, False))
            continue
        ans = pre_answer(f, pre)
        if ans is not None:
            plan.append((f, ans[0], ans[1] or isinstance(ans[0], list)))
        else:
            ask.append(f)
    if replaced:
        print(f"    autofill differs from My profile, replaced: {'; '.join(x[:30] for x in replaced[:6])}")
    if any(f["kind"] == "combobox" and not f["options"] for f in ask):
        n = probe_options(page, ask)
        print(f"    read the options of {n} dropdown(s)")
    missing = []
    if ask:
        try:
            ai_plan, missing = ai_answers(ai, ask, bank, items, job, pdf)
        except Exception as e:
            return fields, f"AI fill failed: {str(e).splitlines()[0][:200]}"
        plan += ai_plan
    print(f"    {len(plan)} empty field(s) to answer ({len(ask)} not known before the page opened, "
          f"asked to the AI now)")
    failed = fill_plan(page, plan)
    if failed:
        print(f"    ! could not fill: {'; '.join(x[:40] for x in failed[:5])}")
    if missing:
        return fields, "AI could not answer: " + "; ".join(missing[:4])
    return fields, None
