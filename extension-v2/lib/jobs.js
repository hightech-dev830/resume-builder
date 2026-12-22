// Job feed. Pulls postings from public job APIs and company job boards, normalizes them to one shape,
// tags each with category / seniority / work mode / ATS platform, de-duplicates and caches them locally.
//
// Sources (keys go in Settings → Jobs; the ones without a key work out of the box):
//   remotive   remotive.com/api           remote tech jobs, no key (they ask for at most a few calls a day: cached 6 h)
//   himalayas  himalayas.app/jobs/api     remote jobs, no key
//   jobicy     jobicy.com/api/v2          remote jobs, no key
//   remoteok   remoteok.com/api           remote jobs, no key
//   arbeitnow  arbeitnow.com/api          EU-leaning jobs, no key
//   adzuna     api.adzuna.com             large US/UK index, free app id + key from developer.adzuna.com
//   jsearch    jsearch (RapidAPI)         Google for Jobs (LinkedIn, Indeed, Glassdoor, company sites); RapidAPI key
//   boards     greenhouse / lever / ashby public job boards of the companies you list: direct ATS links, no key
import { htmlToText, hostOf } from './util.js';
import { findTech } from './ats.js';

export const SOURCES = { manual: 'Manual', remotive: 'Remotive', himalayas: 'Himalayas', jobicy: 'Jobicy', remoteok: 'Remote OK', arbeitnow: 'Arbeitnow', adzuna: 'Adzuna', jsearch: 'JSearch', greenhouse: 'Greenhouse board', lever: 'Lever board', ashby: 'Ashby board', smartrecruiters: 'SmartRecruiters board', workable: 'Workable board', recruitee: 'Recruitee board', bamboohr: 'BambooHR board', breezy: 'Breezy board', personio: 'Personio board', rippling: 'Rippling board', companies: 'Built-in company list', boards: 'Your company boards', page: 'Pages you added', jobright: 'Jobright' };

export const CATEGORIES = [
  ['AI / ML', /\b(machine learning|ml|ai|llm|genai|deep learning|nlp|computer vision|data scien|applied scien|research (engineer|scientist)|mlops)\b/i],
  ['Data', /\b(data (engineer|platform|infrastructure|warehouse)|analytics engineer|etl|big data|bi engineer|database)\b/i],
  ['DevOps / SRE / Cloud', /\b(devops|sre|site reliability|platform engineer|infrastructure|cloud (engineer|architect)|kubernetes|devsecops|release engineer|build engineer)\b/i],
  ['Security', /\b(security|appsec|infosec|penetration|cyber)\b/i],
  ['Mobile', /\b(ios|android|mobile|react native|flutter)\b/i],
  ['QA / Test', /\b(qa|quality|test|sdet|automation engineer)\b/i],
  ['Frontend', /\b(front[- ]?end|frontend|ui engineer|web developer|react developer|angular|vue)\b/i],
  ['Full-stack', /\b(full[- ]?stack|fullstack)\b/i],
  ['Backend', /\b(back[- ]?end|backend|api|server|distributed|java|golang|go engineer|python|node|ruby|\.net|c#|php|scala|rust)\b/i],
  ['Embedded / Systems', /\b(embedded|firmware|systems engineer|kernel|fpga|hardware)\b/i],
  ['Engineering management', /\b(engineering manager|head of engineering|director of engineering|vp engineering|cto)\b/i],
  ['Software engineer', /\b(software|developer|engineer|programmer|swe)\b/i]
];
const TECH_TITLE = /\b(engineer|developer|programmer|architect|sre|devops|scientist|swe|qa|sdet|data|ml|ai|software|tech lead|cto)\b/i;

export const PLATFORMS = [
  ['Greenhouse', /greenhouse\.io/], ['Lever', /lever\.co/], ['Ashby', /ashbyhq\.com/], ['Workday', /myworkdayjobs\.com|workday/],
  ['iCIMS', /icims\.com/], ['SmartRecruiters', /smartrecruiters\.com/], ['Taleo', /taleo\.net/], ['Rippling', /rippling\.com|rippling-ats/],
  ['Workable', /workable\.com/], ['BambooHR', /bamboohr\.com/], ['Jobvite', /jobvite\.com/], ['Breezy', /breezy\.hr/], ['Recruitee', /recruitee\.com/],
  ['JazzHR', /applytojob\.com/], ['Teamtailor', /teamtailor\.com/], ['Personio', /personio\./], ['SuccessFactors', /successfactors|sapsf/],
  ['Oracle Cloud', /oraclecloud\.com/], ['Dover', /dover\.(io|com)/], ['Wellfound', /wellfound\.com|angel\.co/], ['LinkedIn', /linkedin\.com/], ['Indeed', /indeed\.com/]
];

const SENIORITY = [['Intern', /\bintern(ship)?\b/i], ['Junior', /\b(junior|jr\.?|entry|graduate|new grad|associate)\b/i], ['Principal', /\b(principal|distinguished|fellow)\b/i],
  ['Staff', /\bstaff\b/i], ['Lead', /\b(lead|head|manager|director)\b/i], ['Senior', /\b(senior|sr\.?|iii|iv)\b/i], ['Mid', /\b(mid|ii|intermediate)\b/i]];

export const categoryOf = (title) => (CATEGORIES.find(([, re]) => re.test(title)) || ['Other'])[0];
export const seniorityOf = (title, hint = '') => (SENIORITY.find(([, re]) => re.test(`${title} ${hint}`)) || ['Mid'])[0];
export const platformOf = (url) => (PLATFORMS.find(([, re]) => re.test(String(url || ''))) || [''])[0];

// Remote / Hybrid / Onsite. The board's own workplace type (Ashby workplaceType, Lever workplaceType, ...)
// wins over its "remote" flag: Ashby marks Hybrid jobs isRemote=true as well.
export function workMode(text, remoteFlag, workplace = '') {
  const w = String(workplace || '');
  if (/hybrid/i.test(w)) return 'Hybrid';
  if (/on.?site|in.?office|office/i.test(w)) return 'Onsite';
  if (/remote/i.test(w)) return 'Remote';
  const t = String(text || '');
  if (/\bhybrid\b/i.test(t)) return 'Hybrid';
  if (remoteFlag === true) return 'Remote';
  if (/\bhybrid\b/i.test(t)) return 'Hybrid';
  if (/\b(remote|anywhere|work from home|wfh|distributed)\b/i.test(t)) return 'Remote';
  return t ? 'Onsite' : 'Remote';
}

// the description says the job is hybrid / in the office some days ("Hybrid: 3 days a week in the office")
const OFFICE_DAYS = /\bhybrid\s*(role|position|work|schedule|model|setup|arrangement|environment|opportunity|:|\()|\bhybrid\b[^.\n]{0,60}\b(office|on-?site|in[- ]person|days?)\b|\b(\d|one|two|three|four)\s*(\+\s*)?(days?|x)\s*(a|per|\/|each)\s*week\b[^.\n]{0,40}\b(office|on-?site|in[- ]person)|\b(in[- ]office|in the office|on-?site|in[- ]person)\b[^.\n]{0,30}\b(\d|one|two|three|four)\s*(days?|x)\s*(a|per|\/|each)\s*week/i;
const FULLY_REMOTE = /\b(fully|100%|completely|entirely|100 %) remote\b|\bremote[- ]first\b|\bwork from anywhere\b/i;
export const officeInText = (text) => OFFICE_DAYS.test(String(text || '')) && !FULLY_REMOTE.test(String(text || ''));

function jobType(s) {
  const t = String(s || '').toLowerCase().replace(/[_-]/g, ' ');
  if (/intern/.test(t)) return 'Internship';
  if (/part/.test(t)) return 'Part-time';
  if (/contract|temporary|temp|freelance|consult/.test(t)) return /freelance/.test(t) ? 'Freelance' : 'Contract';
  if (/full|permanent|regular/.test(t)) return 'Full-time';
  return '';
}

// "$120k - $150k", "120000-150000 USD" -> { min, max, currency }
function parseSalary(s) {
  const t = String(s || '');
  const cur = /€|eur/i.test(t) ? 'EUR' : /£|gbp/i.test(t) ? 'GBP' : /cad|c\$/i.test(t) ? 'CAD' : /\$|usd/i.test(t) ? 'USD' : '';
  const nums = [...t.matchAll(/(\d{1,3}(?:[,.]\d{3})+|\d+(?:\.\d+)?)\s*(k)?/gi)].map((m) => parseFloat(m[1].replace(/[,.](?=\d{3}\b)/g, '')) * (m[2] ? 1000 : 1)).filter((n) => n >= 10);
  if (!nums.length) return {};
  return { salaryMin: Math.min(...nums), salaryMax: Math.max(...nums), currency: cur };
}

function make(source, o) {
  const title = String(o.title || '').trim();
  const description = htmlToText(o.description || '').slice(0, 12000);
  const applyUrl = o.applyUrl || o.url || '';
  const loc = String(o.location || '').trim();
  return {
    id: `${source}:${o.id || o.url}`,
    source,
    title,
    company: String(o.company || '').trim(),
    location: loc || (o.remote ? 'Remote' : ''),
    workMode: (() => {
      const m = workMode(`${loc} ${o.modeText || ''} ${title}`, o.remote, o.remoteText);
      return m === 'Remote' && officeInText(description) ? 'Hybrid' : m;
    })(),
    type: jobType(o.type) || 'Full-time',
    url: o.url || applyUrl,
    applyUrl,
    description,
    tags: (o.tags || []).map(String).slice(0, 12),
    salaryMin: o.salaryMin || null,
    salaryMax: o.salaryMax || null,
    currency: o.currency || (o.salaryMin ? 'USD' : ''),
    postedAt: o.postedAt ? new Date(o.postedAt).getTime() || Date.now() : Date.now(),
    platform: platformOf(applyUrl) || platformOf(o.url),
    seniority: seniorityOf(title, o.level || ''),
    category: categoryOf(title),
    // technologies named in the posting (for Match % and the skills filter), computed once here
    tech: findTech(`${title}
${description}`).filter((t) => !t.generic).map((t) => t.name)
  };
}

// every request gives up after 25 s, so one slow site never holds up the whole refresh
// "too many requests" (429): wait (as the site asks, else 3 s, 6 s, 12 s) and try again, up to 3 times
async function getJson(url, init = {}, tries = 3) {
  let res;
  try {
    res = await fetch(url, { ...init, signal: AbortSignal.timeout(25000) });
  } catch (err) {
    throw new Error(err.name === 'TimeoutError' ? `${hostOf(url)} did not answer in 25 s` : `${hostOf(url)}: ${err.message}`);
  }
  if (res.status === 429 && tries > 0) {
    const wait = Math.min(30, Number(res.headers.get('retry-after')) || 3 * 2 ** (3 - tries));
    await new Promise((r) => setTimeout(r, wait * 1000));
    return getJson(url, init, tries - 1);
  }
  if (!res.ok) throw new Error(`${hostOf(url)} answered ${res.status}`);
  return res.json();
}

// runs fn over the items, `limit` at a time; returns the results in order
async function pool(items, limit, fn) {
  const out = new Array(items.length);
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const i = next++;
      out[i] = await fn(items[i], i);
    }
  };
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker));
  return out;
}

// cheap checks done before a posting is processed (description text, technologies): too old or,
// with "tech jobs only", not a tech title
const worthIt = (s, title, posted) => {
  if (s.techOnly && !TECH_TITLE.test(String(title || ''))) return false;
  const t = posted ? new Date(typeof posted === 'number' && posted < 1e12 ? posted * 1000 : posted).getTime() : NaN;
  return Number.isNaN(t) || t >= Date.now() - (s.maxAgeDays || 14) * 86400000;
};

// ---------- sources ----------

const fetchers = {
  async remotive() {
    const d = await getJson('https://remotive.com/api/remote-jobs?category=software-dev&limit=300');
    return (d.jobs || []).map((j) => make('remotive', {
      id: j.id, title: j.title, company: j.company_name, url: j.url, description: j.description, tags: j.tags, type: j.job_type,
      location: j.candidate_required_location, remote: true, postedAt: j.publication_date, ...parseSalary(j.salary)
    }));
  },

  async himalayas(s) {
    const pages = await pool([0, 20, 40, 60, 80, 100, 120, 140, 160, 180], 4, (offset) =>
      getJson(`https://himalayas.app/jobs/api?limit=20&offset=${offset}`).then((d) => d.jobs || [], () => []));
    const out = [];
    for (const jobs of pages) {
      out.push(...jobs.filter((j) => worthIt(s, j.title, j.pubDate)).map((j) => make('himalayas', {
        id: j.guid || j.applicationLink, title: j.title, company: j.companyName, url: j.applicationLink || j.guid, description: j.description || j.excerpt,
        tags: [...(j.categories || []), ...(j.parentCategories || [])], type: j.employmentType, location: (j.locationRestrictions || []).join(', ') || 'Remote',
        remote: true, postedAt: j.pubDate ? j.pubDate * 1000 : null, level: (j.seniority || []).join(' '),
        salaryMin: j.minSalary || null, salaryMax: j.maxSalary || null, currency: j.currency || j.salaryCurrency || ''
      })));
    }
    return out;
  },

  async jobicy() {
    const d = await getJson('https://jobicy.com/api/v2/remote-jobs?count=100&industry=engineering');
    const d2 = await getJson('https://jobicy.com/api/v2/remote-jobs?count=100&industry=dev').catch(() => ({ jobs: [] }));
    return [...(d.jobs || []), ...(d2.jobs || [])].map((j) => make('jobicy', {
      id: j.id, title: j.jobTitle, company: j.companyName, url: j.url, description: j.jobDescription || j.jobExcerpt, tags: [].concat(j.jobIndustry || []),
      type: [].concat(j.jobType || []).join(' '), location: j.jobGeo, remote: true, postedAt: j.pubDate, level: j.jobLevel,
      salaryMin: j.annualSalaryMin || null, salaryMax: j.annualSalaryMax || null, currency: j.salaryCurrency || ''
    }));
  },

  async remoteok() {
    const d = await getJson('https://remoteok.com/api');
    return (Array.isArray(d) ? d : []).filter((j) => j && j.id && j.position).map((j) => make('remoteok', {
      id: j.id, title: j.position, company: j.company, url: j.url, applyUrl: j.apply_url || j.url, description: j.description, tags: j.tags,
      location: j.location || 'Remote', remote: true, postedAt: j.date, salaryMin: j.salary_min || null, salaryMax: j.salary_max || null, currency: j.salary_min ? 'USD' : ''
    }));
  },

  async arbeitnow() {
    const out = [];
    for (let page = 1; page <= 3; page++) {
      const d = await getJson(`https://www.arbeitnow.com/api/job-board-api?page=${page}`);
      out.push(...(d.data || []).map((j) => make('arbeitnow', {
        id: j.slug, title: j.title, company: j.company_name, url: j.url, description: j.description, tags: j.tags, type: (j.job_types || []).join(' '),
        location: j.location, remote: !!j.remote, postedAt: j.created_at ? j.created_at * 1000 : null
      })));
    }
    return out;
  },

  async adzuna(s) {
    if (!s.adzunaId || !s.adzunaKey) return [];
    const out = [];
    for (let page = 1; page <= 4; page++) {
      const q = new URLSearchParams({ app_id: s.adzunaId, app_key: s.adzunaKey, results_per_page: '50', what: s.query || 'software engineer', max_days_old: String(s.maxAgeDays || 14), sort_by: 'date' });
      const d = await getJson(`https://api.adzuna.com/v1/api/jobs/${s.adzunaCountry || 'us'}/search/${page}?${q}`);
      out.push(...(d.results || []).map((j) => make('adzuna', {
        id: j.id, title: j.title, company: j.company?.display_name, url: j.redirect_url, description: j.description, type: `${j.contract_time || ''} ${j.contract_type || ''}`,
        location: j.location?.display_name, modeText: j.title + ' ' + j.description, postedAt: j.created,
        salaryMin: j.salary_min || null, salaryMax: j.salary_max || null, currency: j.salary_min ? (s.adzunaCountry === 'gb' ? 'GBP' : 'USD') : ''
      })));
      if ((d.results || []).length < 50) break;
    }
    return out;
  },

  async jsearch(s) {
    if (!s.jsearchKey) return [];
    const q = new URLSearchParams({ query: `${s.query || 'software engineer'} remote in USA`, page: '1', num_pages: '5', date_posted: s.maxAgeDays <= 3 ? '3days' : 'week' });
    const d = await getJson(`https://jsearch.p.rapidapi.com/search?${q}`, { headers: { 'X-RapidAPI-Key': s.jsearchKey, 'X-RapidAPI-Host': 'jsearch.p.rapidapi.com' } });
    return (d.data || []).map((j) => make('jsearch', {
      id: j.job_id, title: j.job_title, company: j.employer_name,
      url: [j.job_apply_link, ...(j.apply_options || []).map((o) => o.apply_link)].find((u) => u && !BLOCKED_SITES.test(u)) || j.job_apply_link, description: j.job_description, type: j.job_employment_type,
      location: [j.job_city, j.job_state, j.job_country].filter(Boolean).join(', '), remote: !!j.job_is_remote,
      postedAt: j.job_posted_at_timestamp ? j.job_posted_at_timestamp * 1000 : j.job_posted_at_datetime_utc,
      tags: [j.job_publisher].filter(Boolean), salaryMin: j.job_min_salary || null, salaryMax: j.job_max_salary || null, currency: j.job_salary_currency || ''
    }));
  },

  // your own company boards (Settings → Jobs: one "platform:slug" per line)
  async boards(s, note) {
    const list = parseBoards(s.boards);
    return fetchBoards(list, s, note);
  },

  // the built-in company list (data/companies.json: the Python bots' Greenhouse / Ashby lists and the
  // job boards linked in Hacker News "Who is hiring?") plus the boards found in earlier fetches
  async companies(s, note) {
    const known = new Set(parseBoards(s.boards).map(([k, slug]) => `${k}:${slug}`));
    const list = [];
    const addAll = (kind, slugs) => {
      for (const slug of slugs || []) {
        const key = `${kind}:${slug}`;
        if (!known.has(key) && BOARD_KINDS[kind]) {
          known.add(key);
          list.push([kind, slug]);
        }
      }
    };
    const builtIn = await builtInCompanies();
    for (const kind of Object.keys(BOARD_KINDS)) addAll(kind, builtIn[kind]);
    const found = await discoveredBoards();
    for (const kind of Object.keys(BOARD_KINDS)) addAll(kind, found[kind]);
    return fetchBoards(list, s, note);
  }
};

// ---------- company job boards (public job lists of each application system) ----------

// "greenhouse:stripe", "lever:spotify", "stripe" (= greenhouse) -> [kind, slug]
function parseBoards(text) {
  return String(text || '').split(/[\n,]+/).map((x) => x.trim()).filter(Boolean).map((entry) => {
    const [kind, slug] = entry.includes(':') ? entry.split(':') : ['greenhouse', entry];
    return [kind.trim().toLowerCase(), slug.trim()];
  }).filter(([kind, slug]) => slug && BOARD_KINDS[kind]);
}

// a job worth keeping before its description is fetched: recent, a tech title (with "tech jobs only"),
// remote (the Jobs page shows remote jobs), and not on LinkedIn / Indeed / iCIMS
const keepBoardJob = (s, o) => worthIt(s, o.title, o.postedAt) && workMode(`${o.location || ''} ${o.title || ''}`, o.remote, o.remoteText) === 'Remote'
  && !BLOCKED_SITES.test(String(o.url || '')) && !BLOCKED_SITES.test(String(o.applyUrl || ''));

// each platform: list(slug) -> raw postings in make()'s shape; detail(slug, o) -> the full description (optional)
const BOARD_KINDS = {
  greenhouse: {
    // the list without descriptions (fast), then each kept job's own page
    async list(slug) {
      const d = await getJson(`https://boards-api.greenhouse.io/v1/boards/${slug}/jobs`);
      return (d.jobs || []).map((j) => ({ id: j.id, title: j.title, company: j.company_name || titleCase(slug), url: j.absolute_url,
        location: j.location?.name, postedAt: j.first_published || j.updated_at, tags: (j.departments || []).map((x) => x.name) }));
    },
    async detail(slug, o) {
      const d = await getJson(`https://boards-api.greenhouse.io/v1/boards/${slug}/jobs/${o.id}`);
      return { description: d.content || '' };
    }
  },
  lever: {
    async list(slug) {
      const d = await getJson(`https://api.lever.co/v0/postings/${slug}?mode=json`);
      return (Array.isArray(d) ? d : []).map((j) => ({ id: j.id, title: j.text, company: titleCase(slug), url: j.hostedUrl, applyUrl: j.applyUrl,
        description: [j.descriptionPlain || j.description, ...(j.lists || []).map((l) => `${l.text}\n${l.content}`), j.additionalPlain || ''].join('\n'),
        location: j.categories?.location, type: j.categories?.commitment, remote: j.workplaceType === 'remote' || undefined,
        remoteText: j.workplaceType, postedAt: j.createdAt, tags: [j.categories?.team].filter(Boolean),
        salaryMin: j.salaryRange?.min || null, salaryMax: j.salaryRange?.max || null, currency: j.salaryRange?.currency || '' }));
    }
  },
  ashby: {
    async list(slug) {
      const d = await getJson(`https://api.ashbyhq.com/posting-api/job-board/${slug}?includeCompensation=true`);
      return (d.jobs || []).map((j) => ({ id: j.id, title: j.title, company: titleCase(slug), url: j.jobUrl, applyUrl: j.applyUrl,
        description: j.descriptionHtml || j.descriptionPlain, location: j.location, type: j.employmentType, remote: j.isRemote || undefined,
        remoteText: j.workplaceType, postedAt: j.publishedAt, tags: [j.department, j.team].filter(Boolean), ...ashbyPay(j.compensation) }));
    }
  },
  smartrecruiters: {
    async list(slug) {
      const out = [];
      for (let offset = 0; offset < 1000; offset += 100) {
        const d = await getJson(`https://api.smartrecruiters.com/v1/companies/${slug}/postings?limit=100&offset=${offset}`);
        out.push(...(d.content || []).map((j) => ({ id: j.id, title: j.name, company: j.company?.name || titleCase(slug),
          url: `https://jobs.smartrecruiters.com/${slug}/${j.id}`, location: j.location?.fullLocation || [j.location?.city, j.location?.country].filter(Boolean).join(', '),
          remote: j.location?.remote || undefined, remoteText: j.location?.hybrid ? 'hybrid' : '', type: j.typeOfEmployment?.label, postedAt: j.releasedDate,
          level: j.experienceLevel?.label || '', tags: [j.department?.label, j.function?.label].filter(Boolean) })));
        if ((d.content || []).length < 100 || offset + 100 >= (d.totalFound || 0)) break;
      }
      return out;
    },
    async detail(slug, o) {
      const d = await getJson(`https://api.smartrecruiters.com/v1/companies/${slug}/postings/${o.id}`);
      const sec = d.jobAd?.sections || {};
      return { description: [sec.jobDescription?.text, sec.qualifications?.text, sec.additionalInformation?.text].filter(Boolean).join('\n'), url: d.postingUrl || o.url, applyUrl: d.applyUrl || '' };
    }
  },
  workable: {
    async list(slug) {
      const d = await getJson(`https://apply.workable.com/api/v1/widget/accounts/${slug}?details=true`);
      return (d.jobs || []).map((j) => ({ id: j.shortcode, title: j.title, company: d.name || titleCase(slug), url: j.url || j.shortlink, applyUrl: j.application_url,
        description: j.description, location: [j.city, j.state, j.country].filter(Boolean).join(', '), remote: j.telecommuting || undefined,
        type: j.employment_type, postedAt: j.published_on || j.created_at, tags: [j.department, j.function].filter(Boolean) }));
    }
  },
  recruitee: {
    async list(slug) {
      const d = await getJson(`https://${slug}.recruitee.com/api/offers/`);
      return (d.offers || []).map((j) => ({ id: j.id, title: j.title, company: j.company_name || titleCase(slug), url: j.careers_url, applyUrl: j.careers_apply_url,
        description: `${j.description || ''}\n${j.requirements || ''}`, location: j.location || [j.city, j.country].filter(Boolean).join(', '),
        remote: j.remote || undefined, remoteText: j.hybrid ? 'hybrid' : '', postedAt: j.published_at || j.created_at, tags: [j.department].filter(Boolean),
        salaryMin: j.salary?.min ? Number(j.salary.min) : null, salaryMax: j.salary?.max ? Number(j.salary.max) : null, currency: j.salary?.currency || '' }));
    }
  },
  bamboohr: {
    async list(slug) {
      const d = await getJson(`https://${slug}.bamboohr.com/careers/list`);
      return (d.result || []).map((j) => ({ id: j.id, title: j.jobOpeningName, company: titleCase(slug), url: `https://${slug}.bamboohr.com/careers/${j.id}`,
        location: [j.location?.city, j.location?.state, j.atsLocation?.country].filter(Boolean).join(', '), remote: j.isRemote === true || undefined,
        type: j.employmentStatusLabel, tags: [j.departmentLabel].filter(Boolean) }));
    },
    async detail(slug, o) {
      const d = await getJson(`https://${slug}.bamboohr.com/careers/${o.id}/detail`);
      const j = d.result?.jobOpening || {};
      return { description: j.description || '', postedAt: j.datePosted || null };
    }
  },
  breezy: {
    async list(slug) {
      const d = await getJson(`https://${slug}.breezy.hr/json`);
      return (Array.isArray(d) ? d : []).map((j) => ({ id: j.id || j.friendly_id, title: j.name, company: j.company?.name || titleCase(slug), url: j.url,
        location: j.location?.name || '', remote: j.location?.is_remote || undefined, type: j.type?.name, postedAt: j.published_date, tags: [j.department].filter(Boolean) }));
    }
  },
  personio: {
    // an XML feed; read with regular expressions (no XML parser in the background worker)
    async list(slug) {
      const res = await fetch(`https://${slug}.jobs.personio.de/xml`, { signal: AbortSignal.timeout(25000) });
      if (!res.ok) throw new Error(`personio answered ${res.status}`);
      const xml = await res.text();
      const tag = (s, t) => (new RegExp(`<${t}>(?:<!\\[CDATA\\[)?([\\s\\S]*?)(?:\\]\\]>)?</${t}>`).exec(s) || [])[1] || '';
      return [...xml.matchAll(/<position>([\s\S]*?)<\/position>/g)].map(([, p]) => {
        const id = tag(p, 'id');
        return { id, title: tag(p, 'name'), company: tag(p, 'subcompany') || titleCase(slug), url: `https://${slug}.jobs.personio.de/job/${id}`,
          location: tag(p, 'office'), type: tag(p, 'schedule'), postedAt: tag(p, 'createdAt'), description: [...p.matchAll(/<value>(?:<!\[CDATA\[)?([\s\S]*?)(?:\]\]>)?<\/value>/g)].map((m) => m[1]).join('\n') };
      });
    }
  },
  rippling: {
    async list(slug) {
      const d = await getJson(`https://api.rippling.com/platform/api/ats/v1/board/${slug}/jobs`);
      return (Array.isArray(d) ? d : []).map((j) => ({ id: j.uuid, title: j.name, company: titleCase(slug), url: j.url,
        location: j.workLocation?.label || '', tags: [j.department?.label].filter(Boolean) }));
    }
  }
};

// reads many boards, 10 at a time; `note(text)` tells the progress
async function fetchBoards(list, s, note = () => {}) {
  const out = [];
  const errors = [];
  let done = 0;
  await pool(list, 10, async ([kind, slug]) => {
    const k = BOARD_KINDS[kind];
    try {
      const kept = (await k.list(slug)).filter((o) => keepBoardJob(s, o));
      if (k.detail) {
        await pool(kept, 4, async (o) => {
          try {
            Object.assign(o, Object.fromEntries(Object.entries(await k.detail(slug, o)).filter(([, v]) => v)));
          } catch { /* keep the posting without its description */ }
        });
      }
      // the full description can still say hybrid / office days: those are dropped too
      out.push(...kept.filter((o) => worthIt(s, o.title, o.postedAt)).map((o) => make(kind, o)).filter((j) => j.workMode === 'Remote'));
    } catch (err) {
      // a company that left the platform / renamed its board is normal in a long list: only count those
      if (!/answered 404/.test(err.message)) errors.push(`${kind}:${slug}: ${err.message}`);
    }
    done++;
    if (done % 25 === 0 || done === list.length) note(`${done.toLocaleString()}/${list.length.toLocaleString()} boards`);
  });
  out.errors = errors.slice(0, 50);
  if (errors.length > 50) out.errors.push(`… and ${errors.length - 50} more`);
  return out;
}

let builtInCache = null;
async function builtInCompanies() {
  if (builtInCache) return builtInCache;
  try {
    builtInCache = await (await fetch(chrome.runtime.getURL('data/companies.json'))).json();
  } catch {
    builtInCache = {};
  }
  return builtInCache;
}

// job-board links -> [platform, company slug] (the same patterns as tools/gen_companies.mjs)
const BOARD_LINKS = [
  ['greenhouse', /(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io\/(?:embed\/job_board\?for=)?([a-z0-9_-]+)/gi],
  ['lever', /jobs\.(?:eu\.)?lever\.co\/([a-z0-9_.-]+)/gi],
  ['ashby', /jobs\.ashbyhq\.com\/([a-z0-9_.-]+)/gi],
  ['smartrecruiters', /(?:jobs|careers)\.smartrecruiters\.com\/([a-z0-9_-]+)/gi],
  ['workable', /apply\.workable\.com\/([a-z0-9_-]+)/gi],
  ['recruitee', /([a-z0-9-]+)\.recruitee\.com/gi],
  ['bamboohr', /([a-z0-9-]+)\.bamboohr\.com/gi],
  ['breezy', /([a-z0-9-]+)\.breezy\.hr/gi],
  ['personio', /([a-z0-9-]+)\.jobs\.personio\.(?:de|com)/gi],
  ['rippling', /ats\.rippling\.com\/([a-z0-9_-]+)/gi]
];
const NOT_SLUG = new Set(['embed', 'j', 'api', 'www', 'jobs', 'careers', 'app', 'static', 'assets', 'cdn', 'help', 'support']);

/** company boards linked in a text: { platform: [slug, …] } */
export function boardsIn(text) {
  const out = {};
  for (const [kind, re] of BOARD_LINKS) {
    for (const m of String(text || '').matchAll(re)) {
      const slug = m[1].toLowerCase().replace(/[.,)]+$/, '');
      if (slug && !NOT_SLUG.has(slug) && slug.length < 60) (out[kind] ||= new Set()).add(slug);
    }
  }
  return Object.fromEntries(Object.entries(out).map(([k, v]) => [k, [...v]]));
}

async function discoveredBoards() {
  const { discoveredBoards: d } = await chrome.storage.local.get('discoveredBoards').catch(() => ({}));
  return d || {};
}

// new company boards, remembered for the next fetches: the links in the fetched jobs, and the newest
// Hacker News "Who is hiring?" thread
async function discoverBoards(jobs) {
  const found = await discoveredBoards();
  const add = (map) => {
    for (const [kind, slugs] of Object.entries(map)) found[kind] = [...new Set([...(found[kind] || []), ...slugs])].slice(-3000);
  };
  for (const j of jobs) add(boardsIn(`${j.url} ${j.applyUrl} ${j.description}`));
  try {
    const hits = (await getJson('https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=5')).hits || [];
    const story = hits.find((h) => /who is hiring/i.test(h.title));
    if (story) {
      const item = await getJson(`https://hn.algolia.com/api/v1/items/${story.objectID}`);
      add(boardsIn((item.children || []).map((c) => c.text || '').join('\n').replace(/&#x2F;/g, '/').replace(/&amp;/g, '&')));
    }
  } catch { /* Hacker News is only a bonus */ }
  await chrome.storage.local.set({ discoveredBoards: found }).catch(() => {});
}

const titleCase = (s) => String(s).replace(/[-_]+/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
function ashbyPay(c) {
  const comp = c?.summaryComponents?.find((x) => x.compensationType === 'Salary') || c?.compensationTiers?.[0]?.components?.find((x) => x.compensationType === 'Salary');
  return comp ? { salaryMin: comp.minValue || null, salaryMax: comp.maxValue || null, currency: comp.currencyCode || '' } : {};
}

// Job sites whose postings are never listed: LinkedIn, Indeed and iCIMS (by the posting's or the apply link)
export const BLOCKED_SITES = /(^|[/.])(linkedin\.com|indeed\.com|icims\.com)([/:?#]|$)/i;
export const isBlocked = (j) => BLOCKED_SITES.test(String(j.applyUrl || '')) || BLOCKED_SITES.test(String(j.url || ''))
  || /^(LinkedIn|Indeed|iCIMS)$/.test(j.platform || '');

// the same job posted twice: same company + title (ignoring "Inc", "(Remote)", "(f/m/d)", punctuation), or the
// same apply link
const norm = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
const companyKey = (c) => norm(c).replace(/\b(inc|incorporated|llc|ltd|limited|corp|corporation|co|company|gmbh|plc|sa|ag|bv|pte|pvt|the)\b/g, ' ').replace(/\s+/g, ' ').trim();
const titleKey = (t) => norm(String(t || '').replace(/\([^)]*\)|\[[^\]]*\]/g, ' '));
const MAX_JOBS = 15000; // kept in the local job list

const dedupeKey = (j) => `${companyKey(j.company)} | ${titleKey(j.title)}`;
const linkKey = (j) => {
  try {
    const u = new URL(j.applyUrl || j.url);
    const path = u.pathname.replace(/\/(apply|application)\/?$/i, '').replace(/\/+$/, '');
    // only a link to one job (an id in it, or a deep path), never a general careers page
    if (!/\d/.test(path) && path.split('/').filter(Boolean).length < 3) return '';
    return (u.hostname.replace(/^www\./, '') + path).toLowerCase();
  } catch {
    return '';
  }
};

// keeps the first job of each group of duplicates (list it best-first)
export function uniqueJobs(list) {
  const keys = new Set();
  return list.filter((j) => {
    const ks = [dedupeKey(j), linkKey(j)].filter((k) => k && k !== ' | ');
    if (ks.some((k) => keys.has(k))) return false;
    ks.forEach((k) => keys.add(k));
    return true;
  });
}

// Fetches every enabled source; returns { jobs, report } where report lists counts and errors per source.
export async function fetchAll(settings, onProgress = () => {}) {
  const s = settings.jobs;
  const report = [];
  const all = [];
  // every source at the same time; the progress line says which are still running
  const names = Object.entries(s.sources).filter(([name, on]) => on && fetchers[name]).map(([name]) => name);
  const running = new Set(names);
  const notes = {};
  const label = (n) => `${n === 'boards' ? 'your boards' : n === 'companies' ? 'company list' : SOURCES[n] || n}${notes[n] ? ` (${notes[n]})` : ''}`;
  const tell = () => onProgress(running.size ? `Fetching ${names.length - running.size}/${names.length} done · waiting for ${[...running].map(label).join(', ')}…` : 'Sorting the jobs…');
  tell();
  await Promise.all(names.map(async (name) => {
    try {
      const jobs = await fetchers[name](s, (text) => {
        notes[name] = text;
        tell();
      });
      all.push(...jobs);
      report.push({ source: name, count: jobs.length, errors: jobs.errors || [] });
    } catch (err) {
      report.push({ source: name, count: 0, errors: [err.message] });
    }
    running.delete(name);
    tell();
  }));
  const cutoff = Date.now() - (s.maxAgeDays || 14) * 86400000;
  const kept = all.filter((j) => j.title && j.url && !isBlocked(j) && j.postedAt >= cutoff && !(s.techOnly && !TECH_TITLE.test(j.title)));
  // of duplicates keep the copy with a direct ATS link, else the newest
  const best = kept.sort((a, b) => (!!b.platform - !!a.platform) || b.postedAt - a.postedAt);
  await discoverBoards(kept).catch(() => {}); // more companies for the next fetch
  return { jobs: uniqueJobs(best).sort((a, b) => b.postedAt - a.postedAt).slice(0, MAX_JOBS), report };
}

// ---------- cache ----------

const CACHE_V = 2;
export async function getCache() {
  const { jobs } = await chrome.storage.local.get('jobs');
  if (!jobs) return { fetchedAt: 0, items: [], report: [] };
  // a list saved before the blocked sites / stricter duplicate check: clean it now. Lists from before
  // CACHE_V took Ashby's Hybrid jobs for remote ones: their company-board jobs are dropped (the next
  // fetch brings back the remote ones), and any job whose text says hybrid / office days is marked Hybrid
  const old = (jobs.v || 1) < CACHE_V;
  const items = (jobs.items || []).filter((j) => !isBlocked(j) && !(old && BOARD_KINDS[j.source]))
    .map((j) => (j.workMode === 'Remote' && officeInText(j.description) ? { ...j, workMode: 'Hybrid' } : j));
  return { ...jobs, items: uniqueJobs(items) };
}

export async function refresh(settings, onProgress) {
  const prev = await getCache();
  const { jobs, report } = await fetchAll(settings, onProgress);
  // keep earlier postings that are still in the time window (sources only return their newest page)
  const cutoff = Date.now() - (settings.jobs.maxAgeDays || 14) * 86400000;
  const byId = new Map(prev.items.filter((j) => j.postedAt >= cutoff).map((j) => [j.id, j]));
  for (const j of jobs) byId.set(j.id, j);
  const items = uniqueJobs([...byId.values()].filter((j) => !isBlocked(j)).sort((a, b) => b.postedAt - a.postedAt)).slice(0, MAX_JOBS);
  const cache = { v: CACHE_V, fetchedAt: Date.now(), items, report };
  await chrome.storage.local.set({ jobs: cache });
  return cache;
}

// viewed / flagged marks
// skipped: jobs you do not want to see again in the job boards (Browse Jobs and Jobright Jobs)
export async function getMarks() {
  const { jobMarks } = await chrome.storage.local.get('jobMarks');
  return { viewed: {}, flagged: {}, skipped: {}, ...(jobMarks || {}) };
}
export async function mark(kind, id, on = true) {
  const m = await getMarks();
  if (on) m[kind][id] = Date.now();
  else delete m[kind][id];
  await chrome.storage.local.set({ jobMarks: m });
  return m;
}

// ---------- country of a job (from its location text) ----------

const US_STATES = 'alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|west virginia|wisconsin|wyoming|district of columbia|san francisco|seattle|boston|chicago|austin|denver|atlanta|los angeles|nyc|bay area|silicon valley|miami|dallas|houston|portland|phoenix|san diego|san jose';
const US_CODES = 'AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC';
// [country, case-insensitive pattern, optional case-sensitive pattern (codes)]
const COUNTRY_RULES = [
  ['United States', new RegExp(`\\b(united states|u\\.s\\.a?\\.?|america|${US_STATES})\\b`, 'i'), new RegExp(`\\b(USA?|US-[A-Z]{2})\\b|,\\s*(${US_CODES})\\b`)],
  ['Canada', /\b(canada|toronto|vancouver|montreal|ontario|quebec|british columbia|alberta|calgary|ottawa)\b/i],
  ['United Kingdom', /\b(united kingdom|england|scotland|wales|london|manchester|edinburgh|great britain|britain)\b/i, /\bUK\b/],
  ['Ireland', /\b(ireland|dublin)\b/i], ['Germany', /\b(germany|deutschland|berlin|munich|münchen|hamburg|frankfurt)\b/i],
  ['France', /\b(france|paris)\b/i], ['Netherlands', /\b(netherlands|amsterdam|rotterdam)\b/i], ['Spain', /\b(spain|madrid|barcelona)\b/i],
  ['Portugal', /\b(portugal|lisbon|porto)\b/i], ['Italy', /\b(italy|milan|rome)\b/i], ['Poland', /\b(poland|warsaw|krakow|kraków|wroclaw)\b/i],
  ['Sweden', /\b(sweden|stockholm)\b/i], ['Norway', /\b(norway|oslo)\b/i], ['Denmark', /\b(denmark|copenhagen)\b/i], ['Finland', /\b(finland|helsinki)\b/i],
  ['Switzerland', /\b(switzerland|zurich|zürich|geneva)\b/i], ['Austria', /\b(austria|vienna)\b/i], ['Belgium', /\b(belgium|brussels)\b/i],
  ['Czechia', /\b(czech|czechia|prague)\b/i], ['Romania', /\b(romania|bucharest)\b/i], ['Ukraine', /\b(ukraine|kyiv|kiev)\b/i],
  ['Greece', /\b(greece|athens)\b/i], ['Hungary', /\b(hungary|budapest)\b/i], ['Bulgaria', /\b(bulgaria|sofia)\b/i], ['Serbia', /\b(serbia|belgrade)\b/i],
  ['Croatia', /\b(croatia|zagreb)\b/i], ['Estonia', /\b(estonia|tallinn)\b/i], ['Lithuania', /\b(lithuania|vilnius)\b/i], ['Latvia', /\b(latvia|riga)\b/i],
  ['Turkey', /\b(turkey|türkiye|istanbul)\b/i], ['Israel', /\b(israel|tel aviv)\b/i], ['United Arab Emirates', /\b(united arab emirates|uae|dubai|abu dhabi)\b/i],
  ['Saudi Arabia', /\b(saudi arabia|riyadh)\b/i], ['India', /\b(india|bangalore|bengaluru|hyderabad|pune|mumbai|delhi|chennai|gurgaon|noida)\b/i],
  ['Pakistan', /\b(pakistan|karachi|lahore)\b/i], ['Singapore', /\bsingapore\b/i], ['Malaysia', /\b(malaysia|kuala lumpur)\b/i],
  ['Indonesia', /\b(indonesia|jakarta)\b/i], ['Philippines', /\b(philippines|manila)\b/i], ['Vietnam', /\b(vietnam|viet nam|ho chi minh|hanoi)\b/i],
  ['Thailand', /\b(thailand|bangkok)\b/i], ['Taiwan', /\b(taiwan|taipei)\b/i], ['Hong Kong', /\bhong kong\b/i], ['China', /\b(china|shanghai|beijing|shenzhen)\b/i],
  ['Japan', /\b(japan|tokyo)\b/i], ['South Korea', /\b(south korea|korea|seoul)\b/i], ['Australia', /\b(australia|sydney|melbourne|brisbane|perth)\b/i],
  ['New Zealand', /\b(new zealand|auckland|wellington)\b/i], ['Brazil', /\b(brazil|brasil|são paulo|sao paulo)\b/i], ['Mexico', /\b(mexico|méxico|guadalajara)\b/i],
  ['Argentina', /\b(argentina|buenos aires)\b/i], ['Colombia', /\b(colombia|bogota|bogotá|medellin)\b/i], ['Chile', /\b(chile|santiago)\b/i],
  ['Peru', /\b(peru|lima)\b/i], ['Costa Rica', /\bcosta rica\b/i], ['South Africa', /\b(south africa|cape town|johannesburg)\b/i],
  ['Nigeria', /\b(nigeria|lagos)\b/i], ['Kenya', /\b(kenya|nairobi)\b/i], ['Egypt', /\b(egypt|cairo)\b/i]
];
// regions some job sites use instead of a country
const REGION_RULES = [['Europe', /\b(europe|emea|eu)\b/i], ['Latin America', /\b(latam|latin america|south america)\b/i], ['Asia', /\b(asia|apac)\b/i], ['Anywhere', /\b(worldwide|anywhere|global|world)\b/i]];

const countryMemo = new Map();
/** countries named in a job's location ('Anywhere', a region, or 'Not stated' when none) */
export function countriesOf(location) {
  const loc = String(location || '');
  let out = countryMemo.get(loc);
  if (out) return out;
  out = COUNTRY_RULES.filter(([, re, codes]) => re.test(loc) || (codes && codes.test(loc))).map(([c]) => c);
  if (!out.length) out = REGION_RULES.filter(([, re]) => re.test(loc)).map(([c]) => c);
  if (!out.length) out = [/\bremote\b/i.test(loc) ? 'Anywhere' : 'Not stated'];
  if (countryMemo.size > 20000) countryMemo.clear();
  countryMemo.set(loc, out);
  return out;
}

// ---------- "Add jobs from this page" ----------
// The jobs on the page YOU have open (a Jobright list, a Workday search, a company careers page, one
// posting): read from that tab only when you press the button, never crawled in the background.
// Their job-board links also go into the discovered boards, so those companies are fetched from then on.

// a link that is one job posting
const JOB_LINK = /myworkdayjobs\.com\/.*\/job\/|jobright\.ai\/jobs\/info\/|greenhouse\.io\/.*\/jobs\/\d+|[?&]gh_jid=\d+|jobs\.(eu\.)?lever\.co\/[^/]+\/[0-9a-f-]{20,}|jobs\.ashbyhq\.com\/[^/]+\/[0-9a-f-]{20,}|smartrecruiters\.com\/[^/]+\/\d{6,}|apply\.workable\.com\/[^/]+\/j\/|\.recruitee\.com\/o\/|\.bamboohr\.com\/careers\/\d+|\.breezy\.hr\/p\/|\.jobs\.personio\.[a-z]+\/job\/\d+|ats\.rippling\.com\/[^/]+\/jobs\/|jobvite\.com\/[^/]+\/job\/|taleo\.net\/.*(jobdetail|requisition)|\/(jobs?|careers?|positions?|openings?|vacanc\w*|requisitions?)\/[^?#]*?([0-9]{4,}|[0-9a-f]{8}-[0-9a-f]{4})/i;
export const isJobLink = (url) => JOB_LINK.test(String(url || '')) && !BLOCKED_SITES.test(String(url || ''));

// runs inside the tab: every job link with the text of its card
function readJobLinks() {
  const clean = (t) => String(t || '').replace(/\s+/g, ' ').trim();
  const out = [];
  const seen = new Set();
  for (const a of document.querySelectorAll('a[href]')) {
    const href = a.href.split('#')[0];
    if (!/^https?:/.test(href) || seen.has(href)) continue;
    let card = a;
    for (let i = 0; i < 6 && card.parentElement; i++) {
      const up = card.parentElement;
      if (clean(up.innerText).length > 700 || up.querySelectorAll('a[href]').length > 8) break;
      card = up;
    }
    const pick = (sel) => clean(card.querySelector(sel)?.innerText).slice(0, 140);
    const own = clean(a.innerText);
    out.push({
      href,
      title: own.length >= 6 && own.length <= 140 ? own : pick('h1, h2, h3, h4, [class*="title" i]'),
      company: pick('[class*="company" i], [data-automation-id*="company" i]'),
      location: pick('[class*="location" i], [data-automation-id*="location" i]'),
      text: clean(card.innerText).slice(0, 700)
    });
    seen.add(href);
  }
  const h1 = clean(document.querySelector('h1')?.innerText);
  return { url: location.href, title: document.title, h1, links: out, body: clean(document.body?.innerText).slice(0, 12000) };
}

const companyFromUrl = (url) => {
  try {
    const u = new URL(url);
    const wd = /^([a-z0-9-]+)\.wd\d+\.myworkdayjobs\.com$/i.exec(u.hostname);
    if (wd) return titleCase(wd[1]);
    const first = u.pathname.split('/').filter(Boolean)[0] || '';
    if (/(lever\.co|ashbyhq\.com|greenhouse\.io|smartrecruiters\.com|workable\.com|rippling\.com|jobvite\.com)$/i.test(u.hostname) && first) return titleCase(first);
    const sub = /^([a-z0-9-]+)\.(recruitee\.com|bamboohr\.com|breezy\.hr|jobs\.personio\.\w+)$/i.exec(u.hostname);
    if (sub) return titleCase(sub[1]);
    return '';
  } catch {
    return '';
  }
};

export async function addFromTab(tabId) {
  const [{ result: page } = {}] = await chrome.scripting.executeScript({ target: { tabId }, func: readJobLinks });
  if (!page) throw new Error('Could not read this page.');
  if (BLOCKED_SITES.test(page.url)) throw new Error('LinkedIn, Indeed and iCIMS jobs are not used.');
  const links = page.links.filter((l) => isJobLink(l.href) && l.title);
  const raw = links.map((l) => ({
    id: l.href, url: l.href, title: l.title, company: l.company || companyFromUrl(l.href), location: l.location,
    modeText: l.text, description: l.text
  }));
  // the page itself is one posting (no list of job links on it)
  if (!raw.length && (isJobLink(page.url) || page.h1)) {
    raw.push({ id: page.url, url: page.url, title: page.h1 || page.title, company: companyFromUrl(page.url) || String(page.title).split(/[-|–@]/).pop().trim(),
      modeText: page.body.slice(0, 1500), description: page.body });
  }
  const jobs = raw.map((o) => make('page', o)).filter((j) => j.title && !isBlocked(j));
  // their job boards: fetched with the company lists from now on
  const found = await discoveredBoards();
  for (const [kind, slugs] of Object.entries(boardsIn(`${page.url} ${links.map((l) => l.href).join(' ')} ${page.body}`))) {
    found[kind] = [...new Set([...(found[kind] || []), ...slugs])].slice(-3000);
  }
  await chrome.storage.local.set({ discoveredBoards: found }).catch(() => {});
  const cache = await getCache();
  const before = cache.items.length;
  const items = uniqueJobs([...jobs, ...cache.items]).slice(0, MAX_JOBS);
  await chrome.storage.local.set({ jobs: { ...cache, v: CACHE_V, items } });
  return { found: jobs.length, added: items.length - before, remote: jobs.filter((j) => j.workMode === 'Remote').length };
}

// ---------- Jobright (content/jobright.js in your signed-in Jobright tab) ----------

// posted time: "2026-12-18 19:41:35" (UTC) or "5 minutes ago"
function jobrightTime(j) {
  const t = Date.parse(String(j.posted || '').replace(' ', 'T') + (j.posted && !/z|[+-]\d\d:?\d\d$/i.test(j.posted) ? 'Z' : ''));
  if (t) return t;
  const m = /(\d+)\s*(minute|hour|day|week)s?\s+ago/i.exec(j.postedText || '');
  return m ? Date.now() - Number(m[1]) * { minute: 6e4, hour: 36e5, day: 864e5, week: 6048e5 }[m[2].toLowerCase()] : Date.now();
}

// Jobright jobs have their own store (the "Jobright Jobs" board): a job-feed refresh never drops them,
// and `seen` remembers every id ever saved, so a job you applied to (and so removed) is not saved again.
const JR_KEY = 'jobrightJobs';
export const JOBRIGHT_MAX = 5000;

/** { items, seen }; moves Jobright jobs an older version kept in the job feed cache */
export async function getJobright() {
  const { [JR_KEY]: saved, jobs: cache } = await chrome.storage.local.get([JR_KEY, 'jobs']);
  const jr = { items: saved?.items || [], seen: saved?.seen || [] };
  const old = (cache?.items || []).filter((j) => j.source === 'jobright');
  if (old.length) {
    const ids = new Set(jr.items.map((j) => j.id));
    jr.items = [...jr.items, ...old.filter((j) => !ids.has(j.id))].sort((x, y) => y.postedAt - x.postedAt);
    jr.seen = [...new Set([...jr.seen, ...old.map((j) => j.id)])];
    await chrome.storage.local.set({ [JR_KEY]: jr, jobs: { ...cache, items: cache.items.filter((j) => j.source !== 'jobright') } });
  }
  return jr;
}

/** saves jobs read on Jobright; LinkedIn / Indeed / iCIMS ones are left out */
export async function addJobright(list) {
  const jobs = (list || []).map((j) => ({ ...make('jobright', {
    id: j.jobId || j.jobrightUrl || `${j.title}|${j.company}`,
    url: j.link || j.jobrightUrl, applyUrl: j.link || j.jobrightUrl,
    title: j.title, company: j.company, location: j.location, remoteText: j.workModel, modeText: j.workModel ? '' : j.summary,
    description: j.summary, type: j.type, level: j.seniority, postedAt: jobrightTime(j), ...parseSalary(j.salary)
  }), jobrightUrl: j.jobrightUrl || '', savedAt: Date.now() }))
    .filter((j) => j.title && !isBlocked(j));
  if (!jobs.length) return { added: 0 };
  const jr = await getJobright();
  const seen = new Set(jr.seen);
  const fresh = jobs.filter((j) => !seen.has(j.id) && (seen.add(j.id), true));
  if (!fresh.length) return { added: 0 };
  const items = [...fresh, ...jr.items].sort((x, y) => y.postedAt - x.postedAt).slice(0, JOBRIGHT_MAX);
  await chrome.storage.local.set({ [JR_KEY]: { items, seen: [...seen].slice(-20000) } });
  return { added: fresh.length };
}

/** ids (without "jobright:") the Jobright tab should skip: every job saved before */
export const jobrightKnown = async () => (await getJobright()).seen.map((id) => id.replace(/^jobright:/, ''));

/** a job you applied to through Bid Assistant: taken out of the saved list */
export async function removeJob(id) {
  if (!id) return false;
  if (/^jobright:/.test(id)) {
    const jr = await getJobright();
    const items = jr.items.filter((j) => j.id !== id);
    if (items.length === jr.items.length) return false;
    await chrome.storage.local.set({ [JR_KEY]: { ...jr, items } });
    return true;
  }
  const cache = await getCache();
  const items = cache.items.filter((j) => j.id !== id);
  if (items.length === cache.items.length) return false;
  await chrome.storage.local.set({ jobs: { ...cache, v: CACHE_V, items } });
  return true;
}
