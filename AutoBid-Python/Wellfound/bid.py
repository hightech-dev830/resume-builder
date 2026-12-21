"""Apply to Wellfound jobs: fill the autoOpenApplication form, submit, wait for email verify.

    python bid.py --dry-run --jobs-file ids.json
    python bid.py --jobs-file ids.json

Flow (from your screenshots):
  1. Open job apply URL (?autoOpenApplication=true)
  2. Fill Picture-5 fields from Answers / My profile
  3. Click Submit application
  4. If email verification appears (Picture 6), pause for you to enter the 6-digit code
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

import answers as bank_mod
import remote
import db
import wellfound_browser as wf
from config import (BATCH_SIZE, BATCH_WAIT_MIN, STOP_FLAG, VERIFY_FLAG,
                    stop_requested, wait_while_paused)
from notify import notify

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def load_jobs(conn, ids):
    if not ids:
        return []
    ph = ",".join("?" * len(ids))
    return conn.execute(
        f"SELECT * FROM jobs WHERE id IN ({ph}) AND is_active=1 ORDER BY published_at DESC",
        ids).fetchall()


def _truthy(v):
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "y")


# Tick the Yes / No radio of one question: find the smallest element whose text is the
# question, walk up to the nearest block that holds radio buttons, pick the one labelled `choice`.
_PICK_RADIO_JS = r"""([pattern, choice]) => {
  const rx = new RegExp(pattern, 'i');
  let q = null;
  for (const el of document.querySelectorAll('label, legend, p, span, div, h2, h3, h4')) {
    if (!rx.test(el.innerText || '')) continue;
    if (!q || q.contains(el)) q = el;
  }
  if (!q) return 'question not found';
  const want = choice.toLowerCase(), wantValue = want === 'yes' ? 'true' : 'false';
  for (let p = q; p && p !== document.body; p = p.parentElement) {
    const radios = [...p.querySelectorAll('input[type=radio]')];
    if (!radios.length) continue;
    for (const r of radios) {
      const lab = (r.id && document.querySelector(`label[for="${CSS.escape(r.id)}"]`)) || r.closest('label');
      const text = ((lab && lab.innerText) || (r.parentElement && r.parentElement.innerText) || '').trim().toLowerCase();
      const value = (r.value || '').toLowerCase();
      if (text !== want && value !== want && value !== wantValue) continue;
      if (!r.checked) (lab || r).click();
      if (!r.checked) r.click();
      return r.checked ? 'ok' : 'did not stay selected';
    }
    return `no "${choice}" choice next to the question`;
  }
  return 'no radio buttons next to the question';
}"""

_BANNER_JS = r"""([title, text]) => {
  let b = document.getElementById('autobid-banner');
  if (!b) { b = document.createElement('div'); b.id = 'autobid-banner'; document.body.appendChild(b); }
  b.style.cssText = `position:fixed;bottom:0;left:0;right:0;z-index:2147483647;padding:10px 16px;
    background:#b35900;color:#fff;font:14px/1.4 Segoe UI,Arial,sans-serif;white-space:pre-wrap`;
  b.textContent = 'AutoBid: ' + title + '\n' + text;
}"""


def banner(page, title, text):
    """An orange bar at the bottom of a tab left open for you, with the reason."""
    try:
        page.evaluate(_BANNER_JS, [title, text])
    except Exception:
        pass


def fill_application(page, resolved, profile, dry_run=False):
    """Fill the open application form from profile + bank answers."""
    # Map title/path → value
    values = {}
    for item in resolved:
        q = item["q"]
        val = item.get("value")
        if bank_mod._is_empty(val):
            continue
        values[(q.get("path") or "").lower()] = val
        values[(q.get("title") or "").strip().lower().rstrip("?:*").strip()] = val

    def val_for(*names):
        for n in names:
            if n.lower() in values:
                return values[n.lower()]
        return None

    # Direct profile fills (Picture 5)
    mapping = [
        (("Full Name", "full name", "full_name", "name"), profile.get("name"), "textbox"),
        (("Email", "email"), profile.get("email"), "textbox"),
        (("Set a Password", "password", "set a password"), profile.get("password"), "password"),
        (("Confirm Password", "confirm password"), profile.get("password"), "password"),
        (("Set Your Location", "location", "set your location"), profile.get("location"), "textbox"),
        (("Desired Salary", "desired salary"), profile.get("desired_salary"), "textbox"),
        (("Phone", "phone"), profile.get("phone"), "textbox"),
        (("LinkedIn URL", "linkedin"), profile.get("linkedin"), "textbox"),
        (("GitHub URL", "github"), profile.get("github"), "textbox"),
    ]
    for names, value, kind in mapping:
        if bank_mod._is_empty(value):
            continue
        filled = False
        for name in names:
            try:
                loc = page.get_by_label(re_label(name), exact=False)
                if kind == "password":
                    loc.fill(str(value), timeout=2000)
                else:
                    loc.fill(str(value), timeout=2000)
                filled = True
                break
            except Exception:
                try:
                    page.locator(f'input[placeholder*="{name}" i], textarea[placeholder*="{name}" i]').first.fill(
                        str(value), timeout=1500)
                    filled = True
                    break
                except Exception:
                    pass
        if not filled:
            print(f"    ! could not fill: {names[0]}")

    # Remote checkbox
    if _truthy(profile.get("open_remote", "true")):
        try:
            page.get_by_label(re.compile(r"open to work remotely", re.I)).check(timeout=2000)
        except Exception:
            try:
                page.locator('text=/open to work remotely/i').locator("..").locator(
                    'input[type=checkbox]').check(timeout=1500)
            except Exception:
                pass

    # Years of experience select
    yoe = profile.get("years_experience")
    if not bank_mod._is_empty(yoe):
        try:
            page.get_by_label(re.compile(r"years of experience", re.I)).select_option(
                label=str(yoe), timeout=2000)
        except Exception:
            try:
                page.get_by_label(re.compile(r"years of experience", re.I)).select_option(
                    value=str(yoe), timeout=1500)
            except Exception:
                try:
                    page.get_by_label(re.compile(r"years of experience", re.I)).click()
                    page.get_by_role("option", name=re.compile(re.escape(str(yoe)))).click()
                except Exception:
                    print("    ! could not set years of experience")

    # Yes/No radios: each answer goes into the radio group of ITS question (never "the 2nd
    # No on the page", which lands in another question when the form order differs)
    for label, key in (
        (r"legally authorized to work in the United States", "authorized_us"),
        (r"require sponsorship for a US employment visa", "sponsorship"),
    ):
        if bank_mod._is_empty(profile.get(key)):
            print(f"    ! My profile has no answer for {key} - pick Yes/No yourself")
            continue
        choice = "Yes" if _truthy(profile.get(key)) else "No"
        try:
            res = page.evaluate(_PICK_RADIO_JS, [label, choice])
        except Exception as e:
            res = str(e).splitlines()[0][:100]
        if res == "question not found":
            continue                     # this form does not ask it
        if res != "ok":
            print(f"    ! could not set {key} → {choice}: {res}")

    if dry_run:
        print("    dry-run: form filled, not submitting")
        return "dry_run"

    # Submit
    for sel in ('button:has-text("Submit Application")',
                'button:has-text("Submit application")',
                'button:has-text("Submit")',
                'button:has-text("Apply")'):
        try:
            page.locator(sel).first.click(timeout=3000)
            break
        except Exception:
            continue
    else:
        return "no_submit"

    # wait for Wellfound's answer: its confirmation, or the email-code step
    for _ in range(20):
        page.wait_for_timeout(750)
        if wf.is_email_verify_page(page):
            return "email_verify"
        if confirmed(page):
            return "applied"
    return "submitted"


_DONE = re.compile(r"application (has been |was )?(successfully )?(submitted|sent|received)|"
                   r"thank(s| you)( so much)? for applying|you('ve| have) (successfully )?applied", re.I)


def confirmed(page):
    """Applied ONLY when Wellfound says so on the page. Clicking Submit, leaving the email
    step or seeing your Profile page is not a confirmation."""
    try:
        return bool(_DONE.search(page.inner_text("body", timeout=2000)[:8000]))
    except Exception:
        return False


def re_label(name):
    import re as _re
    return _re.compile(_re.escape(name), _re.I)


def wait_email_verify(page, job):
    """Picture 6 — you enter the 6-digit code; bot waits."""
    VERIFY_FLAG.parent.mkdir(parents=True, exist_ok=True)
    VERIFY_FLAG.write_text(job["id"], encoding="utf-8")
    notify("AutoBid Wellfound: verify email",
           f"Enter the 6-digit code for {job['title']} ({job['company'] or job['org']})")
    print("    >>> Email verification required — enter the 6-digit code in the Chrome window.")
    print("        Click Continue in the app when done (or wait for the page to advance).")
    deadline = time.time() + BATCH_WAIT_MIN * 60
    while time.time() < deadline:
        if stop_requested():
            VERIFY_FLAG.unlink(missing_ok=True)
            return "stopped"
        if wait_while_paused():
            VERIFY_FLAG.unlink(missing_ok=True)
            return "stopped"
        if confirmed(page):              # code typed and Wellfound confirmed the application
            VERIFY_FLAG.unlink(missing_ok=True)
            return "verified"
        time.sleep(1.5)
    VERIFY_FLAG.unlink(missing_ok=True)
    return "timeout"


def apply_job(page, conn, job, bank, dry_run=False):
    resolved = bank_mod.resolve_job(conn, job["id"], bank)
    missing = bank_mod.blocking(resolved)
    if missing:
        titles = ", ".join(i["q"]["title"] for i in missing[:5])
        print(f"  skip {job['title']}: missing answers ({titles})")
        return "skipped"

    url = job["apply_url"] or wf.apply_url(job["id"])
    print(f"  → {job['company'] or job['org']}: {job['title']}")
    page.goto(url, wait_until="domcontentloaded", timeout=120_000)
    wf.dismiss_cookies(page)
    if not wf.wait_for_apply_form(page):
        print("    ! apply form did not open")
        db.set_status(conn, job["id"], "needs_you", "apply form missing")
        return "failed"

    result = fill_application(page, resolved, bank["profile"], dry_run=dry_run)
    if result == "dry_run":
        return "dry_run"
    if result == "no_submit":
        db.set_status(conn, job["id"], "needs_you", "submit button missing")
        return "failed"
    if result == "email_verify":
        db.set_status(conn, job["id"], "needs_you", "email verification")
        vr = wait_email_verify(page, job)
        if vr in ("verified",):
            db.set_status(conn, job["id"], "applied")
            print("    APPLIED (after email verify)")
            return "applied"
        print(f"    needs you ({vr})")
        return "needs_you"
    if result == "applied":
        db.set_status(conn, job["id"], "applied")
        print("    APPLIED")
        return "applied"
    # Submit clicked, but Wellfound showed no confirmation: not applied until you check it
    db.set_status(conn, job["id"], "needs_you", "submitted, but no confirmation seen - check the tab")
    print("    no confirmation after Submit - tab kept open for you (stays 'needs_you')")
    return "needs_you"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--jobs-file")
    parser.add_argument("--batch", type=int, default=BATCH_SIZE)
    args = parser.parse_args()
    ids = []
    if args.jobs_file:
        ids = json.loads(Path(args.jobs_file).read_text(encoding="utf-8"))
    conn = db.connect()
    bank = bank_mod.load_bank()
    jobs = load_jobs(conn, ids)
    print(f"{len(jobs)} job(s)" + (" [DRY RUN]" if args.dry_run else ""))
    if not jobs:
        return

    STOP_FLAG.unlink(missing_ok=True)
    VERIFY_FLAG.unlink(missing_ok=True)
    stats = {"applied": 0, "dry_run": 0, "needs_you": 0, "failed": 0, "skipped": 0}
    with sync_playwright() as pw:
        ctx = wf.open_ctx(pw)
        keep = []            # tabs of bids that did not finish: left open for you
        try:
            for job in jobs:
                if wait_while_paused() or stop_requested():
                    print("Stopped.")
                    break
                why = remote.job_reason(job)
                if why:      # remote jobs only
                    print(f"  skip {job['title']}: not remote ({why})")
                    continue
                # one tab per job: the next job never overwrites a form you still have to finish
                page = ctx.new_page()
                try:
                    r = apply_job(page, conn, job, bank, dry_run=args.dry_run)
                except Exception as e:
                    r = "failed"
                    db.set_status(conn, job["id"], "needs_you", str(e)[:160])
                    print(f"    FAILED: {e}")
                    banner(page, "NOT applied - the bot hit an error", str(e).splitlines()[0][:300])
                stats[r] = stats.get(r, 0) + 1
                if r in ("applied", "skipped") or page.url in ("about:blank", ""):
                    try:
                        page.close()
                    except Exception:
                        pass
                else:
                    if r != "failed":
                        banner(page, {"dry_run": "dry run - filled, NOT submitted",
                                      "needs_you": "not finished - please finish this one"}.get(r, r),
                               "Close this tab when you are done.")
                    keep.append((job, page, r != "dry_run"))
                    print("    tab kept open for you - going on with the next job")
            wait_for_tabs(ctx, keep, conn)
        finally:
            try:
                ctx.close()
            except Exception:
                pass
    print("Done:", stats)


def wait_for_tabs(ctx, kept, conn):
    """Never close the browser while a bid tab still needs you: wait until you closed those
    tabs (or the browser window). The app's Stop button ends it at any time.
    kept: [(job, page, watch)]. A watched tab you finish is marked applied once Wellfound
    confirms it; a tab you close unfinished stays 'needs_you'."""
    kept = [k for k in kept if not k[1].is_closed()]
    pages = [p for _, p, _ in kept]
    if not pages:
        return
    notify("AutoBid Wellfound: check the browser",
           f"{len(pages)} application(s) not finished - their tabs stay open until you close them.")
    print(f"\n{len(pages)} tab(s) not finished - the browser stays open until you close them "
          f"(or press Stop):")
    for p in pages:
        try:
            print(f"   - {p.title()[:70]}  {p.url}")
        except Exception:
            pass
    while True:
        try:
            if all(p.is_closed() for p in pages) or not ctx.pages:
                break
            if stop_requested():
                print("Stop requested - closing the browser.")
                break
            for item in list(kept):
                job, page, watch = item
                if watch and not page.is_closed() and confirmed(page):
                    db.set_status(conn, job["id"], "applied", "finished by you")
                    print(f"  APPLIED (finished by you): {job['title']}")
                    page.close()
                    kept.remove(item)
            ctx.pages[0].wait_for_timeout(1000)
        except Exception:            # browser window closed
            break
    print("All tabs closed.")


if __name__ == "__main__":
    import activity   # the dashboard shows it as running
    with activity.running("bid"):
        main()
