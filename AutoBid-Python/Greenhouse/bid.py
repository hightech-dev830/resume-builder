"""Apply to MyGreenhouse / boards.greenhouse.io jobs.

    python bid.py --dry-run --jobs-file ids.json
    python bid.py --jobs-file ids.json

Flow (from your screenshots):
  1. Open remembered Apply link (Picture 3)
  2. The AI writes the tailored resume JSON (PDF + Word, saved to the DB); on the form,
     First/Last/Email/Phone come from My profile and every other field is answered by the
     AI in one call from that resume JSON (no answer bank)
  3. Delete the pre-uploaded base resume (X) and upload the AI-tailored PDF (Picture 4)
  4. Click Submit application
  5. If Greenhouse shows the 8-character email security code step, read it from
     Gmail or Outlook ("Codes from") in the separate mail Chrome (.browser-profile-mail)
     and submit again

Apply always opens TWO Playwright Chromes: Greenhouse bid + mail (Gmail or Outlook).
"""
import argparse
import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

import config  # noqa: F401  (first: puts AutoBid-Python/common on sys.path)
import ai_answers
from web_ai import one_chat
import remote
import ai_fill
import answers as bank_mod
import db
import gh_fill as gf
import greenhouse_browser as gh
from browser import open_mail_browser, profile_busy
from config import (BATCH_SIZE, BATCH_WAIT_MIN, TAILORED_RESUME,
                    stop_requested, wait_while_paused)
from mail_code import MAIL_LABEL, normalize_provider, wait_mail_login
from notify import notify
from resume import (make_cover_letter, render_resume, resume_for_answers, resume_is_current,
                    write_resume_json)
import ai_settings
from form_rules import ORANGE, RED, YELLOW, banner, is_ai_check, open_question

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def load_jobs(conn, ids):
    if not ids:
        return []
    ph = ",".join("?" * len(ids))
    return conn.execute(
        f"SELECT * FROM jobs WHERE id IN ({ph}) AND is_active=1 "
        f"ORDER BY COALESCE(published_at, first_seen_at) DESC",
        ids).fetchall()


def reusable_resume(job):
    """The resume PDF made earlier for this job (a retry), or None when there is none or it
    shows another name / email / phone than My profile now."""
    if job["resume_path"] and Path(job["resume_path"]).is_file():
        if resume_is_current(job["resume_path"]):
            print(f"    resume: reusing {job['resume_path']}")
            return job["resume_path"]
        print("    resume: made before My profile changed (other name / email / phone) - writing it again")
    return None


def save_resume(conn, ai, job, written):
    """Render the resume JSON the AI wrote as PDF + Word and save it (local DB: jobs + resumes table)."""
    started = time.time()
    pdf = render_resume(ai, db.job_for_ai(job), written, source="greenhouse")
    model = (getattr(ai, "last_model", None) or ai.model or "")
    db.set_resume(conn, job["id"], pdf, ai_provider=ai.provider, ai_model=model)
    print(f"    resume PDF + Word ready in {time.time() - started:.0f}s: {pdf}")
    return pdf


def tailored_resume(conn, ai, job):
    """The job's tailored resume PDF: made once, reused on a retry."""
    pdf = reusable_resume(job)
    if pdf:
        return pdf
    print(f"    writing tailored resume with {ai.provider} ...")
    return save_resume(conn, ai, job, write_resume_json(ai, db.job_for_ai(job)))


def _options(q):
    raw = _qget(q, "options") or "[]"
    try:
        opts = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        opts = []
    return [str(o.get("label") or o.get("value") or "") if isinstance(o, dict) else str(o)
            for o in opts or []]


def question_field(q):
    """A collected Greenhouse question -> the field shape common/ai_answers.py asks about."""
    qtype = _qget(q, "type") or "String"
    options = ["Yes", "No"] if qtype == "Boolean" else _options(q)
    kind = {"Boolean": "select", "ValueSelect": "select", "MultiValueSelect": "checkbox",
            "LongText": "textarea"}.get(qtype, "text")
    if kind in ("select", "checkbox") and not options:
        kind = "text"
    return {"label": _qget(q, "title") or _qget(q, "path"), "kind": kind, "options": options,
            "required": bool(_qget(q, "required")), "hint": (_qget(q, "description") or "").strip()}


def answer_questions(ai, job, items, bank, pdf=None, thread=False, resume_data=None):
    """Step 2 of a bid, BEFORE the job page opens: ONE AI call (in the resume's chat thread
    when thread=True) answers every collected question that is not a My profile field.
    Returns {("path"|"title", key): (value, multi)} for ai_fill to match to the live form."""
    todo = [i for i in items if i.get("source") == "AI" and _qget(i["q"], "type") != "File"
            and not is_ai_check(_qget(i["q"], "title"))]
    if not todo:
        if thread and ai is not None:
            ai.finish_web_chat()     # nothing to ask: close the resume's chat thread
        return {}
    if ai is None:
        raise RuntimeError("AI is not set up, but this job has questions the AI must answer")
    fields = [question_field(i["q"]) for i in todo]
    got, missing = ai_answers.ask(
        ai, fields, db.job_for_ai(job), bank=bank, pdf=pdf, site="Greenhouse",
        known=ai_answers.known_answers(items, lambda it: _qget(it["q"], "title")),
        thread=thread, resume_data=resume_data)
    for m in missing:
        print(f"    ! AI: {m} - asked again on the form")
    pre = {}
    for n, val in got.items():
        q = todo[n]["q"]
        ans = (val, fields[n]["kind"] == "checkbox")
        path = (_qget(q, "path") or "").strip().lower()
        if path:
            pre[("path", path)] = ans
        title = _ntitle(_qget(q, "title"))
        if title:
            pre.setdefault(("title", title), ans)
    return pre


def ask_fields(ai, job, fields, items, bank, pdf):
    """Ask the AI about live form fields that are still empty, in ONE call, based on the
    tailored resume.json written for this job. Returns (plan [(f, value, multi)], problems)."""
    asked = [dict(f, required=True) for f in fields]
    print(f"    {len(asked)} required field(s) still empty: "
          + "; ".join(f["label"][:40] for f in asked[:5]))
    if ai is None:
        return [], [f"{f['label'][:50]} (no answer, no AI set up)" for f in asked]
    try:
        got, missing = ai_answers.ask(
            ai, asked, db.job_for_ai(job), bank=bank, pdf=pdf, site="Greenhouse",
            known=ai_answers.known_answers(items, lambda it: _qget(it["q"], "title")),
            thread=True)      # the same chat as the resume + answers
    except Exception as e:
        return [], [f"AI did not answer: {str(e).splitlines()[0][:200]}"]
    plan = [(fields[n], v, fields[n]["kind"] == "checkbox" and not fields[n].get("single"))
            for n, v in got.items()]
    return plan, missing


def fill_gaps(page, conn, ai, job, items, bank, pdf):
    """Right before Submit: required fields still empty on the live form go to the AI again
    (tailored resume.json + questions) and are filled. Returns a problem text or None."""
    fields = [f for f in gf.scan_form(page)
              if f["required"] and not f["value"] and f["kind"] != "file" and f["label"]
              and not is_ai_check(f["label"])]
    if not fields:
        return None
    plan, problems = ask_fields(ai, job, fields, items, bank, pdf)
    failed = fill_plan(page, plan)
    problems += [f"{x[:50]} (could not fill)" for x in failed]
    page.wait_for_timeout(400)
    left = [f["label"] for f in gf.scan_form(page)
            if f["required"] and not f["value"] and f["kind"] != "file" and f["label"]]
    if left:
        return "no answer: " + "; ".join((problems or [x[:50] for x in left])[:4])
    return None


def ai_checks(page):
    """Labels of questions on the live form that ask whether an AI / bot fills it."""
    return list(dict.fromkeys(f["label"] for f in gf.scan_form(page) if f["label"] and is_ai_check(f["label"])))


def fill_open_questions(page, ai, job, items, bank, pdf):
    """Before Submit: optional open questions still empty (why this company, your most
    impactful work, how you measured success, ...) are answered by the AI from the tailored
    resume, in the same chat. A failure here never blocks the submit. Returns how many."""
    if ai is None:
        return 0
    fields = [f for f in gf.scan_form(page)
              if not f["required"] and not f["value"] and f["label"]
              and f["kind"] in ("textarea", "text") and open_question(f["label"], f["kind"])
              and not is_ai_check(f["label"])]
    if not fields:
        return 0
    print(f"    {len(fields)} optional open question(s) - answering them too: "
          + "; ".join(f["label"][:40] for f in fields[:5]))
    try:
        got, missing = ai_answers.ask(
            ai, [dict(f, required=True) for f in fields], db.job_for_ai(job), bank=bank, pdf=pdf,
            site="Greenhouse", known=ai_answers.known_answers(items, lambda it: _qget(it["q"], "title")),
            thread=True)
    except Exception as e:
        print(f"    ! optional questions left empty - AI did not answer: {str(e).splitlines()[0][:150]}")
        return 0
    plan = [(fields[n], v, False) for n, v in got.items() if str(v or "").strip()]
    failed = fill_plan(page, plan)
    for x in failed:
        print(f"    ! optional '{x[:40]}' left empty")
    return len(plan) - len(failed)


def _qget(q, key, default=""):
    try:
        if isinstance(q, dict):
            return q.get(key, default)
        v = q[key]
        return default if v is None else v
    except Exception:
        return default


def _ntitle(s):
    return gf.norm(str(s or "").strip().rstrip("?:*"))


def _basics(profile):
    name = (profile.get("name") or "").strip()
    first = (profile.get("first_name") or "").strip()
    last = (profile.get("last_name") or "").strip()
    if name and not (first or last):
        first, _, last = name.partition(" ")
    return {
        "first_name": first, "last_name": last, "email": profile.get("email") or "",
        "phone": profile.get("phone") or "", "candidate-location": profile.get("location") or "",
        "location": profile.get("location") or "",
        # phone country picker on job-boards forms (#country): required, not in the API questions
        "country": profile.get("country") or "United States",
    }


def fill_plan(page, plan):
    """Fill the planned fields. Returns the labels that could not be filled."""
    failed = []
    for f, value, multi in plan:
        shown = (", ".join(map(str, value)) if isinstance(value, list) else str(value))
        print(f"    · {(f['label'] or f['id'])[:55]}: {shown[:50]}")
        if not gf.fill_field(page, f, value, multi=multi):
            failed.append(f["label"] or f["id"])
    return failed


def swap_files(page, fields, ai, job, pdf):
    """Resume: always upload the tailored PDF, replacing one already attached.
    Cover letter: generated and swapped in when one is already attached, or it is required.
    Returns a problem text, or None."""
    if pdf:
        res = gf.file_field(fields, "resume")
        if not res or not gf.swap_file(page, res, pdf):
            return "resume upload failed"
    cov = gf.file_field(fields, "cover_letter")
    if cov and (cov.get("attached") or cov.get("required")):
        if not pdf:
            return "cover letter needed but there is no tailored resume to base it on"
        try:
            print(f"    writing cover letter with {ai.provider} ...")
            letter = make_cover_letter(ai, db.job_for_ai(job), pdf, source="greenhouse")
        except Exception as e:
            if cov.get("required"):
                return f"cover letter not written: {str(e).splitlines()[0][:160]}"
            print(f"    ! cover letter not written ({str(e).splitlines()[0][:120]}); "
                  f"keeping the attached one")
            return None
        if not gf.swap_file(page, cov, letter) and cov.get("required"):
            return "cover letter upload failed"
    return None


def _has_required_field_errors(page) -> bool:
    try:
        return bool(page.locator("text=/This field is required/i").count())
    except Exception:
        return False


def board_apply_url(job) -> str:
    """Direct Greenhouse job page: job-boards.greenhouse.io/{token}/jobs/{id}[#app].

    Prefer scraped apply_url; rebuild from org + gh id when needed. Never use the
    company careers listing alone.
    """
    raw = (job["apply_url"] or job["job_url"] or "").strip()
    org = (job["org"] or "").strip()
    # id is stored as "token:12345"
    jid = ""
    sid = str(job["id"] or "")
    if ":" in sid:
        token, jid = sid.split(":", 1)
        org = org or token
    if org and jid and jid.isdigit():
        return f"https://job-boards.greenhouse.io/{org}/jobs/{jid}#app"
    if "/jobs/" in raw:
        # Ensure we land on the application form section when possible
        if "#app" not in raw and "job-boards.greenhouse.io" in raw:
            return raw.split("#")[0] + "#app"
        return raw
    return raw


def fill_form(page, conn, ai, job, items, bank, fill_mode="ai", pdf=None, pre=None):
    """My profile fields straight from the profile; the answers written before the page
    opened (pre, answer_questions); every other empty field is answered by the AI in ONE
    call from the tailored resume JSON (ai_fill). No answer bank.
    fill_mode is kept for old callers and ignored."""
    return ai_fill.answer_empty_fields_ai(page, conn, ai, job, items, bank, _basics, fill_plan,
                                          pdf=pdf, pre=pre)


def apply_one(ctx, conn, ai, job, items, dry_run=False, mail_page=None, mail_provider="gmail",
              fill_mode="ai"):
    """One bid in ONE AI chat: resume -> answers -> bid (fields still empty before Submit go
    on in that chat); then the chat history is deleted, so the next job starts clean."""
    with one_chat(ai):
        return _apply_one(ctx, conn, ai, job, items, dry_run, mail_page, mail_provider, fill_mode)


def _apply_one(ctx, conn, ai, job, items, dry_run=False, mail_page=None, mail_provider="gmail",
               fill_mode="ai"):
    """One bid:
      1. AI chat: the tailored resume JSON
      2. AI, SAME chat thread: the answers to the collected questions (+ Question prompt,
         My profile); then the bot renders the resume as PDF + Word and saves it to the DB
      3. open the job page; My profile fields from the profile, the answers from step 2;
         a field step 2 did not know (only on the live form) -> one more AI call
      4. upload the resume; a required field still empty -> the AI again; Submit"""
    print(f"\n- {job['title']}  ({job['company'] or job['org']})  [{job['id']}]")
    apply_url = board_apply_url(job)
    if not apply_url:
        print("    ! no Apply link remembered — skip")
        db.set_status(conn, job["id"], "failed", "no apply_url")
        return "failed"
    print(f"    apply link: {apply_url}")

    def not_now(msg):
        # an AI problem is not the job's fault: it stays 'ready' and is tried again
        print(f"    ! {msg} (job stays ready)")
        conn.execute("UPDATE jobs SET note=? WHERE id=?", (msg, job["id"]))
        conn.commit()
        return "skipped"

    # 1) AI chat: the tailored resume JSON  2) SAME thread: the answers to the collected
    # questions  3) bot: PDF + Word, saved to the DB  - all before the job page opens
    bank = bank_mod.load_bank()
    needs_resume = bool(TAILORED_RESUME) or any(
        i.get("value") == bank_mod.TAILORED_PLACEHOLDER for i in items)
    pdf = reusable_resume(job) if needs_resume else None
    written = None
    if needs_resume and not pdf:
        print(f"    writing tailored resume JSON with {ai.provider} ...")
        started = time.time()
        try:
            written = write_resume_json(ai, db.job_for_ai(job), keep_chat=True)
        except Exception as e:
            return not_now(f"resume not written: {str(e).splitlines()[0][:200]}")
        print(f"    resume JSON written in {time.time() - started:.0f}s")
    answer_error, pre = None, {}
    try:
        pre = answer_questions(ai, job, items, bank, pdf, thread=written is not None,
                               resume_data=resume_for_answers(written) if written else None)
    except Exception as e:
        answer_error = e
    finally:
        if written is not None:
            ai.finish_web_chat()     # the resume + answers thread is done (no-op if closed)
    if written is not None:
        try:
            pdf = save_resume(conn, ai, job, written)
        except Exception as e:
            return not_now(f"resume PDF not made: {str(e).splitlines()[0][:200]}")
    for item in items:
        if item.get("value") == bank_mod.TAILORED_PLACEHOLDER:
            item["value"] = pdf
    if answer_error is not None:
        return not_now(f"answers not written: {str(answer_error).splitlines()[0][:200]}")

    page = None

    def needs_you(why, title="not finished - NOT submitted", color=ORANGE):
        print(f"    ! {' '.join(why.split())} — tab left open")
        if page is not None and not page.is_closed():
            banner(page, title, why[:600] + "\nFix it and press Submit yourself - the bot marks it "
                   "applied when Greenhouse confirms.", color)
        if dry_run:
            return "dry_run"
        db.set_status(conn, job["id"], "needs_you", why[:500])
        return "needs_you"

    page = ctx.new_page()
    page.set_default_timeout(10_000)   # a missing element fails fast instead of waiting 30 s
    try:
        # Go straight to the scraped job-board apply page (not MyGreenhouse browse).
        page.goto(apply_url, wait_until="domcontentloaded", timeout=120_000)
        gh.dismiss_cookies(page)
        page.wait_for_timeout(1200)
        # Some boards hide the form until "Apply" is clicked
        if not page.locator(
                "form#application-form, form[id*='application'], "
                "#first_name, input[name='job_application[first_name]'], "
                "#security-input-0").count():
            for text in ("Apply", "Apply for this job", "Submit application"):
                try:
                    btn = page.locator(f"a:has-text('{text}'), button:has-text('{text}')").first
                    if btn.count() and btn.is_visible():
                        btn.click(timeout=2500)
                        page.wait_for_timeout(1000)
                        break
                except Exception:
                    continue

        # 1) Focus the first input once so MyGreenhouse / Chrome autofill fills what it knows
        gf.prime_autofill(page)
        # 2) Answer only the fields that are still empty
        fields, problem = fill_form(page, conn, ai, job, items, bank, fill_mode, pdf, pre)
        if problem:
            return needs_you(problem)
        # 3) Resume / cover letter: replace what autofill attached with the generated files
        problem = swap_files(page, fields, ai, job, pdf)
        if problem:
            return needs_you(problem)
        # "If you're an LLM / AI / bot ...": never answered by the bot - it is yours (yellow note)
        checks = ai_checks(page)
        if checks:
            return needs_you("the form asks whether an AI fills it: " + " | ".join(c[:80] for c in checks)
                             + "\nThe other answers are filled in. Answer this question yourself.",
                             "this form asks whether an AI / bot is filling it - answer that yourself, "
                             "NOT submitted", YELLOW)
        # 4) Before Submit: a required field still empty goes to the AI again
        problem = fill_gaps(page, conn, ai, job, items, bank, pdf)
        if problem:
            return needs_you(problem, "questions without an answer - NOT submitted")
        extra = fill_open_questions(page, ai, job, items, bank, pdf)
        if extra:
            print(f"    answered {extra} optional open question(s)")

        if dry_run:
            print("    dry-run: filled, not submitting (tab left open)")
            return "dry_run"

        # Submit click alone is NOT success — success = URL changes afterward.
        url_before = page.url or ""
        if not gh.click_submit(page):
            return needs_you("Submit application button not found", "NOT submitted", RED)

        outcome = gh.wait_after_submit(page, url_before, timeout_ms=60_000)

        # Validation left us on the same URL (a field still empty): answer the empties, retry once
        if outcome == "unchanged" and _has_required_field_errors(page):
            print("    form still has required-field errors — filling empty fields + Submit again …")
            _, problem = fill_form(page, conn, ai, job, items, bank, fill_mode, pdf, pre)
            if not problem:
                problem = fill_gaps(page, conn, ai, job, items, bank, pdf)
            if problem:
                return needs_you(problem)
            page.wait_for_timeout(600)
            url_before = page.url or ""
            if gh.click_submit(page):
                outcome = gh.wait_after_submit(page, url_before, timeout_ms=60_000)

        if outcome == "confirmed":
            db.set_status(conn, job["id"], "applied", "url changed after submit")
            print(f"    ✓ applied (url changed → {page.url})")
            page.close()
            return "applied"

        if outcome == "email_verify" or gh.has_email_verification(page):
            company = (job["company"] or job["org"] or "").strip()
            ok = gh.handle_email_verification(
                page, mail_page, company=company, wait_sec=90, provider=mail_provider)
            if ok:
                db.set_status(conn, job["id"], "applied",
                              "url changed after email code")
                print(f"    ✓ applied (email code + url changed → {page.url})")
                page.close()
                return "applied"
            return needs_you("email security code: the bot could not enter it - type the code "
                             "from your mailbox", "email security code needed - NOT submitted")

        # Still on the same URL → do not mark applied; keep tab for you
        why = "submit clicked but url did not change"
        if _has_required_field_errors(page):
            why = "submit blocked — required fields still empty"
        return needs_you(f"{why} - no confirmation from Greenhouse. If it was submitted, close "
                         f"the tab", "no confirmation after Submit - please check this tab")
    except Exception as e:
        needs_you(f"bot error: {str(e).splitlines()[0][:300]}", "NOT applied - the bot hit an error", RED)
        # Do not close the page — you finish / inspect in Greenhouse Chrome
        return "needs_you"


def check_watch(conn, watch):
    """Tabs left for you (status 'needs_you'): when YOU finish one and Greenhouse shows its
    confirmation, mark it applied and close it. A tab you close unfinished stays 'needs_you'."""
    for job_id, (job, page) in list(watch.items()):
        try:
            if page.is_closed():
                del watch[job_id]
                continue
            if gh.application_confirmed(page):        # /confirmation or "thank you for applying"
                db.set_status(conn, job_id, "applied", "finished by you")
                print(f"  ✓ applied (finished by you): {job['title']}")
                page.close()
                del watch[job_id]
        except Exception:
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--jobs-file", help="JSON list of job ids")
    parser.add_argument("--job", action="append", default=[], help="job id (repeatable)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--batch", type=int, default=BATCH_SIZE)
    parser.add_argument("--ai", help="AI provider override")
    parser.add_argument("--model", help="AI model override")
    parser.add_argument("--mail", default="gmail", choices=["gmail", "outlook"],
                        help="mailbox that receives the Greenhouse security codes")
    parser.add_argument("--fill", default="ai", choices=["manual", "ai"],
                        help="ignored: the AI always answers the fields (from the tailored resume)")
    args = parser.parse_args(argv)
    ai_mode = True      # every non-profile field is answered by the AI (no answer bank)

    ids = list(args.job or [])
    if args.jobs_file:
        ids += json.loads(Path(args.jobs_file).read_text(encoding="utf-8"))
    ids = list(dict.fromkeys(ids))
    if not ids:
        sys.exit("Pass --job <id> or --jobs-file selection.json")

    conn = db.connect()
    jobs = load_jobs(conn, ids)
    if not jobs:
        sys.exit("No matching jobs in DB.")

    bank = bank_mod.load_bank()     # only My profile is used: the AI answers the questions

    need_ai = True      # the tailored resume and the answers
    ai = None
    problem = ai_settings.api_key_problem(args.ai or ai_settings.get("resume")[0]) if need_ai else None
    if problem and ai_mode:
        sys.exit(f"Apply needs an AI for the resume and the answers: {problem} (AI tab).")

    applied = failed = needs = skipped = 0
    mail_provider = normalize_provider(args.mail)
    mail_name = MAIL_LABEL[mail_provider]
    need_mail = not args.dry_run
    if need_mail and profile_busy("mail"):
        sys.exit(
            "Mail Chrome (.browser-profile-mail) is already open.\n"
            "Close “Open mail browser” first — Apply needs that profile to read "
            f"Greenhouse security codes from {mail_name}.")
    with sync_playwright() as pw:
        mail_ctx = None
        mail_page = None
        if need_mail:
            print(f"Opening Greenhouse Chrome + mail Chrome ({mail_name} for security codes) …")
        else:
            print("Opening Greenhouse Chrome (dry-run — mail Chrome skipped) …")
        ctx = gh.open_ctx(pw)
        if need_mail:
            mail_ctx = open_mail_browser(pw)
            mail_page = mail_ctx.new_page()
            try:
                print(f"Checking {mail_name} in mail Chrome …")
                if not wait_mail_login(mail_page, mail_provider, timeout_sec=300):
                    raise RuntimeError(
                        f"{mail_name} not signed in on mail Chrome.\n"
                        "Use “Open mail browser”, sign in with the address you put on "
                        "applications, close that window, then Apply again.")
            except Exception as e:
                try:
                    mail_ctx.close()
                except Exception:
                    pass
                try:
                    ctx.close()
                except Exception:
                    pass
                sys.exit(str(e))

        # Apply uses scraped job-boards …/jobs/<id> URLs — no MyGreenhouse browse/login.
        ai = None
        if need_ai:
            from web_ai import PROVIDERS
            provider = args.ai or ai_settings.get("resume")[0]
            # browser AI needs the Greenhouse context
            ai = ai_settings.make_ai("resume", ctx if provider in PROVIDERS else None,
                                     args.ai, args.model)

        batch = max(1, args.batch)
        keep_open = False  # True once any bid did not fully finish in-browser
        # One application per company: skip companies already applied to (earlier runs),
        # and after one successful application in this run, skip that company's other jobs.
        done_orgs = db.applied_orgs(conn)
        tried_orgs = set()   # companies already attempted in this run
        watch = {}           # job id -> (job, tab) left for you: 'applied' once you finish it
        try:
            for n, job in enumerate(jobs, 1):
                if wait_while_paused() or stop_requested():
                    print("Stopped.")
                    keep_open = True
                    break
                org = (job["org"] or "").strip()
                why = remote.job_reason(job)
                if why:      # remote jobs only
                    print(f"  skip {job['title']} ({job['company'] or org}): not remote ({why})")
                    skipped += 1
                    continue
                if org in done_orgs:
                    print(f"  skip {job['title']} ({job['company'] or org}): "
                          f"already applied at this company")
                    skipped += 1
                    continue
                if org in tried_orgs and not args.dry_run:
                    print(f"  skip {job['title']} ({job['company'] or org}): "
                          f"another job at this company was already tried in this run")
                    skipped += 1
                    continue
                items = bank_mod.resolve_job(conn, job["id"], bank)
                # profile name/email required for Greenhouse forms
                profile = bank["profile"]
                if bank_mod._is_empty(profile.get("email")) or (
                        bank_mod._is_empty(profile.get("name"))
                        and bank_mod._is_empty(profile.get("first_name"))):
                    print("  ! fill My profile (name + email) before Apply")
                    keep_open = True
                    break
                tabs_before = list(ctx.pages)
                state = apply_one(
                    ctx, conn, ai, job, items, dry_run=args.dry_run, mail_page=mail_page,
                    mail_provider=mail_provider)
                if state == "needs_you":
                    # you may finish it: marked applied once Greenhouse confirms it
                    for p in ctx.pages:
                        if p not in tabs_before and not p.is_closed():
                            watch[job["id"]] = (job, p)
                if state in ("needs_you", "dry_run"):
                    print("    tab kept open for you - going on with the next job")
                try:   # web AI: back to its chat tab for the next bid; the kept tab stays behind
                    if ai is not None and getattr(ai, "page", None) is not None and not ai.page.is_closed():
                        ai.page.bring_to_front()
                except Exception:
                    pass
                if state in ("applied", "needs_you"):
                    # needs_you = submitted or left open for you to finish: still one per company
                    tried_orgs.add(org)
                if state == "applied":
                    done_orgs.add(org)
                    applied += 1
                elif state == "needs_you":
                    needs += 1
                    keep_open = True
                elif state == "dry_run":
                    skipped += 1
                    keep_open = True  # dry-run tabs stay for review
                elif state == "skipped":
                    skipped += 1
                else:
                    failed += 1
                    keep_open = True
                # Optional cool-down only when BATCH_WAIT_MIN > 0 (default is 0 = no pause)
                wait_sec = max(0, int(BATCH_WAIT_MIN * 60))
                if wait_sec > 0 and n % batch == 0 and n < len(jobs):
                    print(f"  batch pause {BATCH_WAIT_MIN} min "
                          f"(finished {n}/{len(jobs)}; next job after cool-down) …")
                    end = time.time() + wait_sec
                    last_left = None
                    while time.time() < end:
                        if stop_requested() or wait_while_paused():
                            keep_open = True
                            break
                        left = int(end - time.time())
                        if last_left is None or left // 15 != last_left // 15:
                            print(f"  batch pause … {max(0, left)}s left "
                                  f"({n}/{len(jobs)} done)")
                            last_left = left
                        time.sleep(1)
                elif n < len(jobs):
                    print(f"  → next job ({n}/{len(jobs)} done, no pause)")
        finally:
            try:
                if ai:
                    ai.finish_web_chat()
            except Exception:
                pass
            open_pages = [p for p in ctx.pages if not p.is_closed()]
            # Also keep browsers if any apply tabs are still open
            if open_pages and (needs or args.dry_run or failed):
                keep_open = True
            if keep_open and open_pages:
                why = []
                if needs:
                    why.append(f"{needs} need you")
                if args.dry_run:
                    why.append(f"{skipped} dry-run")
                if failed:
                    why.append(f"{failed} failed")
                label = ", ".join(why) or "unfinished bid(s)"
                notify("AutoBid Greenhouse", f"Chrome kept open — {label}")
                print(f"\nChrome kept open ({label}).")
                print("All selected jobs are done — this is not a batch pause.")
                print("Finish or confirm in Greenhouse Chrome, then close that window "
                      "(or press Stop now).")
                if mail_ctx is not None:
                    print("Mail Chrome stays open too (security codes).")
                # Wait until you close Greenhouse Chrome (or Stop now)
                while True:
                    if stop_requested():
                        print("Stop requested — closing browsers.")
                        break
                    try:
                        alive = [p for p in ctx.pages if not p.is_closed()]
                    except Exception:
                        alive = []
                    if not alive:
                        print("Greenhouse Chrome closed — wrapping up.")
                        break
                    check_watch(conn, watch)
                    time.sleep(2)
            elif keep_open and not open_pages:
                print("\nUnfinished bids, but no tabs left — closing browsers.")
            # Close only after wait (or when every bid fully applied)
            try:
                ctx.close()
            except Exception:
                pass
            if mail_ctx is not None:
                try:
                    mail_ctx.close()
                except Exception:
                    pass

    print(f"\nDone — applied {applied}, needs_you {needs}, failed {failed}, skipped/dry {skipped}")


if __name__ == "__main__":
    import activity   # the dashboard shows it as running
    with activity.running("bid"):
        main()
