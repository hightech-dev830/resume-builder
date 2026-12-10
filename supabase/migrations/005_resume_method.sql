-- resumes.source -> resumes.method: which program made the resume.
-- Run once in Supabase → SQL Editor → New query → paste → Run. Safe to re-run.
--
--   P_Auto_Ashby, P_Auto_Greenhouse, P_Auto_Wellfound   Python AutoBid bots
--   P_Auto_Dice, P_Manual_Dice                          Dice bot (auto bid / bid marked by hand)
--   Extension1                                          Chrome extension (extension/)
--   Extension2                                          Chrome extension v2 (extension-v2/)
--   ExtensionB                                          Chrome extension bulk link (extension-bulk-link/)
--   manual                                              Resume Builder web / desktop app

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'resumes' AND column_name = 'source')
     AND NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'resumes' AND column_name = 'method') THEN
    ALTER TABLE public.resumes RENAME COLUMN source TO method;
  END IF;
END $$;

ALTER TABLE public.resumes ADD COLUMN IF NOT EXISTS method TEXT NOT NULL DEFAULT 'manual';
ALTER TABLE public.resumes ALTER COLUMN method SET DEFAULT 'manual';

-- the old values of the rows already there
UPDATE public.resumes SET method = CASE method
    WHEN 'ashby'       THEN 'P_Auto_Ashby'
    WHEN 'greenhouse'  THEN 'P_Auto_Greenhouse'
    WHEN 'wellfound'   THEN 'P_Auto_Wellfound'
    WHEN 'dice'        THEN 'P_Auto_Dice'
    WHEN 'dice-manual' THEN 'P_Manual_Dice'
    WHEN 'jobright'    THEN 'Extension1'
    WHEN 'links'       THEN 'ExtensionB'
    ELSE method END
  WHERE method IN ('ashby', 'greenhouse', 'wellfound', 'dice', 'dice-manual', 'jobright', 'links');

CREATE INDEX IF NOT EXISTS resumes_method_idx ON public.resumes (method);

-- Chrome extension v2 signs in as a Supabase user (publishable key + the user's token) and saves a
-- row here when a resume is downloaded. It may only see and change its own rows (method Extension2);
-- every other row stays reachable with the secret key only.
GRANT SELECT, INSERT, UPDATE ON public.resumes TO authenticated;
GRANT USAGE, SELECT ON SEQUENCE public.resumes_id_seq TO authenticated;
DROP POLICY IF EXISTS "extension v2 rows" ON public.resumes;
CREATE POLICY "extension v2 rows" ON public.resumes FOR ALL TO authenticated
  USING (method = 'Extension2') WITH CHECK (method = 'Extension2');
