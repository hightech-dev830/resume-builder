"""Step 3: apply to jobs in BATCH MODE.

  1. Per job: the AI writes the tailored resume JSON (PDF + Word, saved to the DB), then
     answers every REQUIRED question from that resume JSON + My profile in one call
     (no answer bank). Open the job, upload, fill, click "Submit Application".
       - no bot check  -> submitted, tab closed, status 'applied'
       - bot check     -> tab left open, status 'needs_you'
  2. One notification: "N applications are waiting for you". Solve the bot checks
     tab after tab; each one finishes and closes by itself when you solve it.
  3. Next batch.

Usage:
    python bid.py                 # all jobs whose required answers are complete
    python bid.py --dry-run       # fill forms but do NOT submit (check the result)
    python bid.py --job <job-id>  # only this job
    python bid.py --batch 3       # override BATCH_SIZE

Requires:  pip install playwright   (uses your installed Google Chrome)
"""
import argparse
import json
import re
import sys
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
except ImportError:
    sys.exit("Playwright is missing. Run:  pip install playwright")

import answers as bank_mod
import db
from config import (APPLY_LIMITS, BATCH_SIZE, BATCH_WAIT_MIN, TAILORED_RESUME,
                    stop_requested, wait_while_paused)
# shared modules (AutoBid-Python/common, put on sys.path by config)
from browser import open_browser
from captcha import detect_captcha, captcha_solved
from notify import notify
from resume import render_resume, resume_for_answers, resume_is_current, write_resume_json
import ai_answers
from web_ai import one_chat
import remote
import ai_settings

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

FORM_READY = "#_systemfield_name, .ashby-application-form-field-entry"
SUBMIT_BTN = "button[class*='submitButton'], button.ashby-application-form-submit-button"

# Ashby's Application tab when they will not take applications for this posting
_UNAVAILABLE_RE = re.compile(
    r"application submission is unavailable|submission is unavailable at this time|"
    r"no longer accepting applications|this job is no longer|applications (are|have been) closed",
    re.I)


def page_says_submission_unavailable(page) -> bool:
    """True when Ashby shows the red 'Application submission is unavailable…' box (no form)."""
    try:
        text = page.locator("body").inner_text(timeout=3000) or ""
    except Exception:
        return False
    if _UNAVAILABLE_RE.search(text):
        return True
    try:
        if page.locator("text=/Application submission is unavailable/i").count():
            return True
    except Exception:
        pass
    return False

_OUTCOME_JS = r"""() => {
  const text = document.body.innerText || '';
  const form = document.querySelector('#_systemfield_name, .ashby-application-form-field-entry');
  // Applied ONLY on Ashby's confirmation: its success box, or the form is gone AND the page
  // says the application was sent. ("Thank you for your interest" is printed on many forms
  // and job pages - it is not a confirmation; neither is a page without the form.)
  if (document.querySelector('.ashby-application-form-success-container') ||
      (!form && /submitted successfully|thank(s| you)( so much)? for (applying|your application)|application (was |has been )?(successfully )?(submitted|received|sent)|we('ve| have) received your application/i.test(text)))
    return {state: 'success'};
  // Ashby's information box "This job has application limits ..." is shown on many forms
  // all the time - it is NOT an error. Only a message that a limit was REACHED counts.
  const notice = t => /^this job has application limits/i.test(t) || /candidates may not (apply|re-apply)/i.test(t);
  const visible = e => e.offsetParent !== null || getComputedStyle(e).position === 'fixed';
  const msgs = [...document.querySelectorAll('[class*="error" i], [role="alert"], [class*="toast" i]')]
    .filter(e => visible(e) && e.id !== 'autobid-banner')
    .map(e => e.innerText.trim()).filter(t => t && t.length < 400 && !notice(t));
  // (not "may not apply more than 3 times" - that sentence is part of Ashby's notice)
  const reached = /(reached|exceeded|hit) (the|your)? ?(maximum|application limit|limit)|you (have|'ve) already applied|you (can|may)not apply (again|to this job)|too many applications/i;
  const bad = msgs.filter(t => /error|invalid|required|missing|spam|failed|unable|could not|try again|not eligible|went wrong/i.test(t) || reached.test(t));
  // Ashby's red box "We couldn't submit your application" + the reason (application limit,
  // cooling time, spam flag, ...): shown only after a failed Submit.
  const cant = text.match(/couldn.t submit your application[\s\S]{0,300}/i);
  if (/flagged as (possible )?spam|could not be submitted|something went wrong|problem verifying this submission/i.test(text) ||
      cant || reached.test(text) || bad.length)
    return {state: 'error', message: ([...new Set(bad)].join(' | ') ||
      (cant ? cant[0].replace(/\s+/g, ' ').trim() : '') ||
      text.match(/[^.\n]*(spam|could not be submitted|something went wrong|already applied|reached|exceeded|too many applications)[^.\n]*/i)?.[0] || '').slice(0, 400)};
  return {state: 'pending'};
}"""

# What the page shows when the outcome is unclear (saved with the job, shown in a banner)
_DIAG_JS = r"""() => {
  const visible = e => e.offsetParent !== null;
  const btn = [...document.querySelectorAll('button')].find(b => /submit/i.test(b.innerText));
  const msgs = [...document.querySelectorAll('[role="alert"], [aria-live], [class*="toast" i], [class*="error" i], [class*="message" i]')]
    .filter(visible).map(e => e.innerText.trim()).filter(t => t && t.length < 300);
  return {
    url: location.href,
    submit: btn ? (btn.innerText.trim() + (btn.disabled ? ' (disabled)' : '') + (btn.getAttribute('aria-busy') === 'true' ? ' (busy)' : '')) : 'no submit button any more',
    messages: [...new Set(msgs)].slice(0, 6),
    frames: [...document.querySelectorAll('iframe')].filter(f => f.offsetWidth > 0).map(f => (f.src || '').split('?')[0].slice(0, 70) + ' ' + f.offsetWidth + 'x' + f.offsetHeight),
    end: document.body.innerText.slice(-400).replace(/\s+/g, ' ')
  };
}"""

def _labels_for(q, value):
    options = json.loads(q["options"] or "[]")
    by_value = {str(o["value"]): o["label"] for o in options}
    values = value if isinstance(value, list) else [value]
    return [by_value.get(str(v), str(v)) for v in values]


_OPTION_JS = """([path, label]) => {
  // radio / checkbox options of a choice question: their ids contain the question's path
  const want = label.trim().toLowerCase();
  for (const input of document.querySelectorAll(`input[id*="${path}-labeled-"]`)) {
    const lab = document.querySelector(`label[for="${CSS.escape(input.id)}"]`);
    if (lab && lab.innerText.trim().toLowerCase() === want) return input.id;
  }
  return null;
}"""


def _click_option(page, q, label):
    """Tick one choice of a ValueSelect / MultiValueSelect. Returns False if not found as radio/checkbox."""
    input_id = page.evaluate(_OPTION_JS, [q["path"], label])
    if not input_id:
        return False
    lab = page.locator(f'label[for="{input_id}"]')
    lab.scroll_into_view_if_needed(timeout=5000)
    if not page.locator(f'[id="{input_id}"]').is_checked():
        lab.click()
    return True


import places  # noqa: E402
from places import _place_parts, place_score  # noqa: E402
from form_rules import YELLOW, banner, is_ai_check, open_question  # noqa: E402,F401


def _settled_options(page, timeout=8.0):
    """The suggestion texts once Ashby's list stops changing (it searches only after typing
    pauses, and an older list can still be on screen for a moment). [] if none come."""
    end, last, same = time.time() + timeout, None, 0
    while time.time() < end:
        page.wait_for_timeout(300)
        try:
            now = [t.strip() for t in page.locator("[role=listbox] [role=option], [role=option]").all_inner_texts()]
        except Exception:
            now = []
        if now and now == last:
            same += 1
            if same >= 2:                # unchanged for ~0.6 s: this list belongs to what we typed
                return now
        else:
            same = 0
        last = now
    return last or []


PLACE_PROFILE = {}      # the active profile (city / county / state / country / ZIP), set per job


def _type_query(page, box, query):
    box.click()
    box.press("Control+a")
    box.press("Backspace")
    page.wait_for_timeout(200)
    for ch in query:
        box.type(ch, delay=0)
        page.wait_for_timeout(90)
    return _settled_options(page)


def fill_location(page, entry, value):
    """Ashby's location box is a search over a place list, not free text: the answer only counts
    when one suggestion is picked. Some forms list cities ("Phoenix, Arizona, United States"),
    others only states or only countries ("United States", "US Virgin Islands", ...). So:
      1. type the city (then more of the address) and take a suggestion for that city in the
         profile's state / country;
      2. no such city: type the state, then the country, then the county, and take the
         suggestion that IS the profile's region (finest first: state before country).
    A place in another state / country is never picked. Raises when nothing matches."""
    wanted = " ".join(str(value or "").split())
    info = places.profile_place(wanted, PLACE_PROFILE)
    if not wanted:
        wanted = ", ".join(places.title(info[k]) for k in ("city", "state", "country") if info[k])
    if not wanted:
        raise RuntimeError("no location to type")
    box = entry.locator("input[role=combobox]").first
    parts = [p.strip() for p in wanted.split(",") if p.strip()]
    full = ", ".join(places.title(p) for p in _place_parts(wanted))
    city_queries = list(dict.fromkeys([parts[0], ", ".join(parts[:2]), wanted,
                                       ", ".join(full.split(", ")[:2]), full])) if info["city"] else []
    region_queries = [places.title(info[k]) for k in ("state", "country", "county") if info[k]]
    if info["state"] and info["country"]:
        region_queries.insert(1, f"{places.title(info['state'])}, {places.title(info['country'])}")
    region_queries = [q for q in dict.fromkeys(region_queries) if q not in city_queries or not info["city"]]

    def best(options, cities_only):
        scored = []
        for n, o in enumerate(options):
            if places.conflict(o, wanted):
                continue
            sc = place_score(o, wanted) if info["city"] else 0.0
            if not cities_only:
                sc = max(sc, places.region_score(o, info))
            elif sc < 1.0:
                sc = 0.0                 # typing the city: only that city counts here
            scored.append((sc, n, o))
        scored.sort(reverse=True)
        return scored[0] if scored and scored[0][0] > 0 else None

    seen = []
    for query, cities_only in [(q, True) for q in city_queries] + [(q, False) for q in region_queries]:
        for _try in range(2):            # the list can change under the click: once more
            options = _type_query(page, box, query)
            seen = options or seen
            pick = best(options, cities_only)
            if not pick:
                break
            _score, n, text = pick
            page.locator("[role=listbox] [role=option], [role=option]").nth(n).click()
            page.wait_for_timeout(500)
            got = box.input_value().strip()
            if got == text and box.get_attribute("aria-expanded") != "true":
                return text
    box.press("Escape")
    raise RuntimeError(f"no suggestion matches {wanted!r}"
                       + (f" (offered: {'; '.join(seen[:4])})" if seen else " (no suggestions)"))


def click_yes_no(page, entry, value):
    """Ashby's Yes / No buttons are toggles: clicking the one already selected UN-selects it
    (aria-pressed goes back to "false"). So click only when it is not selected yet, and check
    that it stays selected. Raises when the answer is not Yes/No or the click does not hold."""
    want = bank_mod.yes_no(value)
    if want is None:
        raise RuntimeError(f"expected Yes/No, got {value!r}")
    word = "yes" if want else "no"
    btn = entry.locator(f'button[data-option="{word}"]').first
    if not btn.count():
        btn = entry.get_by_role("button", name=word.title(), exact=True).first
    for _ in range(3):
        if btn.get_attribute("aria-pressed") == "true":
            return word.title()
        btn.scroll_into_view_if_needed(timeout=3000)
        btn.click()
        page.wait_for_timeout(300)
    if btn.get_attribute("aria-pressed") != "true":
        raise RuntimeError(f"the {word.title()} button does not stay selected")
    return word.title()


def fill_field(page, q, value):
    """Fill one Ashby field. Raises on failure."""
    entry = page.locator(f'[data-field-path="{q["path"]}"]').first
    try:
        # some wrappers are invisible (display: contents), e.g. around radio groups
        entry.scroll_into_view_if_needed(timeout=1500)
    except Exception:
        pass
    ftype = q["type"]

    if ftype == "File":
        path = Path(str(value)).expanduser()
        if not path.is_file():
            raise RuntimeError(f"resume file not found: {path}")
        # NOT the "Autofill from resume" input at the top - it would overwrite answers.
        entry.locator("input[type=file]").set_input_files(str(path))
        wait_upload_done(page, entry, path.name)
    elif ftype == "Boolean":
        click_yes_no(page, entry, value)
    elif ftype == "Location":
        fill_location(page, entry, value)
    elif ftype in ("ValueSelect", "MultiValueSelect"):
        for label in _labels_for(q, value):
            if _click_option(page, q, label):
                continue
            if bank_mod.yes_no(label) is not None and entry.locator("button[data-option]").count():
                click_yes_no(page, entry, label)      # a Yes/No choice drawn as two buttons
                continue
            # long lists are a dropdown (combobox) instead of radios
            box = entry.locator("input[role=combobox], input").first
            box.click()
            box.fill(label)
            page.locator("[role=option]", has_text=label).first.click(timeout=5000)
    else:   # String, Email, Phone, LongText, Number, Date, ...
        box = entry.locator("input:not([type=file]):not([type=checkbox]), textarea").first
        text = str(value)
        kind = box.get_attribute("type") or ""
        if ftype == "Phone" or kind == "tel":
            text = phone_format(text)
        elif kind == "number":
            text = number_text(text)
        box.fill(text)


_UPLOADING = re.compile(r"uploading|updating your application|processing|%", re.I)


def wait_upload_done(page, entry, filename, timeout=60):
    """Submit only after Ashby finished uploading the file: it then shows the file name
    (e.g. "KevinBurgess_DevOps Engineer_Resume.pdf  Replace") and no progress/spinner.
    Clicking Submit earlier gives "We're updating your application (e.g. uploading files),
    please try again when they're finished."""
    stem = Path(filename).stem[:25].lower()
    end = time.time() + timeout
    while time.time() < end:
        try:
            text = entry.inner_text(timeout=2000)
            busy = entry.locator("[aria-busy='true'], [role='progressbar'], [class*='spinner' i], "
                                 "[class*='loading' i], [class*='progress' i]").count()
        except Exception:
            text, busy = "", 1
        if stem in text.lower() and not busy and not _UPLOADING.search(text):
            page.wait_for_timeout(1000)        # let Ashby store the upload id
            return True
        page.wait_for_timeout(500)
    raise RuntimeError(f"the resume upload did not finish within {timeout} s")


def wait_page_idle(page, timeout=60):
    """No upload still running anywhere on the form (before clicking Submit)."""
    end = time.time() + timeout
    while time.time() < end:
        try:
            # spinners count only while they really spin (Ashby keeps a still one on the page)
            busy = page.evaluate("""() => !![...document.querySelectorAll(
                '[aria-busy="true"], [role="progressbar"], [class*="spinner" i]')].find(e =>
                    e.offsetParent && (!/spinner/i.test(e.className) ||
                      (getComputedStyle(e).animationName !== 'none' && !/speed-no/i.test(e.className))))
                || /uploading/i.test(document.body.innerText)""")
        except Exception:
            busy = False
        if not busy:
            return
        page.wait_for_timeout(500)


def number_text(text):
    """What an input[type=number] accepts: the first number in the text
    ("$120k - $150k" -> "120000", "150,000 USD" -> "150000"); "" when there is none."""
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(k\b)?", str(text), re.I)
    if not m:
        return ""
    num = float(m.group(1).replace(",", ""))
    if m.group(2):
        num *= 1000
    return str(int(num)) if num == int(num) else str(num)


def phone_format(raw):
    """US numbers in the full international form (Ashby's example is "1-415-555-1234"):
    "3109813618" / "(310) 981-3618" -> "+1 310-981-3618". Other numbers are left as they are."""
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10 and not raw.strip().startswith("+") or (raw.strip().startswith("+1") and len(digits) == 10):
        return f"+1 {digits[:3]}-{digits[3:6]}-{digits[6:]}"
    return raw


def fill_form(page, items):
    """Fill every answered field. Returns the problems that stop the job (the resume upload).
    Any other field that could not be filled is emptied again, so fill_gaps() asks the AI
    about it right before Submit (with the choices the live form shows)."""
    problems = []
    for item in items:
        q = item["q"]
        if is_ai_check(q["title"]):
            item.update(value=None, missing=True, error=None)
            continue        # "if you're an AI ..." - left for you (see _prepare)
        if bank_mod._is_empty(item["value"]):
            continue        # no answer yet: fill_gaps() asks the AI again right before Submit
        try:
            fill_field(page, q, item["value"])
        except Exception as e:
            why = f"{q['title'][:60]}: {str(e).splitlines()[0][:120]}"
            if q["type"] == "File":
                problems.append(why)
                continue
            print(f"    ! {why} - the AI answers it again before Submit")
            item.update(value=None, missing=True, error=None)
    return problems


# ---------------------------------------------------------------- outcome


def outcome(page):
    try:
        if detect_captcha(page):
            return {"state": "captcha"}
        return page.evaluate(_OUTCOME_JS)
    except Exception:
        return {"state": "pending"}   # page navigating


# Submit still running: the button shows a spinner / is disabled / aria-busy, or says "Submitting"
_BUSY_JS = r"""() => {
  const b = document.querySelector("button[class*='submitButton'], button.ashby-application-form-submit-button");
  if (!b) return false;
  return b.disabled || b.getAttribute('aria-busy') === 'true' || /submitting/i.test(b.innerText) ||
    !!b.querySelector('[class*="spinner" i], [class*="loading" i], [class*="Spinner"], [role="progressbar"]');
}"""

# Questions the form marks as wrong / missing after Submit (red text under the field,
# aria-invalid inputs): their titles, so the AI can answer them and Submit runs again.
_FIELD_ERRORS_JS = r"""() => {
  const visible = e => e && (e.offsetParent !== null);
  const out = [];
  for (const entry of document.querySelectorAll('.ashby-application-form-field-entry, [data-field-path]')) {
    const err = [...entry.querySelectorAll('[class*="error" i], [role="alert"]')]
      .some(e => visible(e) && e.innerText.trim());
    const invalid = entry.querySelector('[aria-invalid="true"]');
    if (!err && !invalid) continue;
    const lab = entry.querySelector('label, [class*="question-title" i], legend');
    const t = (lab ? lab.innerText : '').replace(/\*/g, '').trim();
    if (t) out.push(t.split('\n')[0].slice(0, 200));
  }
  return [...new Set(out)];
}"""


def submit_busy(page):
    try:
        return bool(page.evaluate(_BUSY_JS))
    except Exception:
        return True                      # navigating: still busy


def field_errors(page):
    try:
        return page.evaluate(_FIELD_ERRORS_JS) or []
    except Exception:
        return []


def wait_outcome(page, seconds=60, busy_max=240):
    """After Submit: success, error, or a bot check showed up (Ashby can take a while:
    resume upload + invisible reCAPTCHA scoring). While the Submit button still spins,
    keep waiting (up to `busy_max` s): a slow submit is not a failure."""
    start = time.time()
    end = start + seconds
    while time.time() < end or (time.time() - start < busy_max and submit_busy(page)):
        res = outcome(page)
        if res["state"] == "error" and submit_busy(page) and time.time() - start < busy_max:
            page.wait_for_timeout(700)    # still submitting: an old error on the page is not the answer
            continue
        if res["state"] == "error":
            # give a success message a moment to appear before believing an error
            for _ in range(8):
                page.wait_for_timeout(500)
                again = outcome(page)
                if again["state"] == "success":
                    return again
            return outcome(page) if outcome(page)["state"] != "pending" else res
        if res["state"] != "pending":
            return res
        page.wait_for_timeout(700)
    last = outcome(page)                 # the submit just finished: one last look
    return last if last["state"] in ("success", "captcha") else {"state": "pending"}


_TRY_AGAIN = re.compile(r"updating your application|uploading files|try again when (they('| a)re|it'?s) finished", re.I)


# Errors that say nothing about the job: reCAPTCHA scored the submit as a bot, or Ashby's
# spam filter hit. Waiting a little and submitting again often works ("please submit again").
_TRANSIENT = re.compile(r"problem verifying this submission|verif\w+ .{0,30}captcha|flagged as (possible )?spam|"
                        r"submit your application again", re.I)
# The company limits how often one person may apply: retrying never helps.
_LIMIT = re.compile(r"limited to (\d+) applications? within a rolling (\d+) day|cooling time|"
                    r"already applied to some of our roles|reached (the|your) .{0,30}limit|"
                    r"too many applications|may not apply more than", re.I)


def limit_days(message):
    """How many days the company keeps us out, from its message ('rolling 30 day period',
    '90 days cooling time'); None when the message is not about a limit."""
    if not _LIMIT.search(message or ""):
        return None
    m = (re.search(r"rolling (\d+) day", message, re.I) or re.search(r"(\d+) days? cooling", message, re.I)
         or re.search(r"(\d+) days?", message, re.I))
    return int(m.group(1)) if m else 30


def human_pause(page, seconds):
    """Wait like a person would (a little mouse movement and scrolling): reCAPTCHA Enterprise
    scores the behaviour before Submit, and an instant fill-and-click looks like a script."""
    import random
    end = time.time() + seconds
    while time.time() < end:
        try:
            page.mouse.move(random.randint(200, 900), random.randint(150, 600), steps=random.randint(8, 20))
            if random.random() < 0.4:
                page.mouse.wheel(0, random.choice([-120, 120, 200]))
        except Exception:
            pass
        page.wait_for_timeout(random.randint(500, 1100))


def submit(page, tries=4, transient_tries=2):
    """Click Submit and wait for the result. If Ashby answers "We're updating your application
    (e.g. uploading files), please try again when they're finished", wait and submit again.
    A reCAPTCHA / spam-filter error is retried up to `transient_tries` times."""
    import random
    transient = 0
    for attempt in range(1, tries + transient_tries + 1):
        wait_page_idle(page)
        if attempt == 1:
            human_pause(page, random.uniform(2.5, 5))
        page.locator(SUBMIT_BTN).first.click()
        print(f"    submitted{' (again, try ' + str(attempt) + ')' if attempt > 1 else ''}, "
              f"waiting for the answer (up to 60 s) ...")
        res = wait_outcome(page)
        msg = res.get("message") or ""
        if res["state"] == "error" and _TRY_AGAIN.search(msg):
            print("    Ashby: still uploading - waiting 8 s and submitting again")
            page.wait_for_timeout(8000)
            continue
        if res["state"] == "error" and _TRANSIENT.search(msg) and transient < transient_tries:
            transient += 1
            wait = 12 * transient
            print(f"    Ashby: bot check / spam filter said no ({msg[:70]!r}) - "
                  f"waiting {wait} s, then submitting again ({transient}/{transient_tries})")
            human_pause(page, wait)
            if not page.locator(SUBMIT_BTN).count():
                return res
            continue
        return res
    return res


FAIL_DIR = Path(__file__).resolve().parent / "data" / "failures"


def diagnose(page, job):
    """Unclear outcome: what does the page show? Saves a screenshot. Returns a short reason."""
    try:
        d = page.evaluate(_DIAG_JS)
    except Exception as e:
        return f"page could not be read ({str(e)[:80]})"
    parts = [f"submit button: {d['submit']}"]
    if d["messages"]:
        parts.append("page says: " + " | ".join(d["messages"]))
    if d["frames"]:
        parts.append("frames: " + ", ".join(d["frames"]))
    if not d["messages"]:
        parts.append(f"end of page: {d['end'][-160:]}")
    try:
        FAIL_DIR.mkdir(parents=True, exist_ok=True)
        shot = FAIL_DIR / f"{job['id']}.png"
        page.screenshot(path=str(shot), full_page=True)
        parts.append(f"screenshot: {shot}")
    except Exception:
        pass
    return " ; ".join(parts)


def selected_companies():
    """Companies picked in the app's Jobs tab (data/app_settings.json); [] = all."""
    try:
        path = Path(__file__).resolve().parent / "data" / "app_settings.json"
        return json.loads(path.read_text(encoding="utf-8")).get("companies") or []
    except Exception:
        return []


def pick_jobs(conn, bank, only_jobs=None, companies=None):
    """Jobs whose required questions can all be answered right now.
    only_jobs: list of job ids (the jobs selected in the app) - each skipped one is explained."""
    # not finished yet = ready / needs_you; a job you pick by hand is also tried again after
    # it failed (e.g. a field that could not be filled last time)
    statuses = "'ready','needs_you','failed'" if only_jobs else "'ready','needs_you'"
    sql = f"SELECT * FROM jobs WHERE is_active=1 AND relevant=1 AND status IN ({statuses})"
    params = []
    if only_jobs:
        sql += f" AND id IN ({','.join('?' * len(only_jobs))})"
        params += only_jobs
        found = {r["id"] for r in conn.execute(sql.replace("SELECT *", "SELECT id"), params)}
        for jid in only_jobs:
            if jid not in found:
                row = conn.execute("SELECT title, status, relevant FROM jobs WHERE id=?", (jid,)).fetchone()
                why = "unknown job" if not row else (
                    "not relevant" if not row["relevant"] else f"status is '{row['status']}'")
                print(f"  skip {row['title'] if row else jid}: {why}")
    if companies:
        sql += f" AND company IN ({','.join('?' * len(companies))})"
        params += companies
    rows = conn.execute(sql + " ORDER BY published_at DESC", params).fetchall()

    ready, waiting_ai, blocked = [], 0, 0
    for job in rows:
        why = remote.job_reason(job)
        if why:      # remote jobs only
            if only_jobs:
                print(f"  skip {job['title']}: not remote ({why})")
            continue
        items = bank_mod.resolve_job(conn, job["id"], bank)
        missing = bank_mod.blocking(items)
        if not missing:
            ready.append((job, items))
            continue
        # only questions the AI answers are missing (text, essays, choices) -> answered in
        # prepare() from the tailored resume; still bid. Missing PROFILE fields (name, email) block.
        if all(ai_answerable(i) for i in missing):
            waiting_ai += 1
            ready.append((job, items))
            continue
        blocked += 1
        if only_jobs:
            print(f"  skip {job['title']}: " + "; ".join(
                f"{i['q']['title'][:50]} ({i['error'] or 'no answer'})" for i in missing[:4]
                if not ai_answerable(i)))
    return ready, waiting_ai, blocked


BLOCKS_FILE = Path(__file__).resolve().parent / "data" / "org_blocks.json"


def _profile_email():
    try:
        import autobid_qbank as qbank
        return str(qbank.fetch_profile().get("email") or "").strip().lower()
    except Exception:
        return ""


def _read_blocks():
    """The whole file: {"<org>|<email>": {"org", "email", "until", "why"}}.
    Old entries ({org: {"until", "why"}}) were made with the email in My profile then: they
    get it stamped once."""
    try:
        data = json.loads(BLOCKS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if any("email" not in b for b in data.values()):
        email = _profile_email()
        data = {(f"{b.get('org', k)}|{b.get('email', email)}"): {
                    **b, "org": b.get("org", k), "email": b.get("email", email)}
                for k, b in data.items()}
        _write_blocks(data)
    return data


def _write_blocks(data):
    BLOCKS_FILE.parent.mkdir(parents=True, exist_ok=True)
    BLOCKS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def load_blocks():
    """{org: {"until": ISO date, "why": text}} - companies that told the CURRENT applicant (the
    email in My profile) that the application limit is reached. A company's limit counts per
    applicant: after you change the email in My profile, the old blocks no longer apply."""
    email = _profile_email()
    now = datetime.now().isoformat()
    return {b["org"]: b for b in _read_blocks().values()
            if b.get("until", "") > now and b.get("email", "") == email}


def block_org(org, days, why):
    data = {k: b for k, b in _read_blocks().items() if b.get("until", "") > datetime.now().isoformat()}
    email = _profile_email()
    data[f"{org}|{email}"] = {"org": org, "email": email,
                              "until": (datetime.now() + timedelta(days=days)).isoformat(timespec="minutes"),
                              "why": " ".join(why.split())[:200]}
    _write_blocks(data)


def within_limit(conn, org, planned):
    if org in load_blocks():
        return False
    limit = APPLY_LIMITS.get(org)
    if not limit:
        return True
    max_n, days = limit
    return db.applied_recently(conn, org, days) + planned.get(org, 0) < max_n


# ---------------------------------------------------------------- main loop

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
    """Render the resume JSON the AI wrote as PDF + Word and save it (local DB + Supabase)."""
    started = time.time()
    pdf = render_resume(ai, db.job_for_ai(job), written, source="ashby")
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


def _qv(q, key, default=None):
    """q[key] for a sqlite3.Row or a dict (None when the column is missing)."""
    try:
        v = q[key]
    except (KeyError, IndexError):
        return default
    return default if v is None else v


def ai_field(q, required=True):
    """An Ashby question -> the field shape common/ai_answers.py asks the AI about."""
    qtype = _qv(q, "type", "String")
    options = [str(o.get("label") or o.get("value") or "") for o in json.loads(_qv(q, "options") or "[]")]
    kind = {"Boolean": "radio", "ValueSelect": "select", "MultiValueSelect": "checkbox",
            "LongText": "textarea", "Location": "combobox"}.get(qtype, "text")
    hint = (_qv(q, "description", "") or "").strip()
    if qtype == "Boolean":
        options = ["Yes", "No"]
    elif qtype == "Number":
        hint = (hint + " | " if hint else "") + "a plain number only, e.g. 150000"
    elif qtype == "Date":
        hint = (hint + " | " if hint else "") + "a date as YYYY-MM-DD"
    elif qtype == "Location":
        hint = (hint + " | " if hint else "") + "City, State, Country"
    elif qtype == "String":
        hint = (hint + " | " if hint else "") + "1-2 short sentences or a phrase"
    elif qtype == "LongText":
        hint = (hint + " | " if hint else "") + "a short answer, about 80-180 words, first person"
    return {"label": _qv(q, "title", "") or _qv(q, "path", ""), "kind": kind, "options": options,
            "required": bool(required), "single": qtype == "MultiValueSelect" and len(options) == 1,
            "hint": hint}


def ai_value(q, val):
    """A checked AI answer -> (Ashby form value, error)."""
    qtype = _qv(q, "type", "String")
    if qtype == "MultiValueSelect" and not isinstance(val, list):
        options = [o.get("label") for o in json.loads(_qv(q, "options") or "[]")]
        val = options[:1] if len(options) == 1 and str(val).lower() == "yes" else [val]
    if qtype == "Number":
        num = number_text(val)
        return (num, None) if num else (None, f"{val!r} is not a number")
    if qtype in ("Boolean", "ValueSelect", "MultiValueSelect"):
        return bank_mod.to_form_value(q, val)
    return str(val), None


def _resume_pdf(job, items):
    for i in items:
        v = i.get("value")
        if isinstance(v, str) and v.lower().endswith(".pdf"):
            return v
    return _qv(job, "resume_path")


def ask_ai(ai, job, pairs, items, bank, pdf, thread=False, resume_data=None):
    """Ask the AI about [(q, required)] in one call. Returns ({index: form value}, [problem]).
    thread / resume_data: see ai_answers.ask (same chat thread as the resume)."""
    fields = [ai_field(q, req) for q, req in pairs]
    answers, missing = ai_answers.ask(
        ai, fields, db.job_for_ai(job), bank=bank, pdf=pdf, site="Ashby",
        known=ai_answers.known_answers(items, lambda it: _qv(it["q"], "title")),
        thread=thread, resume_data=resume_data)
    out, problems = {}, list(missing)
    for n, val in answers.items():
        q = pairs[n][0]
        v, err = ai_value(q, val)
        if err:
            if pairs[n][1]:
                problems.append(f"{fields[n]['label'][:50]} ({err})")
        else:
            out[n] = v
    return out, problems


def ai_answerable(item):
    """A required question the AI answers for this job (every question that is not a
    My profile field; see answers.ai_writable). Never an "if you're an AI / LLM" question."""
    if is_ai_check(_qv(item["q"], "title", "")):
        return False
    return bank_mod.ai_writable(item)


def write_answers(ai, job, items, bank=None, pdf=None, thread=False, resume_data=None):
    """Step 2 of a bid, right after the tailored resume: ONE AI call answers every question
    that is not a My profile field, from the Question prompt (Resume tab), My profile, the
    tailored resume.json written for this job, the job description and the questions with
    their options. Mutates items. No answer bank: the answers are written for this job.
    A question the AI cannot answer stays empty: the check before Submit asks again.
    Raises when the AI call itself fails."""
    todo = [i for i in items if ai_answerable(i)]
    if not todo:
        if thread and ai is not None:
            ai.finish_web_chat()     # nothing to ask: close the resume's chat thread
        return
    if ai is None:
        raise RuntimeError("AI is not set up, but this job has questions the AI must answer")
    got, problems = ask_ai(ai, job, [(i["q"], True) for i in todo], items, bank, pdf,
                           thread=thread, resume_data=resume_data)
    for n, item in enumerate(todo):
        if n in got:
            item.update(value=got[n], missing=False, error=None, source=f"AI ({ai.provider})")
        else:
            item.update(value=None, missing=True, error=None)
    for p in problems:
        print(f"    ! AI: {p} - asked again before Submit")


# required fields on the live form that are still empty (Ashby wraps each in [data-field-path])
_GAPS_JS = r"""(filled) => {
  const skip = new Set(filled);
  const out = [];
  for (const el of document.querySelectorAll('[data-field-path]')) {
    const path = el.getAttribute('data-field-path');
    if (!path || skip.has(path) || path.startsWith('_systemfield_resume')) continue;
    const labelEl = el.querySelector('label, [class*="question-title" i]');
    let label = (labelEl ? labelEl.innerText : (el.innerText || '').split('\n')[0]) || '';
    const required = /required/i.test(labelEl ? String(labelEl.className) : '') || /\*\s*$/.test(label)
      || !!el.querySelector('[required], [aria-required="true"]');
    label = label.replace(/\s*\*\s*$/, '').trim();
    const ticks = [...el.querySelectorAll('input[type=radio], input[type=checkbox]')];
    const optionOf = i => ((document.querySelector(`label[for="${CSS.escape(i.id)}"]`) || {}).innerText || '').trim();
    const yesNo = [...el.querySelectorAll('button')].filter(b => /^(yes|no)$/i.test(b.innerText.trim()));
    const combo = el.querySelector('input[role=combobox]');
    const area = el.querySelector('textarea');
    const box = el.querySelector('input:not([type=file]):not([type=radio]):not([type=checkbox]):not([type=hidden])');
    let kind, empty;
    if (el.querySelector('input[type=file]')) continue;
    if (yesNo.length >= 2) {
      kind = 'yesno';
      empty = !yesNo.some(b => b.getAttribute('aria-pressed') === 'true' || /active|selected|checked/i.test(String(b.className)));
    } else if (ticks.length) {
      kind = ticks[0].type === 'radio' ? 'choice' : 'multi';
      empty = !ticks.some(i => i.checked);
    } else if (combo) { kind = 'combo'; empty = !combo.value.trim(); }
    else if (area) { kind = 'long'; empty = !area.value.trim(); }
    else if (box) { kind = box.type === 'number' ? 'number' : box.type === 'date' ? 'date' : 'text'; empty = !box.value.trim(); }
    else continue;
    out.push({path, label, required, kind, empty, options: ticks.map(optionOf).filter(Boolean)});
  }
  return out;
}"""

_LIVE_TYPE = {"yesno": "Boolean", "choice": "ValueSelect", "multi": "MultiValueSelect",
              "combo": "Location", "long": "LongText", "number": "Number", "date": "Date"}


def _norm_title(t):
    return re.sub(r"[^a-z0-9]+", " ", str(t or "").lower()).strip()


def fill_gaps(page, conn, ai, job, items, bank, pdf, titles=None):
    """Right before Submit: every required question still unanswered (or the ones the site
    named in "Missing entry for required field: X") goes to the AI again, with the tailored
    resume.json, and is filled. Returns the problems left (empty list = ready to submit)."""
    filled = [_qv(i["q"], "path") for i in items if not bank_mod._is_empty(i.get("value"))]
    try:
        live = page.evaluate(_GAPS_JS, [] if titles else filled)
    except Exception as e:
        live = []
        print(f"    ! could not scan the form for empty fields: {str(e).splitlines()[0][:120]}")
    rows = {r["path"]: r for r in conn.execute("SELECT * FROM questions WHERE job_id=?", (job["id"],))}
    by_title = {_norm_title(r["title"]): r for r in rows.values()}
    want = [_norm_title(t) for t in titles or []]

    def named(label):
        n = _norm_title(label)
        return any(n and (n == w or n.startswith(w[:40]) or w.startswith(n[:40])) for w in want)

    pairs, seen = [], set()
    for it in items:            # questions we know of that are still unanswered
        q = it["q"]
        if bank_mod._is_empty(it.get("value")) and (not titles or named(q["title"])):
            pairs.append((q, True))
            seen.add(q["path"])
    for f in live:              # what the page itself shows as empty / names as missing
        if f["path"] in seen or (titles and not named(f["label"])) or \
                (not titles and not (f["required"] and f["empty"])):
            continue
        q = rows.get(f["path"])
        if q is None:
            q = {"id": None, "path": f["path"], "title": f["label"], "type": _LIVE_TYPE.get(f["kind"], "String"),
                 "description": "", "options": json.dumps([{"label": o, "value": o} for o in f["options"]])}
        pairs.append((q, True))
        seen.add(f["path"])
    for t in titles or []:      # named by the error but not found on the page
        r = by_title.get(_norm_title(t))
        if r is not None and r["path"] not in seen:
            pairs.append((r, True))
            seen.add(r["path"])
    if not pairs:
        return [f"{t[:50]} (not found on the form)" for t in titles or []]
    print(f"    {len(pairs)} required question(s) still unanswered before Submit: "
          + "; ".join(_qv(q, "title", "")[:40] for q, _ in pairs[:5]))
    if ai is None:
        return [f"{_qv(q, 'title', '')[:50]} (no answer, no AI set up)" for q, _ in pairs]
    try:
        got, problems = ask_ai(ai, job, pairs, items, bank, pdf, thread=True)
    except Exception as e:
        return [f"AI did not answer: {str(e).splitlines()[0][:200]}"]
    for n, (q, _) in enumerate(pairs):
        if n not in got:
            continue
        try:
            fill_field(page, q, got[n])
        except Exception as e:
            problems.append(f"{_qv(q, 'title', '')[:50]}: {str(e).splitlines()[0][:120]}")
            continue
        if _qv(q, "id"):
            db.save_answer(conn, q["id"], got[n])
        for it in items:
            if it["q"] is q:
                it.update(value=got[n], missing=False, error=None, source=f"AI ({ai.provider})")
    conn.commit()
    return problems


def fill_open_questions(page, conn, ai, job, items, bank, pdf):
    """Before Submit: optional open questions still empty (why this company, your most
    impactful work, how you measured success, ...) are answered by the AI from the tailored
    resume, in the same chat. They help the company decide. A failure here never blocks the
    submit: the question just stays empty. Returns how many were filled."""
    if ai is None:
        return 0
    filled = [_qv(i["q"], "path") for i in items if not bank_mod._is_empty(i.get("value"))]
    try:
        live = page.evaluate(_GAPS_JS, filled)
    except Exception:
        return 0
    rows = {r["path"]: r for r in conn.execute("SELECT * FROM questions WHERE job_id=?", (job["id"],))}
    pairs = []
    for f in live:
        if f["required"] or not f["empty"] or not open_question(f["label"], f["kind"]) or is_ai_check(f["label"]):
            continue
        q = rows.get(f["path"]) or {"id": None, "path": f["path"], "title": f["label"],
                                    "type": _LIVE_TYPE.get(f["kind"], "String"), "description": "", "options": "[]"}
        pairs.append((q, True))
    if not pairs:
        return 0
    print(f"    {len(pairs)} optional open question(s) - answering them too: "
          + "; ".join(_qv(q, "title", "")[:40] for q, _ in pairs[:5]))
    try:
        got, problems = ask_ai(ai, job, pairs, items, bank, pdf, thread=True)
    except Exception as e:
        print(f"    ! optional questions left empty - AI did not answer: {str(e).splitlines()[0][:150]}")
        return 0
    n_ok = 0
    for n, (q, _) in enumerate(pairs):
        if n not in got or bank_mod._is_empty(got[n]):
            continue
        try:
            fill_field(page, q, got[n])
            n_ok += 1
        except Exception as e:
            print(f"    ! optional '{_qv(q, 'title', '')[:40]}' left empty: {str(e).splitlines()[0][:100]}")
    for p in problems:
        print(f"    ! optional: {p}")
    return n_ok


def handle_error(conn, job, page, msg):
    """The page shows an error after Submit. Returns (page or None, state):
      company limit  -> job back to 'ready', company blocked for its period, tab closed (nothing to do)
      bot check/spam -> 'needs_you' (retried next run), tab kept: press Submit yourself
      other          -> 'failed', tab kept with the reason"""
    days = limit_days(msg)
    if days:
        block_org(job["org"], days, msg)
        until = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")
        db.set_status(conn, job["id"], "ready", f"company limit - not before {until}: {' '.join(msg.split())[:200]}")
        print(f"    COMPANY LIMIT - {job['org']} takes no more applications until {until}. "
              f"Its other jobs are skipped.  ({' '.join(msg.split())[:120]})")
        try:
            page.close()
        except Exception:
            pass
        return None, "limit"
    if _TRANSIENT.search(msg):
        db.set_status(conn, job["id"], "needs_you", f"bot check / spam filter: {msg}"[:500])
        print(f"    NOT SUBMITTED - the site refused it twice ({msg[:100]!r}). Tab kept: press Submit yourself.")
        banner(page, "the site's bot check refused the submit - press Submit yourself",
               msg + "\nIf it goes through, the bot marks it applied and closes the tab.", "#b35900")
        return page, "retry"
    db.set_status(conn, job["id"], "needs_you", msg)
    print(f"    FAILED - the page says: {msg}")
    banner(page, "NOT applied - the page shows an error", msg)
    return page, "failed"


def prepare(ctx, conn, ai, job, items, dry_run, bank=None):
    """One bid in ONE AI chat: resume -> answers -> bid (questions still empty before Submit
    go on in that chat); then the chat history is deleted, so the next job starts clean."""
    with one_chat(ai):
        return _prepare(ctx, conn, ai, job, items, dry_run, bank)


def _prepare(ctx, conn, ai, job, items, dry_run, bank=None):
    """One bid. Returns (page, state).
      1. AI chat: the tailored resume JSON
      2. AI, SAME chat thread: the answers to every non-profile question, from that resume
         (+ Question prompt, My profile, the questions)
      3. bot: the resume JSON -> PDF + Word, saved to the DB
      4. open the job page, upload the resume, fill the answers
      5. a required field still empty -> the AI again (resume JSON + those questions), then Submit
    An answer failure still leaves the resume PDF on the job.
    """
    print(f"\n- {job['title']}  ({job['id']})")

    def not_now(msg):
        # an AI problem is not the job's fault: it stays 'ready' and is tried again
        print(f"    ! {msg} (job stays ready)")
        conn.execute("UPDATE jobs SET note=? WHERE id=?", (msg, job["id"]))
        conn.commit()
        return None, "skipped"

    if bank is None:
        bank = bank_mod.load_bank()
    global PLACE_PROFILE
    PLACE_PROFILE = dict(bank.get("profile") or {})
    needs_resume = any(i["value"] == bank_mod.TAILORED_PLACEHOLDER for i in items)
    pdf = reusable_resume(job) if needs_resume else _resume_pdf(job, items)
    written = None
    if needs_resume and not pdf:
        print(f"    writing tailored resume JSON with {ai.provider} ...")
        started = time.time()
        try:
            written = write_resume_json(ai, db.job_for_ai(job), keep_chat=True)
        except Exception as e:
            return not_now(f"resume not written: {str(e).splitlines()[0][:200]}")
        print(f"    resume JSON written in {time.time() - started:.0f}s")
    answer_error = None
    try:
        write_answers(ai, job, items, bank, pdf, thread=written is not None,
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
        if item["value"] == bank_mod.TAILORED_PLACEHOLDER:
            item["value"] = pdf
    if answer_error is not None:
        return not_now(f"answers not written: {str(answer_error).splitlines()[0][:200]}")
    page = ctx.new_page()
    page.goto(job["apply_url"], wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(600)
    # Ashby shows a red Error box and no form when the company paused / closed applications
    unavailable = page_says_submission_unavailable(page)
    if unavailable:
        note = "Ashby: application submission unavailable (job closed applications or temporarily disabled)"
        print(f"    SKIPPED — {note}")
        db.set_status(conn, job["id"], "skipped", note)
        try:
            page.close()
        except Exception:
            pass
        return None, "skipped"
    try:
        page.wait_for_selector(FORM_READY, timeout=45000)
    except PWTimeout:
        # Form never appeared — often the same “unavailable” banner (slow SPA) or a dead posting
        unavailable = page_says_submission_unavailable(page)
        if unavailable:
            note = "Ashby: application submission unavailable (closed / paused — not a bot bug)"
            print(f"    SKIPPED — {note}")
            db.set_status(conn, job["id"], "skipped", note)
            try:
                page.close()
            except Exception:
                pass
            return None, "skipped"
        note = "form did not load (no application fields)"
        print(f"    failed: {note}")
        db.set_status(conn, job["id"], "needs_you", note)
        banner(page, "NOT applied - form did not load", note)
        return page, "failed"
    page.wait_for_timeout(800)

    problems = fill_form(page, items)
    if problems:
        for p in problems:
            print(f"    ! {p}")
        banner(page, "some fields could not be filled - NOT submitted", "\n".join(problems)[:600])
        if dry_run:   # a test run never changes the job's status
            print("    dry run: some fields could not be filled (tab left open)")
            return page, "dry"
        # not finished, not the job's fault: kept open for you, tried again next run
        db.set_status(conn, job["id"], "needs_you", "fill: " + " | ".join(problems)[:500])
        return page, "incomplete"
    # "If you're an LLM / AI / bot ..." on the form: never answered by the bot - it is yours
    try:
        live_labels = [f["label"] for f in page.evaluate(_GAPS_JS, [])]
    except Exception:
        live_labels = []
    checks = list(dict.fromkeys([t for t in live_labels if is_ai_check(t)]
                                + [i["q"]["title"] for i in items if is_ai_check(i["q"]["title"])]))
    if checks:
        why = "the form asks whether an AI fills it: " + " | ".join(c[:80] for c in checks)
        print(f"    ! {why} - left for you, NOT submitted (tab kept open)")
        banner(page, "this form asks whether an AI / bot is filling it - answer that yourself, NOT submitted",
               "\n".join(checks)[:600] + "\nThe other answers are filled in. Check them, answer this "
               "question yourself and press Submit.", YELLOW)
        if dry_run:
            return page, "dry"
        db.set_status(conn, job["id"], "needs_you", why[:500])
        return page, "incomplete"
    # before Submit: every required question still unanswered goes to the AI again
    gaps = fill_gaps(page, conn, ai, job, items, bank, pdf)
    if gaps:
        for p in gaps:
            print(f"    ! {p}")
        banner(page, "questions without an answer - NOT submitted",
               "\n".join(gaps)[:600] + "\nAnswer them and press Submit yourself.",
               "#b35900")
        if dry_run:
            print("    dry run: some questions have no answer (tab left open)")
            return page, "dry"
        db.set_status(conn, job["id"], "needs_you", "no answer: " + " | ".join(gaps)[:500])
        return page, "incomplete"
    for i in items:
        if not bank_mod._is_empty(i["value"]):
            db.save_answer(conn, i["q"]["id"], i["value"])
    conn.commit()
    print(f"    filled {len(items)} required fields")
    extra = fill_open_questions(page, conn, ai, job, items, bank, pdf)
    if extra:
        print(f"    answered {extra} optional open question(s)")

    if dry_run:
        print("    dry run: not submitted (tab left open)")
        banner(page, "dry run - filled, NOT submitted", "Check the answers. Close this tab when done.", "#1f4fbf")
        return page, "dry"

    res = submit(page)
    missing = ai_answers.missing_entries(res.get("message")) if res["state"] == "error" else []
    if missing:
        # "Your form needs corrections - Missing entry for required field: X": ask the AI, submit again
        print(f"    Ashby says these are missing: {'; '.join(m[:50] for m in missing[:5])}")
        gaps = fill_gaps(page, conn, ai, job, items, bank, pdf, titles=missing)
        if gaps:
            for p in gaps:
                print(f"    ! {p}")
            banner(page, "questions without an answer - NOT submitted",
                   "\n".join(gaps)[:600] + "\nAnswer them and press Submit yourself.",
                   "#b35900")
            db.set_status(conn, job["id"], "needs_you", "no answer: " + " | ".join(gaps)[:500])
            return page, "incomplete"
        res = submit(page)
    # red errors under single questions (no "Missing entry" summary): answer them, Submit again
    for _round in range(2):
        if res["state"] in ("success", "captcha"):
            break
        bad = field_errors(page)
        if not bad:
            break
        print(f"    the form marks these questions as wrong / missing: {'; '.join(b[:50] for b in bad[:5])}")
        gaps = fill_gaps(page, conn, ai, job, items, bank, pdf, titles=bad)
        if gaps:
            for p in gaps:
                print(f"    ! {p}")
            banner(page, "questions without an answer - NOT submitted",
                   "\n".join(gaps)[:600] + "\nAnswer them and press Submit yourself.",
                   "#b35900")
            db.set_status(conn, job["id"], "needs_you", "no answer: " + " | ".join(gaps)[:500])
            return page, "incomplete"
        res = submit(page)
    if res["state"] == "success":
        # check once more a moment later: only a confirmation that stays counts
        page.wait_for_timeout(2000)
        if outcome(page)["state"] == "success":
            db.set_status(conn, job["id"], "applied", "Ashby confirmed: application submitted")
            print("    APPLIED: success - Ashby confirmed the application")
            page.close()
            return None, "applied"
        res = {"state": "pending"}
    if res["state"] == "captcha":
        db.set_status(conn, job["id"], "needs_you", "bot check after submit")
        print("    bot check -> waiting for you (tab kept open)")
        return page, "needs_you"
    if res["state"] == "error":
        return handle_error(conn, job, page, res.get("message") or "error after submit")
    # no success, no error, no bot check: say what the page shows, keep the tab for you
    why = diagnose(page, job)
    db.set_status(conn, job["id"], "needs_you", f"no confirmation after submit: {why}"[:900])
    print(f"    UNCLEAR - no confirmation within 60 s. {why}")
    banner(page, "no confirmation after Submit - please check this tab",
           f"{why[:500]}\nIf it was submitted, close the tab. If not, fix it and press Submit yourself.",
           "#b35900")
    return page, "unclear"


def back_to_ai(ai):
    """After a job: show the AI chat tab again (web AI), so the next bid goes on there while
    the tabs left for you stay open behind it."""
    page = getattr(ai, "page", None)
    try:
        if page is not None and not page.is_closed():
            page.bring_to_front()
    except Exception:
        pass


def check_watch(conn, watch):
    """Tabs you were asked to finish yourself (press Submit): when one goes through,
    mark it applied and close it."""
    for job_id, (job, page) in list(watch.items()):
        if page.is_closed():
            del watch[job_id]
            continue
        if outcome(page)["state"] == "success":
            db.set_status(conn, job_id, "applied")
            print(f"  APPLIED (by you): {job['title']}")
            page.close()
            del watch[job_id]


def wait_for_you(conn, pending, watch=None):
    """pending: {job_id: (job, page)}. Finishes each tab as you solve its bot check."""
    if watch:
        check_watch(conn, watch)
    if not pending:
        return
    notify("AutoBid: bot checks waiting",
           f"{len(pending)} application(s) are filled and waiting for you. "
           f"Solve the bot check in each tab - they submit by themselves.")
    first = next(iter(pending.values()))[1]
    try:
        first.bring_to_front()
    except Exception:
        pass

    deadline = time.time() + BATCH_WAIT_MIN * 60
    resubmitted = set()
    while pending and time.time() < deadline:
        time.sleep(1.5)
        if wait_while_paused() or stop_requested():
            print("  stop requested - not waiting for the bot checks any longer")
            break
        if watch:
            check_watch(conn, watch)
        for job_id, (job, page) in list(pending.items()):
            if page.is_closed():            # you closed it yourself
                print(f"  closed by you: {job['title']} (stays 'needs_you')")
                del pending[job_id]
                continue
            res = outcome(page)
            if res["state"] == "success":
                db.set_status(conn, job_id, "applied")
                print(f"  APPLIED: {job['title']}")
                page.close()
                del pending[job_id]
                if pending:   # show the next one
                    next(iter(pending.values()))[1].bring_to_front()
            elif res["state"] == "error":
                print(f"  {job['title']}:")
                kept, state = handle_error(conn, job, page, res.get("message") or "error after submit")
                if state == "retry" and watch is not None:
                    watch[job_id] = (job, page)
                del pending[job_id]          # the tab stays open (kept by main)
            elif res["state"] == "pending" and captcha_solved(page) and job_id not in resubmitted:
                # solved, but the form did not go through by itself -> submit again once
                resubmitted.add(job_id)
                try:
                    page.locator(SUBMIT_BTN).first.click(timeout=3000)
                except Exception:
                    pass
    if pending:
        notify("AutoBid: moving on",
               f"{len(pending)} bot check(s) not solved in {BATCH_WAIT_MIN} min. "
               f"They stay 'needs_you' and are retried next run.")


def _has_banner(page):
    try:
        return not page.is_closed() and page.evaluate("() => !!document.getElementById('autobid-banner')")
    except Exception:
        return False


def wait_until_closed(ctx, pages, dry_run, conn=None, watch=None):
    """Never close the browser while a tab needs you: wait until you closed those tabs
    (or the whole browser window). The app's Stop button ends it at any time."""
    pages = [p for p in dict.fromkeys(pages) if p and not p.is_closed()]
    if not pages:
        return
    what = "Dry run done: forms are filled, nothing was submitted." if dry_run else \
        f"{len(pages)} tab(s) need you - each has a coloured bar with the reason."
    notify("AutoBid: check the browser", what + " The browser stays open until you close them.")
    print(f"\n{what}\nThe browser stays open until you close these tabs (or the browser window):")
    for p in pages:
        try:
            print(f"   - {p.title()[:70]}  {p.url}")
        except Exception:
            pass
    pages[0].bring_to_front()
    while True:
        try:
            if all(p.is_closed() for p in pages) or not ctx.pages:
                break
            if wait_while_paused() or stop_requested():
                print("Stop requested - closing the browser.")
                break
            ctx.pages[0].wait_for_timeout(1000)   # keeps the browser responsive
            if watch:                             # you pressed Submit yourself and it went through
                check_watch(conn, watch)
        except Exception:                         # browser window closed
            break
    print("All tabs closed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="fill forms, do not submit")
    parser.add_argument("--job", action="append", help="only this job id (repeatable)")
    parser.add_argument("--jobs-file", help="JSON file with a list of job ids (the app's selection)")
    parser.add_argument("--batch", type=int, default=BATCH_SIZE)
    parser.add_argument("--ai", help="AI platform for the tailored resume (default: AI tab settings)")
    parser.add_argument("--model", help="AI model (default: AI tab settings)")
    parser.add_argument("--selected-companies", action="store_true",
                        help="only the companies selected in the app's Jobs tab")
    args = parser.parse_args()

    conn = db.connect()
    bank = bank_mod.load_bank()     # only My profile is used: the AI answers the questions

    companies = selected_companies() if args.selected_companies else None
    if companies:
        print(f"Only {len(companies)} selected companies: {', '.join(companies[:8])}"
              + (" ..." if len(companies) > 8 else ""))
    only_jobs = list(args.job or [])
    if args.jobs_file:
        only_jobs += json.loads(Path(args.jobs_file).read_text(encoding="utf-8"))
    if only_jobs:
        print(f"{len(only_jobs)} selected job(s)")
    ready, waiting_ai, blocked = pick_jobs(conn, bank, only_jobs or None, companies)
    print(f"{len(ready)} jobs ready ({waiting_ai} with questions the AI answers) | "
          f"{blocked} blocked by an empty My profile field (name, email, phone, resume)")

    # One application per company: skip companies already applied to, and queue only the
    # first (newest) job of each company in this run. Dry runs may still try several.
    done_orgs = set() if args.dry_run else db.applied_orgs(conn)
    planned, queue = {}, []
    same_company = 0
    for job, items in ready:
        org = job["org"]
        if not args.dry_run and (org in done_orgs or planned.get(org)):
            same_company += 1
            why = "already applied at this company" if org in done_orgs else \
                  "another job at this company is already queued in this run"
            print(f"  skip {job['title']} ({job['company'] or org}): {why}")
            continue
        if args.dry_run or within_limit(conn, org, planned):
            planned[org] = planned.get(org, 0) + 1
            queue.append((job, items))
    if same_company:
        print(f"{same_company} skipped: one application per company")
    if len(queue) + same_company < len(ready):
        print(f"{len(ready) - len(queue) - same_company} skipped because of company application "
              f"limits {APPLY_LIMITS}")
    if not queue:
        return

    # AI is needed for the tailored resumes and the answers
    need_ai = TAILORED_RESUME or waiting_ai > 0
    provider = args.ai or ai_settings.get("resume")[0]
    # setup check BEFORE touching any job: a missing AI tool must not fail jobs
    if need_ai and provider in ai_settings.CLI_PROVIDERS:
        from web_ai import CLI, find_cli
        if not find_cli(CLI[provider][0]):
            print(f"\nSTOPPED: resumes and answers are set to be written by '{provider}', but its program "
                  f"'{CLI[provider][0]}' is not installed on this PC.\n"
                  f"Choose another platform in the app's AI tab (Claude Code works here). "
                  f"No job was touched.")
            notify("AutoBid: not started", f"'{provider}' is not installed - change it in the AI tab.")
            return
    problem = ai_settings.api_key_problem(provider) if need_ai else None
    if problem:
        print(f"\nSTOPPED: resumes and answers are set to be written by '{provider}', but {problem}.\n"
              f"No job was touched.")
        notify("AutoBid: not started", f"{provider}: {problem}")
        return

    tried = set()          # jobs this run worked on
    with sync_playwright() as pw:
        ctx = open_browser(pw)
        ai = ai_settings.make_ai("resume", ctx, args.ai, args.model) if need_ai else None
        if ai:
            print(f"Resumes and answers are written by {ai.label}")
        keep_open = []      # tabs you should look at: errors, unclear, dry runs, unsolved bot checks
        watch = {}          # tabs you finish by hand: when one goes through it is marked applied
        try:
            try:
                for start in range(0, len(queue), args.batch):
                    if wait_while_paused() or stop_requested():
                        break
                    batch = queue[start:start + args.batch]
                    print(f"\n=== Batch {start // args.batch + 1}: {len(batch)} jobs ===")
                    pending = {}
                    for job, items in batch:
                        if wait_while_paused() or stop_requested():
                            print("\n⏸ Stopped after the current job, as you asked. "
                                  "Jobs not started yet stay 'ready'.")
                            break
                        if not args.dry_run and job["org"] in load_blocks():
                            print(f"\n- {job['title']}: skipped, {job['org']} reached its application limit")
                            continue
                        page, state = None, None
                        tabs_before = list(ctx.pages)
                        tried.add(job["id"])
                        try:
                            page, state = prepare(ctx, conn, ai, job, items, args.dry_run, bank)
                        except Exception as e:
                            # whatever went wrong with this job, never close the browser
                            # over it: the tab stays open for you
                            if not ctx.pages:
                                raise            # the browser window was closed by hand
                            # Prefer “skipped” when Ashby itself disabled the form
                            new_pages = [p for p in ctx.pages if p not in tabs_before]
                            unavailable = any(page_says_submission_unavailable(p) for p in new_pages)
                            if unavailable:
                                msg = ("Ashby: application submission unavailable "
                                       "(closed / paused — not a bot bug)")
                                db.set_status(conn, job["id"], "skipped", msg)
                                print(f"    SKIPPED — {msg}")
                                for p in new_pages:
                                    try:
                                        p.close()
                                    except Exception:
                                        pass
                                continue
                            msg = ("form did not load" if isinstance(e, PWTimeout)
                                   else f"bot error: {str(e).splitlines()[0][:200]}")
                            db.set_status(conn, job["id"], "needs_you", msg)
                            print(f"    failed: {msg}")
                            if not isinstance(e, PWTimeout):
                                traceback.print_exc()
                            for p in new_pages:
                                banner(p, "NOT applied - the bot hit an error", msg)
                                keep_open.append(p)
                                if not args.dry_run:
                                    watch[job["id"]] = (job, p)
                            continue
                        if state == "needs_you":          # a bot check: solved at the batch end
                            pending[job["id"]] = (job, page)
                        elif page is not None and state in ("failed", "unclear", "dry", "retry", "incomplete"):
                            # not finished: the tab stays open as it is, the run goes on
                            keep_open.append(page)
                            if state != "dry":
                                watch[job["id"]] = (job, page)   # you press Submit -> marked applied
                            if state == "incomplete":
                                print("    tab kept open for you - going on with the next job")
                        back_to_ai(ai)
                    wait_for_you(conn, pending, watch)
                    keep_open += [p for _, p in pending.values()]
                    keep_open += [p for p in ctx.pages if p not in keep_open and _has_banner(p)]
            except Exception as e:
                print(f"\n! The run ended early: {e}")
                traceback.print_exc()
            keep_open += [p for p in ctx.pages if p not in keep_open and _has_banner(p)]
            wait_until_closed(ctx, keep_open, args.dry_run, conn, watch)
        finally:
            try:
                ctx.close()
            except Exception:
                pass

    row = conn.execute("SELECT SUM(status='applied') a, SUM(status='needs_you') n, "
                       "SUM(status='failed') f FROM jobs").fetchone()
    print(f"\nTotal: {row['a'] or 0} applied | {row['n'] or 0} waiting for bot check | "
          f"{row['f'] or 0} failed")


if __name__ == "__main__":
    import activity   # the dashboard shows it as running
    with activity.running("bid"):
        main()
