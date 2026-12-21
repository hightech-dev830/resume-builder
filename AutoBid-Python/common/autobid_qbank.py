"""The answer bank + My profile of ONE bot, kept in a local file (nothing shared with other bots).

    AutoBid-Python/Ashbyhq/data/answer_bank.json     (Greenhouse/…, Wellfound/…)
    {
      "questions": {key: {key, platform, question, type, form, note, choices, asked_in_jobs,
                          answer, updated_at}},
      "profile":   {key: value}      (old single My profile: now only the seed of profile #1)
    }

My profile = the ACTIVE profile of the Profiles tab (common/profiles.py, data/profiles.json).

The first time a bot runs, the file starts empty. Nothing is read from Supabase.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KNOWN_PLATFORMS = ("ashby", "greenhouse", "wellfound", "ashbyhq")
BOT_DIRS = {"ashby": "Ashbyhq", "ashbyhq": "Ashbyhq", "greenhouse": "Greenhouse", "wellfound": "Wellfound"}
FILE_NAME = "answer_bank.json"

_lock = threading.Lock()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_platforms(raw, ensure=None) -> list[str]:
    """Coerce a stored value to a sorted unique list of platform ids."""
    out = []
    if isinstance(raw, list):
        out = [str(x).strip().lower() for x in raw if x]
    elif isinstance(raw, str) and raw.strip():
        s = raw.strip()
        if s.startswith("{") and s.endswith("}"):
            inner = s[1:-1]
            out = [p.strip().strip('"').lower() for p in inner.split(",") if p.strip()]
        else:
            out = [s.lower()]
    ensure = (ensure or "").strip().lower()
    if ensure and ensure not in out:
        out.append(ensure)
    seen, ordered = set(), []
    for p in out:
        if p and p not in seen:
            seen.add(p)
            ordered.append(p)
    return ordered or (["ashby"] if not ensure else [ensure])


# ------------------------------------------------------------------ the file

def _platform(platform=None):
    p = (platform or os.environ.get("AUTOBID_BOT") or "").strip().lower()
    if p not in BOT_DIRS:
        raise RuntimeError(f"unknown bot {p!r} for the answer bank (AUTOBID_BOT not set?)")
    return p


def bank_path(platform=None) -> Path:
    return ROOT / BOT_DIRS[_platform(platform)] / "data" / FILE_NAME


def _seed(platform):
    """A new, empty answer bank (My profile is in the Profiles tab)."""
    print(f"  {BOT_DIRS[platform]}: new empty answer bank ({BOT_DIRS[platform]}/data/{FILE_NAME})")
    return {"questions": {}, "profile": {}}


def _read(platform):
    path = bank_path(platform)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = _seed(platform)
        _write(platform, data)
    except Exception as e:
        raise RuntimeError(f"{path} is not valid JSON ({e}); fix it or restore a backup") from e
    data.setdefault("questions", {})
    data.setdefault("profile", {})
    return data


def _write(platform, data):
    path = bank_path(platform)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _change(platform, fn):
    with _lock:
        data = _read(platform)
        out = fn(data)
        _write(platform, data)
        return out


# ------------------------------------------------------------------ questions

def fetch_all_questions(platform=None):
    return sorted(_read(_platform(platform))["questions"].values(), key=lambda r: r["key"])


def fetch_questions_for(platform: str):
    return fetch_all_questions(platform)


def shared_fetch_questions(platform: str):
    return fetch_all_questions(platform)


def upsert_rows(rows, platform: str):
    """Add / update question rows (by key)."""
    platform = _platform(platform)
    rows = [r for r in rows or [] if r.get("key")]
    if not rows:
        return

    def apply(data):
        for r in rows:
            prev = data["questions"].get(r["key"]) or {}
            data["questions"][r["key"]] = {
                "platform": normalize_platforms(r.get("platform") or prev.get("platform"), ensure=platform),
                "key": r["key"],
                "question": r.get("question") or prev.get("question") or "",
                "type": r.get("type") or prev.get("type") or "",
                "form": r.get("form") or prev.get("form") or "",
                "note": r.get("note"),
                "choices": r.get("choices"),
                "asked_in_jobs": int(r.get("asked_in_jobs") or 0),
                "answer": r.get("answer") if "answer" in r else prev.get("answer"),
                "updated_at": r.get("updated_at") or _now(),
            }
    _change(platform, apply)


def patch_answer(key: str, answer, platform: str):
    """Set the answer of one question. Returns [row] or [] when the key is unknown."""
    platform = _platform(platform)

    def apply(data):
        row = data["questions"].get(key)
        if not row:
            return []
        row["answer"], row["updated_at"] = answer, _now()
        return [dict(row)]
    return _change(platform, apply)


def delete_unanswered(keys, platform: str):
    platform = _platform(platform)
    keys = set(keys or [])
    if not keys:
        return

    def apply(data):
        for k in keys:
            r = data["questions"].get(k)
            if r is not None and r.get("answer") in (None, "", []):
                del data["questions"][k]
    _change(platform, apply)


# ------------------------------------------------------------------ My profile

def fetch_profile(platform=None) -> dict:
    """The ACTIVE profile's personal info (Profiles tab, data/profiles.json)."""
    import profiles
    return dict(profiles.active(_platform(platform))["personal"])


def upsert_profile(values: dict, platform=None):
    """Save fields {key: value} of the ACTIVE profile (only the given keys change)."""
    import profiles
    profiles.update_personal(values, _platform(platform))
