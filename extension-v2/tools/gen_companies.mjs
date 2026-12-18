// Builds extension-v2/data/companies.json: the companies whose job boards the job feed reads
// ("Built-in company list" in Settings → Jobs → Sources).
//   - Greenhouse + Ashby: the Python bots' lists (AutoBid-Python/Greenhouse|Ashbyhq/companies.csv)
//   - every platform: the job-board links in the last 12 "Ask HN: Who is hiring?" threads
//
//     node extension-v2/tools/gen_companies.mjs
//
// LinkedIn, Indeed and iCIMS are never used. Workday is left out: it refuses automated requests.
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const KINDS = ['greenhouse', 'ashby', 'lever', 'smartrecruiters', 'workable', 'recruitee', 'bamboohr', 'breezy', 'personio', 'rippling'];
const out = Object.fromEntries(KINDS.map((k) => [k, new Set()]));

// job-board links -> [kind, slug]
export const BOARD_LINKS = [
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
const SKIP = new Set(['embed', 'j', 'api', 'www', 'jobs', 'careers', 'app', 'static', 'assets', 'cdn', 'help', 'support']);
const add = (kind, slug) => {
  const s = String(slug || '').toLowerCase().replace(/[.,)]+$/, '');
  if (s && !SKIP.has(s) && s.length < 60) out[kind].add(s);
};

// 1. the Python bots' company lists
for (const [kind, file, re] of [
  ['greenhouse', 'AutoBid-Python/Greenhouse/companies.csv', /greenhouse\.io\/([a-z0-9_-]+)/i],
  ['ashby', 'AutoBid-Python/Ashbyhq/companies.csv', /ashbyhq\.com\/([a-z0-9_.%-]+)/i]
]) {
  try {
    for (const line of readFileSync(join(ROOT, file), 'utf8').split(/\r?\n/).slice(1)) {
      const m = re.exec(line);
      if (m) add(kind, decodeURIComponent(m[1]));
    }
  } catch (err) {
    console.warn(`! ${file}: ${err.message}`);
  }
}

// 2. "Ask HN: Who is hiring?" (last 12 months)
const stories = (await (await fetch('https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=40')).json())
  .hits.filter((h) => /who is hiring/i.test(h.title)).slice(0, 12);
for (const st of stories) {
  const item = await (await fetch(`https://hn.algolia.com/api/v1/items/${st.objectID}`)).json();
  const text = (item.children || []).map((c) => c.text || '').join('\n').replace(/&#x2F;/g, '/').replace(/&amp;/g, '&');
  for (const [kind, re] of BOARD_LINKS) for (const m of text.matchAll(re)) add(kind, m[1]);
  console.log(`${st.title}: ${(item.children || []).length} posts`);
}

const data = { generated: new Date().toISOString().slice(0, 10), ...Object.fromEntries(KINDS.map((k) => [k, [...out[k]].sort()])) };
mkdirSync(join(ROOT, 'extension-v2', 'data'), { recursive: true });
writeFileSync(join(ROOT, 'extension-v2', 'data', 'companies.json'), JSON.stringify(data));
console.log(Object.fromEntries(KINDS.map((k) => [k, data[k].length])));
