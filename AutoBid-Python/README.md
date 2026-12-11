# AutoBid-Python

Fast Python auto-bid bots. Each job site has its own folder, and shared code lives in [`common/`](common/).

| Bot | Site | Status |
|---|---|---|
| [Ashbyhq](Ashbyhq/) | ~2,165 companies on Ashby (`jobs.ashbyhq.com/<company>`), remote US | Scraping, answer bank, tailored resumes, batch bidding, desktop app |
| [Wellfound](Wellfound/) | ~4,089 companies on Wellfound (`wellfound.com/company/<slug>`), remote | Collect + apply form fill + email-verify pause, desktop app |
| [Greenhouse](Greenhouse/) | MyGreenhouse + ~3,400 company boards (`job-boards.greenhouse.io/<token>`) | Wait-login, scrape + Apply links, replace base resume with AI PDF, submit |

Requires Python 3.9+. The Ashbyhq bot also needs `pip install playwright` (it drives your installed Chrome) and Node.js (for its own resume engine in `common/engine`).

## Each bot stands alone

A bot reads nothing from the other bots, the Chrome extensions or Resume Builder. Everything it needs is set in its own desktop app:

| Tab | What | Saved in |
|---|---|---|
| Answers → My profile | Name, contact, links, location, work, eligibility, education, self-ID, … (`common/profile_fields.py`) | `<Bot>/data/answer_bank.json` |
| Answers → questions | The questions the collected jobs ask (Apply no longer reads answers from here) | `<Bot>/data/answer_bank.json` |
| Resume | Resume prompt, cover letter prompt, **question prompt**, base resume JSON, template, output folder, file name; the JSON structure (read only) | `resume_settings-<bot>.json` |
| AI | Platform + model per task; API keys + proxy | `ai_settings-<bot>.json`; keys in `api_keys-<bot>.json` (git-ignored) |

On first start each file is filled once from what this PC used before (the shared Supabase answer bank / profile, Resume Builder's prompt, base resume and keys), then never read from there again. Uploading the jobs and each bid to Resume Builder (`sync_db.py`, `resume_cloud.py`) is unchanged.

## How a bid works (Ashby, Greenhouse)

1. **Resume.** The AI writes the tailored resume JSON from the resume prompt, the base resume and the job description. It is rendered as `<file name>_Resume.pdf` and `<file name>_Resume.docx` (same template style) plus `resume.json`, and saved in the Supabase `resumes` table (with the resume JSON).
2. **Answers.** One more AI call answers every question that is not a My profile field. The call gets the question prompt (Resume tab), My profile, the tailored resume JSON, the job description and the questions with their options. There is no answer bank.
3. **Fill.** The bot opens the job page, uploads the resume, fills My profile fields and the AI answers.
4. **Gaps.** A required field still empty before Submit goes to the AI again, the same way, and is filled. Then Submit.

## How every bot scrapes: two stages

All platform bots follow the same pattern, so the expensive work only happens for jobs worth applying to.

| Stage | What it downloads | For which jobs |
|---|---|---|
| **1. Job scraping** | The job **list**: title, department, locations, workplace type, pay summary | Every job on the site (small and fast) |
| *filter* | Location/workplace filter (e.g. remote US), then **relevance**: is it a software/hardware development or engineering-management role? | — |
| **2. Job details scraping** | Description, pay details, application questions | **Relevant jobs only** |

Relevance is decided by [`common/relevance.py`](common/relevance.py), the same for every platform:

1. **Cache:** the same title and department were decided before (`.cache/relevance.json`).
2. **Rules:** clear titles. "Senior Backend Engineer" → yes, "Account Executive" → no. Titles containing *engineer*, *developer* or *engineering* are never rejected by rules alone.
3. **AI:** only the unclear rest, such as "Solutions Engineer", "Product Manager" or "Data Scientist", sent 150 titles per call. It uses the platform chosen in the desktop app's AI tab: Claude Code (`claude -p`, your login, no API key), or the Claude / OpenAI API with your own key. The criteria are the `TARGET` text at the top of `relevance.py`. Edit it to widen or narrow what counts as relevant.

A new platform bot needs only two functions: `list jobs` (stage 1) and `job details` (stage 2). It reuses `relevance.py`, `resume.py`, `web_ai.py`, `captcha.py`, `notify.py` and `browser.py`.

## common/

| File | Purpose |
|---|---|
| `relevance.py` | Stage-1 filter: software/hardware development + engineering management |
| `resume.py` + `resume_bridge.js` + `engine/` | Tailored resume + cover letter from the bot's Resume tab, rendered by the bots' own copy of the resume engine (prompts, JSON schema, merge rules, templates, PDF, fonts) |
| `resume_settings.py`, `resume_ui.py` | The Resume tab and its file `resume_settings-<bot>.json` |
| `profile_fields.py` | My profile fields and which question titles they answer (e.g. any LinkedIn URL question) |
| `autobid_qbank.py` | The bot's own answer bank + profile file (`<Bot>/data/answer_bank.json`) |
| `ai_answers.py` | Answers questions without a saved answer with the AI, from the tailored resume.json (also right before Submit) |
| `web_ai.py` | One AI interface for every platform: Claude Code / Cursor CLI (your login), Claude API / OpenAI API (your key), web chat sites (supported but not recommended) |
| `ai_settings.py` | Platform + model per task (resume writing, job sorting), set in the app's AI tab. API keys + proxy are this bot's own (`api_keys-<bot>.json`, git-ignored) |
| `supabase_db.py` | Small Supabase client (jobs + bid upload to Resume Builder, one-time import) |

| `browser.py` | Per-bot Chrome profiles (`.browser-profile-ashby` / `-greenhouse` / `-wellfound` / `-mail`) so platforms can bid in parallel; mail is for Greenhouse email security codes |
| `mail_code.py` | Read Greenhouse 8-character security codes from Gmail in `.browser-profile-mail` |
| `captcha.py`, `notify.py` | Bot-check detection and Windows notifications |

**API platforms** (`claude_api`, `openai_api`) call the API through `resume_bridge.js ai-complete` (the engine's `ai.js`: official SDKs, the bot's proxy) with the bot's own key. A resume request is system prompt + base resume + job, JSON schema enforced. An empty model box means claude-opus-5-5 / gpt-5.
