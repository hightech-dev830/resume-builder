"""My profile: the fields every AutoBid bot asks for once, and how form questions map to them.

Each bot keeps its own values (data/answer_bank.json, see autobid_qbank.py); this file only
says WHICH fields exist and which question titles they answer, e.g. "Please provide your
LinkedIn URL (Mandatory)" (type Url) -> profile.linkedin.

Questions that match a profile field are answered from it and never listed in the answer
bank. When the field is empty the question goes to the bank / the AI like any other
(except the CORE fields: a form without your name or email is never sent).
"""
from __future__ import annotations

import re

# (group, key, label, hint)
FIELDS = [
    ("Contact", "name", "Full name", "Legal first + last name"),
    ("Contact", "first_name", "First name", "empty = first word of Full name"),
    ("Contact", "last_name", "Last name", "empty = rest of Full name"),
    ("Contact", "preferred_name", "Preferred name", "empty = Full name"),
    ("Contact", "email", "Email", ""),
    ("Contact", "phone", "Phone", "e.g. 3105550123"),
    ("Contact", "phone_country_code", "Phone country code", "e.g. +1"),
    ("Links", "linkedin", "LinkedIn URL", "https://www.linkedin.com/in/…"),
    ("Links", "github", "GitHub URL", ""),
    ("Links", "website", "Website / portfolio", ""),
    ("Location", "location", "City, State, Country", 'e.g. "Austin, Texas, United States"'),
    ("Location", "city", "City", ""),
    ("Location", "state", "State", ""),
    ("Location", "country", "Country", "e.g. United States"),
    ("Location", "zip_code", "ZIP / postal code", ""),
    ("Location", "address", "Mailing address", "street, city, state, ZIP"),
    ("Location", "county", "County", ""),
    ("Work", "current_company", "Current / last employer", ""),
    ("Work", "current_title", "Current / last job title", ""),
    ("Work", "years_experience", "Years of experience", "a number, e.g. 8"),
    ("Work", "salary", "Desired salary (annual, USD)", "a number, e.g. 150000"),
    ("Work", "notice_period", "Notice period / start", 'e.g. "2 weeks"'),
    ("Work", "start_date", "Start date", 'e.g. "2 weeks from offer"'),
    ("Work", "licenses", "Licenses / certifications", 'e.g. "None"'),
    ("Eligibility", "authorized_us", "Authorized to work in the US", "Yes / No"),
    ("Eligibility", "sponsorship", "Needs visa sponsorship", "Yes / No"),
    ("Eligibility", "relocate", "Willing to relocate", "Yes / No"),
    ("Eligibility", "citizenship", "Citizenship", "e.g. United States"),
    ("Eligibility", "remote_preference", "Remote preference", "e.g. Remote"),
    ("Education", "school", "School / university", ""),
    ("Education", "degree", "Highest degree", "e.g. Bachelor's"),
    ("Education", "major", "Major / field of study", ""),
    ("Education", "graduation_year", "Graduation year", ""),
    ("Self-ID (optional)", "pronouns", "Pronouns", ""),
    ("Self-ID (optional)", "gender", "Gender", "empty = decline to answer"),
    ("Self-ID (optional)", "race", "Race / ethnicity", "empty = decline to answer"),
    ("Self-ID (optional)", "hispanic_latino", "Hispanic or Latino", "empty = decline to answer"),
    ("Self-ID (optional)", "veteran", "Veteran status", "empty = decline to answer"),
    ("Self-ID (optional)", "disability", "Disability status", "empty = decline to answer"),
    ("Self-ID (optional)", "sexual_orientation", "Sexual orientation", "empty = decline to answer"),
    ("Other", "how_heard", "How did you hear about us", "e.g. LinkedIn"),
    ("Other", "sms_consent", "SMS consent", "Yes / No"),
    ("Other", "resume_file", "Fallback resume PDF", "used only when tailored resumes are off"),
]
KEYS = [k for _, k, _, _ in FIELDS]
DEFAULT_PROFILE = {k: "" for k in KEYS}
# a form is never sent without these
CORE = {"name", "first_name", "last_name", "email", "phone", "resume_file"}

# question types answered with plain text (per bot vocabulary: Ashby / Greenhouse / Wellfound)
TEXT_TYPES = {"String", "Url", "Email", "Phone", "Number", "Location", "LongText", "Password", ""}
YES_NO_TYPES = {"Boolean"}

_NOT_PROFILE = re.compile(r"how did you (first )?hear|referr|refer you|"
                          r"years of experience (with|in|using)|experience with|"
                          r"emergency contact|reference|manager'?s|recruiter|hiring manager", re.I)

# (regex searched in the lower-case title, profile key, types it applies to)
_T, _YN = TEXT_TYPES, YES_NO_TYPES
RULES = [
    (r"linked ?in", "linkedin", _T),
    (r"\bgit ?hub\b", "github", _T),
    (r"portfolio|personal (web)?site|^(your )?(personal )?website( url)?$|^website", "website", _T),
    (r"^preferred last name$", "last_name", _T),
    (r"^preferred first name$", "first_name", _T),
    (r"preferred (first )?(& |and )?(last )?name|preferred full name|nickname", "preferred_name", _T),
    (r"^(your )?(full |legal |complete )*(first (and|&) last )?name$|^name \(first (and|&) last\)$|"
     r"^(full )?legal name$", "name", _T),
    (r"(legal |given )?first name|^given name", "first_name", _T),
    (r"(legal )?(last name|surname|family name)", "last_name", _T),
    (r"e-?mail", "email", _T),
    (r"phone|mobile( number)?$|contact number|cell( number)?$", "phone", _T),
    (r"zip|postal code", "zip_code", _T),
    (r"(mailing|home|street|postal|residential|current) address|^address", "address", _T),
    (r"^(country( of residence)?|which country do you (live|reside|currently live) in)$", "country", _T),
    (r"^state( of residence)?$|which state do you (live|reside) in", "state", _T),
    (r"^city$|^(current )?city of residence$", "city", _T),
    (r"^(current |work |your )?location$|where are you (currently )?(located|based)|"
     r"what (city|location) are you (located|based) in|^current location|^what is your (current )?location",
     "location", _T),
    (r"current (or most recent |/ ?last |or last )?(company|employer)|most recent(ly)? (company|employer|worked)|"
     r"^(current|last) company|where have you most recently worked|^current/last company|"
     r"list your (most recent|current) employer", "current_company", _T),
    (r"current (job )?title|current role|most recent (job )?title", "current_title", _T),
    (r"^(total |overall )?(number of )?years of (professional |relevant |work )?experience$|"
     r"^how many years of (professional |relevant |work )?experience do you have$", "years_experience", _T),
    (r"salary|compensation expectation|expected (pay|compensation|salary)|desired (pay|compensation)|"
     r"compensation (requirement|range|expectation)|pay expectation", "salary", _T),
    (r"notice period|when can you start|earliest start|availability to start", "notice_period",
     {"String", "LongText", ""}),
    (r"authori[sz]ed to work|eligible to work|legally (able|permitted) to work|work authori[sz]ation",
     "authorized_us", _T | _YN),
    (r"sponsorship|sponsor (a|your) visa|require a visa|visa support|"
     r"\b(currently )?(on|hold(ing)?) (a|an|any) ([\w/-]+ ){0,4}visa\b", "sponsorship", _T | _YN),
    (r"relocat", "relocate", _T | _YN),
    (r"^(school|university|college|institution)( name)?$|which (school|university|college) did you", "school", _T),
    (r"^(degree|highest degree|highest level of education)$", "degree", _T),
    (r"^(major|discipline|field of study|area of study)$", "major", _T),
    (r"graduation (year|date)|year of graduation", "graduation_year", _T),
    (r"pronoun", "pronouns", _T),
]
_RULES = [(re.compile(p, re.I), k, types) for p, k, types in RULES]


def clean_title(title) -> str:
    t = re.sub(r"\s+", " ", str(title or "").replace("\xa0", " ")).strip().lower()
    t = re.sub(r"\((mandatory|required|optional)\)", "", t)
    return t.strip().rstrip("?:*.").strip()


# Yes/No questions worded the other way round. A rule finds the TOPIC (work authorization /
# sponsorship); these decide which of the two profile answers the question really asks for.
#   "...the right to work ... WITHOUT sponsorship?" / "confirm you do NOT require sponsorship"
#     -> Yes when you are authorized   = the "authorized_us" answer
_NO_SPONSOR_NEEDED = re.compile(
    r"without (any |the need for |needing |requiring |a need for )?([\w-]+ ){0,3}(visa )?[\w-]*sponsor|"
    r"(do|does|will) not (now or in the future )?(require|need)\b.{0,40}sponsor|"
    r"no (visa )?sponsorship (is )?(required|needed)", re.I)
#   "Is your work authorization through OPT / linked to an H-1B?" / "Are you currently on a visa?"
#     -> Yes when you need a visa      = the "sponsorship" answer
_ON_A_VISA = re.compile(
    r"(is|was) your (work )?authori[sz]ation (to work )?(linked|tied|based|through|via|dependent|contingent|on)|"
    r"student[- ](related )?(work )?(authori[sz]ation|visa)|"
    r"\b(currently )?(on|hold(ing)?) (a|an|any) ([\w/-]+ ){0,4}visa\b|"
    r"\b(work )?authori[sz]ation (is )?(through|via|based on) (an? |the )?(opt|cpt|h-?1|f-?1|tn|ead|visa)", re.I)
# Work authorization / sponsorship for another country than the US: My profile answers the US
# only, so the answer bank / the AI (which knows where you live) decides.
_OTHER_COUNTRY = re.compile(
    r"\b(canada|canadian|united kingdom|\buk\b|britain|england|ireland|germany|netherlands|france|"
    r"spain|portugal|italy|poland|serbia|europe(an)?|\beu\b|india|australia|new zealand|singapore|"
    r"japan|israel|mexico|brazil|argentina|colombia|london|berlin|toronto|vancouver|dublin|"
    r"amsterdam|paris|belgrade|bangalore|sydney)\b", re.I)
_US = re.compile(r"\b(united states|u\.? ?s\.?( ?a\.?)?|america)\b", re.I)


def _yes_no_key(t, key):
    """Turn the topic key into the profile answer that fits how the question is worded."""
    if key not in ("authorized_us", "sponsorship"):
        return key
    if _OTHER_COUNTRY.search(t) and not _US.search(t):
        return None
    if _NO_SPONSOR_NEEDED.search(t):
        return "authorized_us"
    if _ON_A_VISA.search(t):
        return "sponsorship"
    return key


def match(title, qtype="String"):
    """The profile key a question is answered from, or None."""
    t = clean_title(title)
    if not t or _NOT_PROFILE.search(t):
        return None
    qtype = qtype or ""
    both = re.search(r"authori[sz]", t) and re.search(r"sponsor", t)
    for rx, key, types in _RULES:
        if qtype not in types or not rx.search(t):
            continue
        if key in ("authorized_us", "sponsorship"):
            clear = (_NO_SPONSOR_NEEDED.search(t) or _ON_A_VISA.search(t)
                     or (_OTHER_COUNTRY.search(t) and not _US.search(t)))
            if both and not clear:
                return None    # one field asking both, no clear wording: the answer bank decides
            return _yes_no_key(t, key)
        return key
    return None


def value(profile, key):
    """The profile value for `key`, with the obvious fallbacks (first/last/preferred from Full name)."""
    p = profile or {}
    v = str(p.get(key) or "").strip()
    if v:
        return v
    name = str(p.get("name") or "").strip()
    if key == "first_name" and name:
        return name.split(" ", 1)[0]
    if key == "last_name" and " " in name:
        return name.split(" ", 1)[1]
    if key in ("preferred_name", "name"):
        full = name or f"{p.get('first_name') or ''} {p.get('last_name') or ''}".strip()
        return full
    if key == "location":          # built from City / State / Country when the line is empty
        return ", ".join(x for x in (str(p.get(k) or "").strip() for k in ("city", "state", "country")) if x)
    if key == "city" and p.get("location"):
        return str(p["location"]).split(",")[0].strip()
    if key == "salary":
        return str(p.get("desired_salary") or "").strip()     # Wellfound's older key
    return ""


# Chrome extension (extension-v2) personal keys -> the keys used here (for "Import JSON")
_FROM_EXTENSION = {
    "full_name": "name", "address_line1": "address", "zip": "zip_code", "current_location": "location",
    "work_authorized_us": "authorized_us", "needs_sponsorship": "sponsorship",
    "willing_to_relocate": "relocate", "salary_expectation": "salary", "race_ethnicity": "race",
    "veteran_status": "veteran", "disability_status": "disability",
    "licenses_certifications": "licenses", "highest_degree": "degree", "degree_field": "major",
}


def from_extension(personal):
    """Personal info exported by the Chrome extension, with this file's keys (unknown keys and
    the extension's secrets are dropped)."""
    out = {}
    for k, v in (personal or {}).items():
        key = _FROM_EXTENSION.get(k, k)
        if key in DEFAULT_PROFILE and v not in (None, "") and not out.get(key):
            out[key] = str(v)
    return out


def profile_ui(parent, profile, extra=(), skip=(), width=34):
    """A scrollable 'My profile' form. Returns (frame, {key: ttk.Entry}); pack/grid the frame.
    extra: [(key, label, hint, show)] bot-only fields added at the end (e.g. a password)."""
    import tkinter as tk
    from tkinter import ttk

    outer = ttk.Frame(parent)
    canvas = tk.Canvas(outer, highlightthickness=0, borderwidth=0)
    sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
    inner = ttk.Frame(canvas)
    inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
    win = canvas.create_window((0, 0), window=inner, anchor="nw")
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
    canvas.configure(yscrollcommand=sb.set)
    canvas.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")

    def wheel(e):
        canvas.yview_scroll(int(-e.delta / 120), "units")
    inner.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", wheel))
    inner.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))

    entries, row, group = {}, 0, None
    rows = [(g, k, lab, hint, "") for g, k, lab, hint in FIELDS if k not in skip]
    rows += [("This bot", k, lab, hint, show) for k, lab, hint, show in extra]
    for g, key, label, hint, show in rows:
        if g != group:
            group = g
            ttk.Label(inner, text=g, font=("Segoe UI Semibold", 9)).grid(
                row=row, column=0, columnspan=2, sticky="w", pady=(8 if row else 0, 1))
            row += 1
        ttk.Label(inner, text=label).grid(row=row, column=0, sticky="w", pady=2, padx=(6, 0))
        e = ttk.Entry(inner, width=width, show=show)
        e.grid(row=row, column=1, sticky="ew", pady=2, padx=(8, 4))
        e.insert(0, str((profile or {}).get(key) or ""))
        entries[key] = e
        if hint:
            tip = ttk.Label(inner, text=hint, foreground="#777", font=("Segoe UI", 8))
            tip.grid(row=row + 1, column=1, sticky="w", padx=(10, 0))
            row += 1
        row += 1
    inner.columnconfigure(1, weight=1)
    return outer, entries
