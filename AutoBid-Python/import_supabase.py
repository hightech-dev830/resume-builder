"""ONE-TIME copy of your Supabase data into the local DB (data/autobid.db). Run it once:

    python import_supabase.py

1. Every bot's old job file (Ashbyhq/data/ashbyhq.db, …) is moved into data/autobid.db
   (each bot also does this by itself the first time it starts).
2. Ashby: job statuses of every profile from Supabase table autobid_jobs (sync_db.py --pull).
3. Resumes the bots made (Supabase table resumes, method P_Auto_Ashby / P_Auto_Greenhouse /
   P_Auto_Wellfound) -> the local resumes table, linked to the local job and profile.

Running it again only adds what is still missing. After this, no bot reads or writes Supabase.
Needs SUPABASE_URL + SUPABASE_SECRET_KEY in resume-builder/.env (as before).
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "common"))

import localdb  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

METHODS = {"P_Auto_Ashby": "ashby", "P_Auto_Greenhouse": "greenhouse", "P_Auto_Wellfound": "wellfound"}


def run_in_bot(folder, args):
    """A script in a bot's folder (its own config / db modules)."""
    r = subprocess.run([sys.executable, *args], cwd=ROOT / folder)
    return r.returncode == 0


def profiles_by_email(folder):
    """{email (lower case): (id, name)} of a bot's profiles."""
    try:
        data = json.loads((ROOT / folder / "data" / "profiles.json").read_text(encoding="utf-8"))
    except Exception:
        return {}, None
    out = {}
    for p in data.get("profiles") or []:
        pe = p.get("personal") or {}
        email = (pe.get("email") or ((p.get("resume") or {}).get("basics") or {}).get("email") or "").strip().lower()
        if email:
            out.setdefault(email, (p["id"], p.get("name") or ""))
    first = (data.get("profiles") or [{}])[0]
    return out, (first.get("id"), first.get("name") or "") if first else None


def import_resumes(conn):
    import supabase_db as supa
    rows = supa.select_all("resumes", {"select": "*", "method": supa.in_list(list(METHODS)), "order": "id"})
    print(f"Supabase resumes made by the bots: {len(rows)}")
    have = {r[0] for r in conn.execute("SELECT supabase_id FROM resumes WHERE supabase_id IS NOT NULL")}
    cols = {r[1] for r in conn.execute("PRAGMA table_info(resumes)")}
    added = linked = 0
    for r in rows:
        platform = METHODS[r["method"]]
        if r["id"] in have:
            continue
        folder = localdb.PLATFORMS[platform]
        url = r.get("source_url") or r.get("job_link") or ""
        job = None
        if url and conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (f"{platform}_jobs",)).fetchone():
            job = conn.execute(f"SELECT id FROM {platform}_jobs WHERE job_url=? OR apply_url=? LIMIT 1",
                               (url, url)).fetchone()
        rj = r.get("resume_json")
        email = (((rj or {}).get("basics") or {}).get("email") or "").strip().lower() if isinstance(rj, dict) else ""
        emails, first = profiles_by_email(folder)
        pid, pname = emails.get(email) or (("", "") if email else (first or ("", "")))
        row = {
            "platform": platform, "job_id": job[0] if job else None, "profile_id": pid or "",
            "profile_name": pname, "profile_email": email,
            "company": r.get("company"), "role": r.get("role"), "job_link": r.get("job_link"),
            "apply_url": r.get("apply_url"), "location": r.get("location"), "salary": r.get("salary"),
            "jd": r.get("jd"), "template": r.get("template"),
            "resume_json": json.dumps(rj, ensure_ascii=False) if isinstance(rj, (dict, list)) else rj,
            "pdf_path": r.get("pdf_path"), "resume_dir": r.get("resume_dir"),
            "cover_letter_path": r.get("cover_letter_path"), "status": r.get("status"),
            "bot_status": r.get("bot_status"), "applied_at": r.get("applied_at"),
            "ai_provider": r.get("ai_provider"), "ai_model": r.get("ai_model"),
            "created_at": r.get("created_at"), "updated_at": r.get("updated_at") or r.get("created_at"),
            "source": "supabase", "supabase_id": r["id"],
        }
        row = {k: v for k, v in row.items() if k in cols}
        conn.execute(f"INSERT INTO resumes ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                     list(row.values()))
        added += 1
        linked += bool(job)
    conn.commit()
    print(f"  {added} resume(s) copied ({linked} linked to a local job)")


def main():
    print(f"Local DB: {localdb.DB_PATH}\n")
    for platform, folder in localdb.PLATFORMS.items():
        if (ROOT / folder / "db.py").exists():
            print(f"{folder}: opening its tables in the local DB …")
            run_in_bot(folder, ["-c", "import config, db; db.connect().close()"])
    print("\nAshbyhq: job statuses from Supabase (autobid_jobs) …")
    if not run_in_bot("Ashbyhq", ["sync_db.py", "--pull"]):
        print("  ! not copied (see above); run this script again later")
    print()
    conn = localdb.open_raw()
    try:
        import_resumes(conn)
    except Exception as e:
        print(f"! resumes not copied: {str(e)[:300]}")
        sys.exit(1)
    conn.execute("INSERT OR REPLACE INTO autobid_meta (key, value) VALUES ('supabase_import', ?)",
                 (localdb.now(),))
    conn.commit()
    print("\nDone. From now on the bots use only the local DB; open it with:  python dashboard.py")


if __name__ == "__main__":
    main()
