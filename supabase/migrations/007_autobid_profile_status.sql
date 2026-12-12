-- AutoBid-Python profiles: every profile (candidate) has its own status of a job.
-- Run once in Supabase → SQL Editor → New query → paste → Run. Safe to re-run.
--
-- profile_status = {"_job": {status, note, status_at, applied_at},             the job's own state
--                   "<profile email>": {status, status_at, note, applied_at}, …}
-- The Ashby bot's sync merges it per profile (newest status_at wins). The old columns
-- (status, status_at, note, applied_at) keep the first profile's status.

ALTER TABLE public.autobid_jobs ADD COLUMN IF NOT EXISTS profile_status JSONB;
