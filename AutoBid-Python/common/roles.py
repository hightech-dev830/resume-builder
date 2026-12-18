"""Role of a job and its relevance score (%), used to sort / filter the Jobs board.

Every job gets ONE role (from its title, and the department when the title is vague):

    ROLES (your order and %)                      e.g.
    Software Development              100%       Software / Backend / Frontend / Full-stack / Mobile Engineer
    AI Engineering                     95%       AI / LLM / GenAI / Agents Engineer, AI Researcher
    ML Engineering                     90%       ML / Deep Learning / Computer Vision Engineer, Applied Scientist
    …
    Not a tech role                     0%       sales, support, marketing, HR, finance, medical … (not relevant)

How (cheapest first): saved decision (.cache/roles.json) -> title rules (role_of) -> the AI
for the titles the rules cannot place ("unclear"; only when a CLI / API is set for job
sorting in the AI tab). jobs.role holds the key; jobs.relevant = 0 for "none".

Change a role's % in ROLES below (or in <bot>/data/role_scores.json: {"software": 100, …}).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

# (key, name, short name for the board, default %, what belongs to it - for the AI)
ROLES = [
    ("software", "Software Development", "Software", 100,
     "software / backend / frontend / full-stack / web / mobile (iOS, Android) / game engineers and developers"),
    ("ai", "AI Engineering", "AI", 95,
     "AI, LLM, GenAI, NLP, AI-agent engineers and developers, AI researchers, applied AI"),
    ("ai_ml", "ML Engineering", "ML", 90,
     "machine-learning, deep-learning, computer-vision, MLOps engineers, applied / research scientists and "
     "research engineers in ML"),
    ("data", "Data Engineering", "Data", 85,
     "data / analytics / BI engineers, data scientists, data / BI / business analysts"),
    ("devops", "DevOps, Cloud & Infrastructure", "DevOps / Cloud", 80,
     "DevOps, SRE, platform, cloud (AWS / Azure / GCP), infrastructure, systems / IT engineers, sysadmins, DBAs"),
    ("ai_training", "AI Training & Evaluation", "AI Training", 75,
     "AI trainers, RLHF / data annotation / labeling, AI evaluators and raters, expert contributors training AI models"),
    ("security", "Security Engineering", "Security", 70,
     "security / AppSec / product security / detection / offensive security engineers and analysts"),
    ("architecture", "Software Architecture", "Architecture", 70,
     "software / solutions / data / cloud / enterprise architects"),
    ("hardware", "Hardware, Firmware & Networking", "Hardware", 65,
     "hardware, electrical, PCB design, embedded, firmware, FPGA / ASIC, robotics, mechanical engineers building "
     "products; network engineers and administrators"),
    ("qa", "QA & Test Automation", "QA", 50,
     "QA engineers, SDET, test automation, quality engineers"),
    ("consulting", "Software Consulting & Pre-sales", "Consulting", 60,
     "technical / software consultants, solutions consultants, sales engineers, pre-sales"),
    ("program_mgmt", "Program & Project Management", "Program / Project", 60,
     "technical program managers, project / delivery managers, scrum masters"),
    ("product_mgmt", "Product Management", "Product", 55,
     "product managers, technical product managers, product owners, heads of product"),
    ("solutions_fde", "Solutions & Forward-Deployed Engineering", "Solutions / FDE", 50,
     "forward-deployed, solutions, implementation, deployment, customer / support / integration engineers"),
    ("eng_mgmt", "Engineering Management", "Eng management", 50,
     "engineering managers, directors / VPs / heads of engineering, CTOs"),
]
NONE = ("none", "Not a tech role", "Not tech", 0,
        "anything else: sales, account management, support, marketing, recruiting, HR, finance, legal, "
        "operations, design-only, medical / clinical, teaching, writing / editing, general applications")
UNCLEAR = "unclear"           # the rules cannot tell; the AI decides at the next collection
ALL = ROLES + [NONE]
NAMES = {k: n for k, n, *_ in ALL}
SHORT = {k: s for k, _n, s, *_ in ALL}
CACHE_PATH = Path(__file__).resolve().parent.parent / ".cache" / "roles.json"


# ------------------------------------------------------------------ scores

def scores(bot_dir=None) -> dict:
    """{role key: %}. A bot may override them in <bot>/data/role_scores.json."""
    out = {k: pct for k, _n, _s, pct, _d in ALL}
    if bot_dir:
        try:
            out.update({k: int(v) for k, v in json.loads(
                (Path(bot_dir) / "data" / "role_scores.json").read_text(encoding="utf-8")).items() if k in out})
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"  ! role_scores.json ignored: {e}")
    return out


def label(role, score_map):
    """'100% · Software' for the board ('? unsorted' when not decided yet)."""
    if not role or role == UNCLEAR:
        return "? unsorted"
    return f"{score_map.get(role, 0)}% · {SHORT.get(role, role)}"


# ------------------------------------------------------------------ Jobs board filter

FILTERS = (["any %", "≥ 90%", "≥ 80%", "≥ 70%", "≥ 60%", "≥ 50%", "unsorted"]
           + [n for _k, n, *_ in ROLES] + [NONE[1]])


def pct(role, score_map):
    """The job's relevance % (-1 = not sorted yet)."""
    return -1 if not role or role == UNCLEAR else score_map.get(role, 0)


def passes(choice, role, score_map):
    """Does a job with this role pass the Relevance filter `choice` (one of FILTERS)?"""
    if not choice or choice == "any %":
        return True
    if choice == "unsorted":
        return not role or role == UNCLEAR
    if choice.startswith("≥"):
        return pct(role, score_map) >= int(re.sub(r"\D", "", choice))
    return NAMES.get(role) == choice


# ------------------------------------------------------------------ title rules
# Every pattern needs the role's own noun (engineer, manager, architect, …), so a word like
# "AI" or "Data" alone never makes a sales or marketing job technical.

_N_ENG = r"(engineers?|engineering|developers?|programmers?|swe)"
_HARD_NONE = re.compile(
    r"\b(help ?desk|desktop support|service desk|it support (specialist|technician|analyst)|"
    r"customer (support|service|care|experience)|support (specialist|agent|associate|representative)|"
    r"recruit(er|ing)?|sourcer|talent (acquisition|partner)|behavior(al)? analyst|bcba|"
    r"(financial|finance|fp&a|credit|investment|equity|tax|legal|policy|marketing|sales|revenue|"
    r"pricing|risk|compliance|fraud|underwriting|actuarial) analyst|"
    r"account (executive|manager|director)|(field|inside|enterprise|regional) sales|sales (rep|representative|"
    r"manager|director|lead|development|executive|associate)|sdr\b|bdr\b|"
    r"technician|mechanic|nurse|physician|psychiatr|therapist|counsel(or|ling)|teacher|tutor\b|"
    r"architectural designer|landscape architect|interior architect|building architect|"
    r"civil engineer|structural engineer|chemical engineer|process engineer|environmental engineer|"
    r"field service engineer|maintenance engineer|biomedical engineer|petroleum engineer|"
    r"construction|estimator|superintendent|"
    r"(product |partner |channel |growth |digital |content |field |brand )?marketing (manager|director|lead|"
    r"specialist|associate)|product marketing|seo|paid (media|search|social)|copywriter|"
    r"business development)\b", re.I)

_RULES = [   # (role, pattern) - first match wins
    ("ai_training", r"\bai (trainer|tutor|rater|evaluator)s?\b|\brl (environment|gym|task)s?\b|trainer project|\brlhf\b|annotat(or|ion)|"
                    r"data label(l)?(ing|er)|\b(ai|model) (output )?evaluat|ai evaluation|"
                    r"generative ai associate|\bprompt (writer|engineer)|freelance .*\bai\b|"
                    r"\bai\b.*\b(trainer|tutor)\b|\(ai (training|evaluation)\)|"
                    r"\b(coding|math|physics|chemistry|biology|stem|writing|language) (expert|specialist)s?\b.*\bai\b"),
    ("consulting", r"\b(sales|demo|pre[- ]?sales|presales) engineer|\bpre[- ]?sales\b|"
                   r"\b(solutions?|technical|technology|software|it|salesforce|sap|erp|crm|cloud|data|ai|"
                   r"implementation|integration|servicenow|workday|netsuite|oracle|microsoft|dynamics|devops)"
                   r" consultants?\b|\bconsultant\b.*\b(software|technical|technology|salesforce|sap|erp|cloud|"
                   r"data|ai|devops|servicenow|workday|netsuite)\b"),
    ("eng_mgmt", r"\bengineering manager|\b(software )?development manager|\bmanager,? software development|\bmanager,? (of )?(software |platform |data |ml |ai )?engineering\b|"
                 r"\b(head|director|vp|vice president|svp|evp)\b.*\b(engineering|technology|software|"
                 r"platform|infrastructure)\b|\bcto\b|chief technology officer|\bengineering (lead|director|head)\b"),
    ("program_mgmt", r"\b(technical )?program manager|\b(technical )?(program|project) management\b|\btpm\b|\bproject (manager|lead|coordinator)|"
                     r"\bdelivery (manager|lead)\b|scrum master|agile coach|release manager|\bpmo\b"),
    ("product_mgmt", r"\bproduct (manager|owner|lead|management)\b|\bgroup pm\b|"
                     r"\b(head|director|vp|vice president|chief)\b.*\bproduct\b|\bcpo\b"),
    ("solutions_fde", r"forward[- ]deployed|\bdeployment (engineer|strategist|lead)|\bsolutions? engineer|"
                      r"\bimplementation (engineer|specialist|lead|manager)|professional services engineer|"
                      r"\bcustomer (success )?engineer|\bintegrations? engineer|technical account manager|"
                      r"\bsupport engineer|\bonboarding engineer|\bfield (application )?engineer\b|"
                      r"\btechnical (success|implementation)s?\b|\bdesignated service engineer"),
    ("architecture", r"\barchitects?\b|\b(solutions?|software|enterprise|cloud|data|technical|systems?) "
                     r"architecture\b"),
    ("security", r"\b(security|appsec|application security|product security|cyber ?security|infosec|"
                 r"detection|threat|offensive|penetration|red team|vulnerability|incident respon\w*|soc|"
                 r"identity|iam|grc)\b.*\b(engineer\w*|analyst|researcher|specialist|responder|tester|hunter|reviewer|expert|"
                 r"lead|manager|operator)s?\b|\bpenetration tester|\bincident responder|"
                 r"\b(manager|director|head|officer|lead|analyst|advisor|architect)\b.*\b(information security|"
                 r"cyber ?security|cloud security|data security|network security|application security|"
                 r"security operations|insider threat|threat intelligence)\b|\bciso\b|"
                 r"chief information security officer|\b(intelligence|cyber|threat) (analyst|advisor)"),
    ("qa", r"\bqa\b|quality assurance|quality engineer|\bsdet\b|\btest(ing)? (automation|engineer|analyst|lead)|"
           r"engineer in test|\b(software )?tester\b|automation tester"),
    ("data", r"\b(data|analytics|business intelligence|bi|etl|dbt|big data|data warehouse)\b.*\b(engineers?|"
             r"analysts?|scientists?|developers?|modell?ers?|specialists?)\b|\bdata scien|"
             r"\b(business|systems|product|operations|reporting|bi) analysts?\b|\banalytics (lead|manager)\b"),
    ("ai", r"\b(ai|a\.i\.|llm|llms|nlp|genai|gen ai|generative ai|applied ai|agentic|agents?|conversational ai)\b"
           r".*\b(engineers?|engineering|developers?|scientists?|researchers?|specialists?|leads?)\b|"
           r"\b(engineers?|developers?|scientists?|researchers?)\b.*\b(ai|llm|llms|nlp|genai|generative ai)\b|"
           r"\bai researcher"),
    ("ai_ml", r"\b(ml|machine learning|deep learning|computer vision|mlops|perception|inference|"
              r"reinforcement learning|speech|vision)\b.*\b(engineers?|engineering|developers?|scientists?|"
              r"researchers?|specialists?|leads?)\b|\b(engineers?|developers?|scientists?|researchers?)\b.*\b("
              r"ml|machine learning|computer vision)\b|\b(applied|research) scientist|"
              r"\bresearch engineer|\bml researcher|member of (the )?research staff|"
              r"reinforcement learning|\bapplied research"),
    ("devops", r"\b(devops|dev ops|site reliability|sre|platform|infrastructure|infra|cloud|systems?|"
               r"reliability|kubernetes|release|build|production|linux|it|database|storage|"
               r"observability|devsecops|virtualization|telecom|unix|windows|azure|aws|gcp)\b.*\b(engineers?|"
               r"engineering|administrators?|admins?|specialists?|operators?)\b|\bsysadmin|"
               r"system administrator|\bdba\b|\b(devops|sre)\b|\bit (manager|lead|director|specialist)\b|"
               r"\binformation technology\b|salesforce administrator|"
               r"\b(manager|director|head|lead|vp)\b.*\b(it operations|systems administration|it infrastructure|"
               r"enterprise systems|infrastructure|of it|it)\b"),
    ("hardware", r"\bnetwork(ing)? (engineers?|administrators?|admins?|architects?|specialists?|operators?)\b|"
                 r"\bpcb (design|layout)|"
                 r"\b(hardware|electrical|electronics?|embedded|firmware|fpga|asic|rtl|robotics?|mechanical|network|networking|"
                 r"mechatronics?|rf|silicon|chip|pcb|analog|power|optical|photonics?|avionics|controls?|"
                 r"board|soc|sensor|battery|motor|verification|validation|thermal|manufacturing|test equipment)"
                 r"\b.*\b(engineers?|developers?|designers?|architects?|scientists?)\b"),
    ("software", r"\b(software|back[- ]?end|front[- ]?end|full[- ]?stack|fullstack|web|mobile|ios|android|"
                 r"game|gameplay|application|applications|api|java|python|golang|go|ruby|rails|react|node|"
                 r"\.net|dotnet|c\+\+|c#|typescript|javascript|php|scala|rust|elixir|unity|unreal|ui|ux "
                 r"engineer|salesforce|shopify|wordpress|product|growth|payments?|integrations?|tools?|"
                 r"founding|staff|principal|senior|sr\.?|junior|jr\.?|lead|mid|associate)\b.*\b"
                 + _N_ENG + r"\b|\b" + _N_ENG + r"\b.*\b(software|backend|frontend|full[- ]?stack|web|mobile|"
                 r"ios|android|java|python|golang|react|node|typescript)\b|^" + _N_ENG + r"\b|"
                 r"\bmember of (the )?technical staff\b|\bmts\b|\bsoftware engineering\b|"
                 r"\b(tech|technical|team) lead\b.*\b(android|ios|mobile|web|backend|frontend|software|"
                 r"full[- ]?stack|product|core)\b|\btech lead\b|\bdevelopers?\b|\bdevrel\b|\b(swe|sde)\b"),
]
_RULES = [(k, re.compile(p, re.I)) for k, p in _RULES]

# words that make a title worth a second look (AI) instead of "not a tech role"
_TECHY = re.compile(r"\b(engineer\w*|developer|programmer|technical|technology|software|hardware|data|"
                    r"ai|ml|cloud|devops|it|scientist|research|architect\w*|analyst|systems?|platform|"
                    r"security|cyber|digital|automation|robotics?|computer|code|coding|tech)\b", re.I)
_TECH_DEPT = re.compile(r"\b(engineering|r ?& ?d|research|technology|tech|software|hardware|platform|"
                        r"infrastructure|data|ai|ml|security|it)\b", re.I)


def role_of(title, department="") -> str:
    """Role key from the title ('none' = not a tech role, 'unclear' = ask the AI)."""
    t = re.sub(r"\s+", " ", str(title or "")).strip()
    if not t:
        return "none"
    if _HARD_NONE.search(t) and not re.search(
            r"\b(software|backend|frontend|full[- ]?stack|data|ml|ai|security|devops|platform|"
            r"solutions?|sales|demo|support) engineer", t, re.I):
        return "none"
    for key, rx in _RULES:
        if rx.search(t):
            return key
    if _TECHY.search(t):
        return UNCLEAR
    if department and _TECH_DEPT.search(department) and re.search(
            r"\b(lead|staff|principal|founding|member)\b", t, re.I):
        return UNCLEAR
    return "none"


# ------------------------------------------------------------------ cache + AI

def _key(title, department):
    norm = lambda s: re.sub(r"\s+", " ", (s or "").strip().lower())  # noqa: E731
    return f"{norm(title)}||{norm(department)}"


def load_cache():
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_cache(cache):
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(cache, indent=0, ensure_ascii=False), encoding="utf-8")


def decide(title, department, cache):
    """Role from the saved AI decision, else the rules."""
    r = role_of(title, department)
    if r != UNCLEAR:
        return r
    return cache.get(_key(title, department)) or UNCLEAR


def ask_ai(ai, items, log=print):
    """items: [(title, department)] (unclear ones). Returns {index: role key}."""
    menu = "\n".join(f"- {k}: {n} ({d})" for k, n, _s, _p, d in ALL)
    lines = "\n".join(f"{n}. {t}  [department: {d or '-'}]" for n, (t, d) in enumerate(items, 1))
    prompt = ("You sort job postings into roles for a software / tech job seeker.\n\nRoles:\n" + menu +
              "\n\nJob postings (number. title [department]):\n" + lines + "\n\n"
              "Give every number exactly one role key. Reply with ONLY one JSON object inside a "
              '```json code block: {"roles": {"1": "software", "2": "none", …}}')
    keys = [k for k, *_ in ALL]
    try:
        data = ai.ask_json(prompt, required_keys=["roles"], effort="low", schema={
            "type": "object", "additionalProperties": False, "required": ["roles"],
            "properties": {"roles": {"type": "object", "additionalProperties": {"type": "string", "enum": keys}}}})
    except Exception as e:
        log(f"  ! role AI failed ({str(e)[:120]}); those jobs stay unsorted")
        return {}
    out = {}
    for n, k in (data.get("roles") or {}).items():
        if str(n).isdigit() and k in keys and 1 <= int(n) <= len(items):
            out[int(n) - 1] = k
    return out


# ------------------------------------------------------------------ jobs table

def ensure_column(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    if "role" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN role TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_role ON jobs(role)")
        conn.commit()


# Raise when ROLES / _RULES change in a way that moves titles between roles: every job DB then
# re-applies the rules once to the jobs it already sorted (2: AI 95 / ML 90 split, networking -> Hardware).
RULES_VERSION = 2


def _resort_once(conn, log):
    """Re-apply the title rules to already-sorted jobs once after RULES_VERSION changed.
    A title the rules cannot place keeps its role (an earlier AI decision)."""
    conn.execute("CREATE TABLE IF NOT EXISTS roles_meta (key TEXT PRIMARY KEY, value TEXT)")
    row = conn.execute("SELECT value FROM roles_meta WHERE key='rules_version'").fetchone()
    if row and str(row[0]) == str(RULES_VERSION):
        return
    moved = 0
    rows = conn.execute(f"SELECT id, title, {_dept_sql(conn)} AS dept, role FROM jobs "
                        f"WHERE role IS NOT NULL AND role != '{UNCLEAR}'").fetchall()
    for job_id, title, dept, old in rows:
        new = role_of(title, dept)
        if new != UNCLEAR and new != old:
            set_role(conn, job_id, new)
            moved += 1
    conn.execute("INSERT OR REPLACE INTO roles_meta (key, value) VALUES ('rules_version', ?)",
                 (str(RULES_VERSION),))
    conn.commit()
    if moved:
        log(f"  roles: new relevance rules — {moved} job(s) re-sorted")


def _dept_sql(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    parts = [c for c in ("dept_path", "department", "team") if c in cols]
    return f"COALESCE({', '.join(f'NULLIF({c}, {chr(39)}{chr(39)})' for c in parts)}, '')" if parts else "''"


def set_role(conn, job_id, role):
    """Store a role; 'none' = not relevant, any other decided role = relevant."""
    if role == UNCLEAR:
        conn.execute("UPDATE jobs SET role=? WHERE id=?", (role, job_id))
    else:
        conn.execute("UPDATE jobs SET role=?, relevant=?, relevance_by=COALESCE(relevance_by, 'role') "
                     "WHERE id=?", (role, 0 if role == "none" else 1, job_id))


def assign(conn, ai=None, only_missing=True, log=print):
    """Give every job without a role one (rules + saved AI decisions; the AI for the unclear
    rest when `ai` is given). Returns {role: count} of the jobs it set."""
    ensure_column(conn)
    try:
        return _assign(conn, ai, only_missing, log)
    finally:
        # Every write here is committed at once: an open write transaction on the app's
        # connection would lock the DB for bid.py / sync_db.py ("database is locked").
        conn.commit()


def _assign(conn, ai, only_missing, log):
    _resort_once(conn, log)
    # relevant always follows the role (e.g. after a sync brought an older yes/no);
    # read first so a normal start does not take the write lock at all
    off = (f"role IS NOT NULL AND role != '{UNCLEAR}' "
           f"AND COALESCE(relevant, -1) != CASE WHEN role='none' THEN 0 ELSE 1 END")
    if conn.execute(f"SELECT 1 FROM jobs WHERE {off} LIMIT 1").fetchone():
        conn.execute(f"UPDATE jobs SET relevant = CASE WHEN role='none' THEN 0 ELSE 1 END WHERE {off}")
        conn.commit()
    where = "role IS NULL" + ("" if only_missing else " OR 1=1")
    if ai is not None:
        where += f" OR role='{UNCLEAR}'"
    rows = conn.execute(f"SELECT id, title, {_dept_sql(conn)} AS dept FROM jobs WHERE {where}").fetchall()
    if not rows:
        return {}
    cache = load_cache()
    counts, unclear = {}, {}
    for r in rows:
        role = decide(r[1], r[2], cache)
        if role == UNCLEAR and ai is not None:
            unclear.setdefault(_key(r[1], r[2]), []).append(r)
            continue
        set_role(conn, r[0], role)
        counts[role] = counts.get(role, 0) + 1
    conn.commit()            # do not hold the write lock while the AI thinks
    keys = list(unclear)
    if keys and ai is not None:
        log(f"  roles: {len(keys)} unclear titles -> asking {getattr(ai, 'label', 'the AI')}")
    for start in range(0, len(keys), 150):
        chunk = keys[start:start + 150]
        got = ask_ai(ai, [(unclear[k][0][1], unclear[k][0][2]) for k in chunk], log=log)
        for i, k in enumerate(chunk):
            role = got.get(i, UNCLEAR)
            if role != UNCLEAR:
                cache[k] = role
            for r in unclear[k]:
                set_role(conn, r[0], role)
                counts[role] = counts.get(role, 0) + 1
        conn.commit()
        save_cache(cache)
    return counts


def summary(counts):
    return ", ".join(f"{SHORT.get(k, k)} {n}" for k, n in sorted(counts.items(), key=lambda x: -x[1]))
