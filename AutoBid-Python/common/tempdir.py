"""Make sure the TEMP folder exists before anything needs it.

On a Remote Desktop server Windows gives each session its own TEMP folder
(e.g. ...\\AppData\\Local\\Temp\\2). If that folder is deleted (cleanup tools, disk
cleanup, a new session), everything that writes temp files breaks: Playwright fails
with "ENOENT ... mkdtemp ...playwright-artifacts-XXXXXX" and SQLite with
"unable to open database file".

ensure_temp() re-creates the folder, or - if that is not possible - points TEMP/TMP
to AutoBid-Python/.cache/tmp. The bots call it from config.py, so the app, Apply,
Collect and every child process they start (they inherit os.environ) are covered.
"""
import os
import tempfile
from pathlib import Path

_FALLBACK = Path(__file__).resolve().parent.parent / ".cache" / "tmp"


def _usable(path):
    try:
        p = Path(path)
        p.mkdir(parents=True, exist_ok=True)
        probe = p / f".autobid-probe-{os.getpid()}"
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def ensure_temp():
    current = os.environ.get("TEMP") or os.environ.get("TMP") or tempfile.gettempdir()
    target = current if current and _usable(current) else None
    if target is None:
        target = str(_FALLBACK) if _usable(_FALLBACK) else None
        if target is None:
            return current      # nothing better available; leave it as it was
        print(f"! temp folder {current} is missing or not writable - using {target}")
    for var in ("TEMP", "TMP", "TMPDIR"):
        os.environ[var] = target
    tempfile.tempdir = None     # let tempfile pick up the (new) folder
    return target


ensure_temp()
