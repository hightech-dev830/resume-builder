"""What each bot is doing right now, for the dashboard: one small file per running task.

    AutoBid-Python/data/activity/<platform>-<task>.json   {"pid", "task", "started_at", "args"}

A bot script wraps its work in `with activity.running("bid"):`; the file is removed when it
ends. A file whose process is gone (crash, "Stop now") counts as not running.
"""
import json
import os
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent / "data" / "activity"
TASKS = {"collect": "Collecting jobs", "bid": "Auto-bid", "resume": "Making resumes"}


def _platform():
    b = (os.environ.get("AUTOBID_BOT") or "").strip().lower()
    return "ashby" if b == "ashbyhq" else b


@contextmanager
def running(task):
    path = DIR / f"{_platform() or 'bot'}-{task}.json"
    try:
        DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"pid": os.getpid(), "task": task, "args": sys.argv[1:],
                                    "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}),
                        encoding="utf-8")
    except OSError:
        pass
    try:
        yield
    finally:
        try:
            if json.loads(path.read_text(encoding="utf-8")).get("pid") == os.getpid():
                path.unlink()
        except Exception:
            pass


def current():
    """[{platform, task, label, pid, started_at, args}] of the tasks running now."""
    from runlock import _alive
    out = []
    for f in sorted(DIR.glob("*.json")) if DIR.exists() else []:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not _alive(int(d.get("pid") or 0)):
            try:
                f.unlink()
            except OSError:
                pass
            continue
        platform = f.stem.rsplit("-", 1)[0]
        out.append({**d, "platform": platform, "label": TASKS.get(d.get("task"), d.get("task"))})
    return out
