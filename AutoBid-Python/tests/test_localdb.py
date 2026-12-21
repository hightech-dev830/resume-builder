"""python -m unittest discover tests   (from AutoBid-Python/)"""
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "common"))
import localdb  # noqa: E402


class PrefixSql(unittest.TestCase):
    def test_names(self):
        p = localdb.prefix_sql
        cases = [
            ("SELECT * FROM jobs WHERE id=?", "SELECT * FROM ashby_jobs WHERE id=?"),
            ("UPDATE jobs SET note='jobs done'", "UPDATE ashby_jobs SET note='jobs done'"),
            ("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)",
             "CREATE INDEX IF NOT EXISTS ashby_idx_jobs_status ON ashby_jobs(status)"),
            ("SELECT x FROM profile_jobs p WHERE p.job_id=jobs.id -- don't jobs",
             "SELECT x FROM ashby_profile_jobs p WHERE p.job_id=ashby_jobs.id -- don't jobs"),
            ("SELECT n_jobs, resumes FROM questions", "SELECT n_jobs, resumes FROM ashby_questions"),
            ("SELECT 'it''s jobs' FROM app_meta", "SELECT 'it''s jobs' FROM ashby_app_meta"),
        ]
        for sql, want in cases:
            self.assertEqual(p(sql, "ashby"), want)
            self.assertEqual(p(want, "ashby"), want)       # twice = once


class OneFile(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._old = (localdb.ROOT, localdb.DATA_DIR, localdb.DB_PATH)
        localdb.ROOT, localdb.DATA_DIR = self.tmp, self.tmp / "data"
        localdb.DB_PATH = localdb.DATA_DIR / "autobid.db"

    def tearDown(self):
        localdb.ROOT, localdb.DATA_DIR, localdb.DB_PATH = self._old

    def test_bots_share_one_file_and_old_files_move_in(self):
        old_dir = self.tmp / "Greenhouse" / "data"
        old_dir.mkdir(parents=True)
        old = sqlite3.connect(old_dir / "greenhouse.db")
        old.executescript("CREATE TABLE jobs (id TEXT PRIMARY KEY, title TEXT, status TEXT);"
                          "CREATE INDEX idx_jobs_status ON jobs(status);"
                          "INSERT INTO jobs VALUES ('1', 'Engineer', 'ready');")
        old.commit()
        old.close()
        gh = localdb.connect("greenhouse")
        self.assertEqual(gh.execute("SELECT title FROM jobs").fetchone()[0], "Engineer")
        self.assertTrue((old_dir / "greenhouse.db.moved-to-autobid").exists())
        ash = localdb.connect("ashby")
        ash.executescript("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, title TEXT, status TEXT);")
        ash.execute("INSERT INTO jobs VALUES ('1', 'Other', 'new')")
        ash.commit()
        self.assertEqual(gh.execute("SELECT title FROM jobs WHERE id='1'").fetchone()[0], "Engineer")
        raw = localdb.open_raw()
        names = {r[0] for r in raw.execute("SELECT name FROM sqlite_master")}
        self.assertTrue({"greenhouse_jobs", "ashby_jobs", "greenhouse_idx_jobs_status", "resumes"} <= names)
        localdb.refresh_all_jobs_view(raw)
        self.assertEqual(raw.execute("SELECT COUNT(*) FROM all_jobs").fetchone()[0], 2)
        for c in (gh, ash, raw):
            c.close()


if __name__ == "__main__":
    unittest.main()
