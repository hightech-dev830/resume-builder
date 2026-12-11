"""Remote jobs only: every bot skips Hybrid and On-site jobs (collect, Jobs list, Apply).

A job is NOT remote when
  - the site marks it Hybrid / On-site (Ashby workplaceType; Wellfound / Greenhouse rows keep
    whatever their scraper stored), or
  - its location or title says hybrid, on-site, in-office or in-person, e.g.
    "Hybrid - San Francisco", "Senior Engineer (Hybrid-Remote/Onsite)", "Remote / In-Person".

skip_not_remote(conn) marks such jobs of a bot's database 'skipped' ("not remote: ...")
unless you already applied (or went further); it runs whenever a bot opens its database.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

_NOT_REMOTE_TEXT = re.compile(
    # "hybrid cloud / infrastructure / app ..." is technology, not a work arrangement
    r"\bhybrid\b(?![- ]?(cloud|infra|app|mobile|search|model|vehicle|ev\b|energy|system|work ?load|it\b))"
    r"|\bon[- ]?site\b|\bin[- ]office\b|\bin[- ]person\b|\boffice[- ]based\b", re.I)
_REMOTE = re.compile(r"\bremote\b|\bdistributed\b|\banywhere\b|\bwork from home\b|\bwfh\b", re.I)
_NOT_REMOTE_TYPE = {"hybrid": "Hybrid", "onsite": "On-site", "on-site": "On-site", "office": "On-site"}

# statuses the bot may still bid on: only these are changed to 'skipped'
_OPEN = ("new", "ready", "needs_you", "failed")


def not_remote_reason(workplace_type="", location="", locations_all="", title=""):
    """Why this job is not remote ("Hybrid", "On-site", "location says 'hybrid'", ...),
    or None when it is remote."""
    wt = str(workplace_type or "").strip().lower()
    if wt in _NOT_REMOTE_TYPE:
        return _NOT_REMOTE_TYPE[wt]
    locs = [str(location or "")]
    try:
        extra = json.loads(locations_all) if isinstance(locations_all, str) else locations_all
        locs += [str(x) for x in extra or []]
    except Exception:
        locs.append(str(locations_all or ""))
    locs = [l.strip() for l in locs if l and l.strip()]
    # one location line that is plainly remote ("Remote - US") = you may work remotely, even
    # when other lines list hybrid offices ("Hybrid - NYC")
    remote_option = any(_REMOTE.search(l) and not _NOT_REMOTE_TEXT.search(l) for l in locs)
    if not remote_option:
        m = _NOT_REMOTE_TEXT.search(" | ".join(locs))
        if m:
            return f"location says '{m.group(0)}'"
    m = _NOT_REMOTE_TEXT.search(str(title or ""))
    if m:
        return f"title says '{m.group(0)}'"
    return None


def looks_remote(locations, title=""):
    """A location line (or the title) plainly says remote ("Remote - US", "NYC | Remote")."""
    return any(_REMOTE.search(str(l)) and not _NOT_REMOTE_TEXT.search(str(l))
               for l in [*(locations or []), title or ""] if l)


def job_reason(job):
    """not_remote_reason() for a sqlite3.Row / dict job."""
    def g(k):
        try:
            return job[k] or ""
        except (KeyError, IndexError):
            return ""
    return not_remote_reason(g("workplace_type"), g("location"), g("locations_all"), g("title"))


def skip_not_remote(conn):
    """Mark the not-remote jobs still open for bidding as 'skipped'. Returns how many."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    pick = ", ".join(c for c in ("id", "workplace_type", "location", "locations_all", "title") if c in cols)
    ph = ",".join("?" * len(_OPEN))
    rows = conn.execute(f"SELECT {pick} FROM jobs WHERE status IN ({ph})", _OPEN).fetchall()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    changes = []
    for r in rows:
        why = job_reason(r)
        if why:
            changes.append((f"not remote: {why}", now, r["id"] if hasattr(r, "keys") else r[0]))
    if changes:
        set_at = ", status_at=?" if "status_at" in cols else ""
        sql = f"UPDATE jobs SET status='skipped', note=?{set_at} WHERE id=?"
        conn.executemany(sql, changes if set_at else [(n, i) for n, _, i in changes])
        conn.commit()
    return len(changes)
