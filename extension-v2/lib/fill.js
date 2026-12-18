// "Auto fill this page": one pass over whatever the current tab shows. Not a bot: it never presses
// Next / Submit / Apply and never moves to another page; you check the page and press those yourself,
// then press the button again on the next step.
//   1. snapshot every frame (fields, buttons, text) with content/agent.js
//   2. rules + saved answers + the example knowledge base fill the usual questions with no AI (lib/rules.js)
//   3. the rest (screening and free-text questions) goes to the chosen AI (DeepSeek / ChatGPT / Claude chat,
//      OpenAI API, Claude API or Claude Code) with the tailored resume JSON, the profile and the JD
//   4. the actions are typed into the page; the resume (and cover letter, if made) are uploaded
// Only empty fields are touched: whatever the page (or you) already filled in stays as it is.
import { rulePlan, answersToSave } from './rules.js';
import { loadKB, examplesForAI, learnFrom, mergeLearned } from './examples.js';
import * as store from './store.js';
import { personalForAI, secretsFor, totalYears } from './profiles.js';
import { openaiJson } from './openai.js';
import { deepseekJson } from './deepseek.js';
import { claudeJson, claudeCodeText } from './anthropic.js';
import { askChat } from './chat.js';
import { parseJson } from './resume.js';
import { renderResumeHtml } from './render.js';
import { htmlToPdf } from './pdf.js';
import { resumeDocx, styleFromHtml, DOCX_TYPE } from './docx.js';
import { bytesToB64, fileName, hostOf } from './util.js';

const OPS = ['fill', 'select', 'check', 'uncheck', 'click', 'choose', 'upload_resume', 'upload_cover'];
// buttons the fill must never press: they move the application on, which is your call
const NAV = /\b(next|continue|submit|apply|save|review|finish|send|sign ?(in|up)|log ?in|register|create (an )?account|back|previous|cancel|delete|remove|withdraw|close|done|confirm)\b/i;

const PLAN_SCHEMA = {
  type: 'object', additionalProperties: false,
  required: ['page_type', 'summary', 'actions', 'needs_human'],
  properties: {
    page_type: { type: 'string', enum: ['job_posting', 'application_form', 'login', 'register', 'review', 'success', 'already_applied', 'captcha', 'other'] },
    summary: { type: 'string' },
    actions: {
      type: 'array',
      items: {
        type: 'object', additionalProperties: false, required: ['id', 'op', 'value', 'question'],
        properties: { id: { type: 'string' }, op: { type: 'string', enum: OPS }, value: { type: 'string' }, question: { type: 'string' } }
      }
    },
    needs_human: { type: 'string' }
  }
};

const SYSTEM = `You answer the questions of a job application form for the candidate. The candidate's basic data (name, contact, address, links) is already filled in. You get <resume_json> (the resume sent with this application) and <questions>: the questions still EMPTY on the page, each with its [id], type, the question text and, for choice questions, the answer choices (options=[...]); then the candidate's facts, the job, and some page text. Return the correct answer for each question as an action.

Rules:
- Every listed field is EMPTY and you MUST answer every one of them: return one action per question. Never skip a question, required or optional; when unsure, give the most reasonable honest answer for this candidate. Fields already filled are not listed and must not be touched. Never invent employers, degrees or licenses.
- <resume_json> is the tailored resume sent with this application: base experience, skills, years and examples on it, so the answers match the resume the employer reads.
- Do NOT press Next, Continue, Submit, Apply, Save, Sign in or similar: the candidate presses them. Op "click" is only for in-form controls such as a Yes/No button pair or "Add another" when the form needs it.
- Use the candidate profile facts exactly. Values like {{password}}, {{ssn_last4}}, {{dob_mm_dd_yyyy}} are placeholders for secrets: copy them verbatim; the browser replaces them. Only fill SSN fields with {{ssn_last4}} when the field explicitly asks for the last 4 digits.
- Resume upload: op "upload_resume" on the file input or its upload button. Cover letter upload: "upload_cover" only when a cover letter file is ready. A cover letter text box: "fill" it with the cover letter text if one is provided, otherwise leave it.
- Selects, radio groups and checkbox groups: op "select" on the field id (several answers in a checkbox group: join with " | "). Single checkboxes: "check" / "uncheck". Custom dropdowns and typeaheads: "choose".
- When a field lists options=[...], the value MUST be one of those options, copied exactly. Map the candidate's answer to the offered option that means the same. Avoid "Other" unless nothing else fits.
- Screening questions: answer truthfully from the resume and <candidate_facts>. Work authorization, sponsorship, relocation, start date and salary come from <candidate_facts>. Salary: the job's posted range midpoint if shown, else the candidate's expectation. "How did you hear about us": the candidate's answer mapped to an offered option (never "Referral").
- Years of experience with a skill: a realistic number that matches the resume dates for the jobs that used it.
- Free-text questions (why this company, describe a project, motivation): plain, specific first-person writing based on THIS candidate's resume and the job (company name from <job>, the URL or the page text). Follow any length the question asks for (e.g. "200-400 words"); otherwise 3-6 sentences. No hype, no em dashes, no clichés.
- Short text questions (earliest start date, notice period, deadlines or timelines, pronunciation, pronouns): a short direct answer from <candidate_facts> (start: "2 weeks after an offer" if nothing is stated; deadlines: "No deadlines at the moment" if nothing is stated).
- Acknowledgements ("confirm your understanding by selecting Yes", AI policy, data processing): choose "Yes" / the agreeing option.
- Office / in-person / hybrid / relocation questions: answer from <candidate_facts> (relocation, work mode); if they say nothing, answer "Yes".
- Always put the question text in "question".
- EEO / voluntary self-identification: use <candidate_facts> mapped to the offered options; only if nothing fits, "Decline to self-identify".
- Agreements and consent boxes (privacy policy, terms, certify accurate): check them.
- <examples> holds answers to similar questions on earlier applications; choice answers carry over, free-text answers show style only.
- <questions> lists real empty fields of an application form: page_type is "application_form" and every one gets an action, even when the page also shows the job description. Only when <questions> is empty may page_type be job_posting / login / captcha / success with no actions; needs_human explains what the candidate should do ("" otherwise).
- Use only ids from <questions> (and its in-form buttons).`;

// the AI services the fill can ask (Settings → AI, and the selector in step 3)
export const FILL_ENGINES = { deepseek: 'DeepSeek', deepseekKey: 'DeepSeek API', chatgpt: 'ChatGPT', openai: 'OpenAI key', claude: 'Claude', claudeCode: 'Claude Code', claudeKey: 'Claude key' };

// a field already holds an answer (typed by you, the page, or an earlier fill)
const PLACEHOLDER = /^((please )?(select|choose|pick)( (an?|one|an option|option|one option))?\s*(\.{1,3}|…)?|[-—–\s]*)$/i;
export function isFilled(f) {
  if (!f) return false;
  if (f.kind === 'checkbox') return !!f.checked;
  const v = String(f.value || '').trim();
  return !!v && !PLACEHOLDER.test(v) && v !== String(f.placeholder || '').trim();
}

// the plan from the chosen AI; chat sites get the schema in words and answer in a JSON block
// "Use API key" (Settings → Autofill): the chosen AI answers through its API with your key instead of its
// chat site, so no chat tab opens. ChatGPT -> OpenAI key, DeepSeek -> DeepSeek key, Claude -> Claude key.
export function apiEngine(engine, ai) {
  if (!ai.fillUseApi) return engine;
  return { chatgpt: 'openai', deepseek: 'deepseekKey', claude: 'claudeKey' }[engine] || engine;
}

async function askPlan(engine, settings, { system, user, onLog, tabId, signal, grab }) {
  const ai = settings.ai;
  if (engine === 'deepseekKey') return deepseekJson({ apiKey: ai.deepseekKey, model: ai.deepseekModel || 'deepseek-chat', system, user: `${user}\n\nThe JSON object has this shape:\n${JSON.stringify(PLAN_SCHEMA)}`, signal }).then(cleanPlan);
  if (engine === 'openai') return openaiJson({ apiKey: ai.openaiKey, model: ai.openaiModel, system, user, schema: PLAN_SCHEMA, maxTokens: 12000, signal }).then(cleanPlan);
  if (engine === 'claudeKey') return claudeJson({ apiKey: ai.claudeKey, model: ai.claudeModel || 'claude-opus-5-5', system, user, schema: PLAN_SCHEMA, signal }).then(cleanPlan);
  const prompt = `${system}\n\n${user}\n\nAnswer with ONLY one JSON object, in a \`\`\`json code block, of this shape:\n${JSON.stringify(PLAN_SCHEMA)}`;
  let text;
  if (engine === 'claudeCode') text = await claudeCodeText({ url: ai.claudeCodeUrl, model: ai.claudeCodeModel, prompt, signal });
  else {
    const r = await askChat(engine, prompt, { onStatus: (t) => onLog(t), returnTo: tabId, timeoutMin: 6, signal, grab });
    text = r.text;
  }
  const plan = parseJson(text);
  if (!plan || !Array.isArray(plan.actions)) throw new Error(`${FILL_ENGINES[engine]} did not answer with the expected JSON.`);
  return cleanPlan(plan);
}

function cleanPlan(plan) {
  if (!plan || !Array.isArray(plan.actions)) throw new Error('The AI did not answer with the expected JSON.');
  plan.actions = plan.actions.filter((a) => a && a.id && OPS.includes(a.op)).map((a) => ({ id: String(a.id), op: a.op, value: String(a.value ?? ''), question: String(a.question || '') }));
  return plan;
}

// The AI's actions matched to the real fields: ids written as "12", "[0:12]" or a question text are
// mapped to the field id, and the op is set from the field's kind (a dropdown is picked, not typed into).
export function fitActions(actions, fields, buttons) {
  const byId = new Map(fields.map((f) => [f.id, f]));
  const local = new Map();
  for (const f of fields) {
    const l = f.id.slice(f.id.indexOf(':') + 1);
    local.set(l, local.has(l) ? null : f.id); // only when unique across frames
  }
  const norm = (t) => String(t || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const out = [];
  for (const a of actions) {
    let id = String(a.id).replace(/^\[|\]$/g, '').trim();
    if (!byId.has(id) && !buttons.has(id)) id = local.get(id) || '';
    if (!id && a.question) {
      const q = norm(a.question);
      const f = q && fields.find((x) => [x.label, x.question].some((t) => t && (norm(t) === q || norm(t).includes(q) || q.includes(norm(t)))));
      id = f?.id || '';
    }
    if (!id) continue;
    const f = byId.get(id);
    let op = a.op;
    if (f && !/^(upload|click)/.test(op)) {
      if (f.kind === 'select' || f.kind === 'radio group' || f.kind === 'checkbox group' || (f.kind === 'combobox' && f.options?.length)) op = 'select';
      else if (f.kind === 'combobox') op = op === 'select' ? 'select' : 'choose';
      else if (f.kind === 'checkbox') op = /^(no|false|uncheck|0)$/i.test(a.value) ? 'uncheck' : 'check';
      else op = 'fill';
    }
    out.push({ ...a, id, op, question: a.question || f?.label || f?.question || '' });
  }
  return out;
}

const engineReady = (engine, ai) =>
  engine === 'openai' ? (ai.openaiKey ? '' : 'add an OpenAI key in Settings → AI')
    : engine === 'deepseekKey' ? (ai.deepseekKey ? '' : 'add a DeepSeek API key in Settings → Autofill')
      : engine === 'claudeKey' ? (ai.claudeKey ? '' : 'add a Claude API key in Settings → AI') : '';
const ENGINE_NAME = FILL_ENGINES;

function snapshotBlock(snap, prefilled) {
  const fields = snap.fields.map((f) => {
    const bits = [`[${f.id}] ${f.kind}`];
    if (f.label) bits.push(`label="${f.label}"`);
    if (f.question && f.question !== f.label) bits.push(`question="${f.question}"`);
    if (f.name) bits.push(`name=${f.name}`);
    if (f.placeholder) bits.push(`placeholder="${f.placeholder}"`);
    if (f.required) bits.push('REQUIRED');
    if (f.value) bits.push(`value="${f.value}"`);
    if (f.checked) bits.push('CHECKED');
    if (f.options?.length) bits.push(`options=${JSON.stringify(f.options.slice(0, 60))}`);
    if (f.error) bits.push(`ERROR="${f.error}"`);
    return bits.join(' ');
  });
  const buttons = snap.buttons.filter((b) => !NAV.test(b.text)).slice(0, 40).map((b) => `[${b.id}] ${b.kind} "${b.text}"`);
  return [
    `URL: ${snap.url}`, `Title: ${snap.title}`,
    snap.captcha ? `Captcha detected: ${snap.captcha}` : '',
    snap.errors?.length ? `Validation messages:\n- ${snap.errors.join('\n- ')}` : '',
    prefilled ? `${prefilled} other fields were already filled by rules; they are not listed.` : '',
    `\nFIELDS TO ANSWER (${fields.length}):\n${fields.join('\n') || '(none)'}`,
    `\nIN-FORM BUTTONS:\n${buttons.join('\n') || '(none)'}`,
    `\nPAGE TEXT:\n${String(snap.text || '').slice(0, fields.length ? 4000 : 5000)}`
  ].filter(Boolean).join('\n');
}

// ---------- page access (content/agent.js in every frame) ----------

async function inject(tabId) {
  await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, files: ['content/agent.js'] }).catch(() =>
    chrome.scripting.executeScript({ target: { tabId }, files: ['content/agent.js'] }));
}

async function call(tabId, method, args = [], { allFrames = false, frameId } = {}) {
  const target = frameId != null ? { tabId, frameIds: [frameId] } : { tabId, allFrames };
  const res = await chrome.scripting.executeScript({ target, func: (m, a) => (window.__abAgent?.[m] ? window.__abAgent[m](...a) : null), args: [method, args] });
  return allFrames ? res : res[0]?.result;
}

export async function snapshotTab(tabId) {
  await inject(tabId);
  const frames = await call(tabId, 'snapshot', [], { allFrames: true });
  const parts = frames.filter((f) => f.result && (f.result.top || (f.result.area > 20000 && (f.result.fields.length || f.result.buttons.length || f.result.text.length > 30))));
  const m = { url: '', title: '', fields: [], buttons: [], errors: [], text: '', captcha: '', success: false, already: false };
  for (const { frameId, result: r } of parts) {
    if (r.top) Object.assign(m, { url: r.url, title: r.title });
    m.fields.push(...r.fields.map((f) => ({ ...f, id: `${frameId}:${f.id}` })));
    m.buttons.push(...r.buttons.map((b) => ({ ...b, id: `${frameId}:${b.id}` })));
    m.errors.push(...r.errors);
    m.text += (r.top ? '' : `\n[frame ${hostOf(r.url)}]\n`) + r.text;
    m.captcha ||= r.captcha;
    m.success ||= r.success;
    m.already ||= r.already;
  }
  m.text = m.text.slice(0, 12000);
  return m;
}

const splitId = (id) => {
  const i = String(id).indexOf(':');
  return { frameId: Number(String(id).slice(0, i)), local: String(id).slice(i + 1) };
};

// Job title / company / description of the posting in a tab (for "read from current tab").
export async function readJob(tabId) {
  await chrome.scripting.executeScript({ target: { tabId }, files: ['content/agent.js'] });
  const info = (await call(tabId, 'jobInfo')) || {};
  const page = (await call(tabId, 'pageText')) || {};
  const tab = await chrome.tabs.get(tabId);
  return { ...info, url: tab.url, text: page.text || '' };
}

// ---------- files to upload ----------

const fileBase = (resume) => fileName(resume?.basics?.name);

export async function makeResumeFile(resume, template, app, type = 'pdf') {
  const html = renderResumeHtml(resume, template);
  if (type === 'docx') return { b64: bytesToB64(resumeDocx(resume, styleFromHtml(html))), name: `${fileBase(resume)}.docx`, type: DOCX_TYPE };
  return { b64: await htmlToPdf(html), name: `${fileBase(resume)}.pdf`, type: 'application/pdf' };
}

async function filesFor(app, profile, resume, settings) {
  const key = app?.id || `base_${profile.id}`;
  const files = await store.getFiles(key);
  const want = settings.fill.fileType === 'docx' ? 'docx' : 'pdf';
  const have = files.resume && (want === 'docx') === /\.docx$/i.test(files.resume.name);
  if (!have) {
    files.resume = await makeResumeFile(resume, app?.template || profile.prefs?.template, app, want);
    await store.saveFile(key, 'resume', files.resume);
  }
  return files;
}

// ---------- the fill ----------

export async function fillTab(tabId, { onLog = () => {}, engine: pick = '', signal, grab = () => false } = {}) {
  const stopped = () => !!signal?.aborted;
  const settings = await store.getSettings();
  const active = await store.getActive();
  const profiles = await store.list('profiles');
  const profile = profiles.find((p) => p.id === active.profileId) || profiles[0];
  if (!profile) throw new Error('Create a profile first (side panel → Profiles).');
  const app = active.appId ? await store.getDoc('applications', active.appId) : null;
  const useApp = app && app.profileId === profile.id ? app : null;
  const tailored = useApp ? (await store.getResume(useApp.id))?.json : null;
  const resume = tailored || profile.resume;
  const tab = await chrome.tabs.get(tabId);
  if (/^(chrome|edge|about|chrome-extension):/.test(tab.url || '')) throw new Error('This page cannot be filled.');

  onLog(`Reading the page as ${profile.name}${useApp ? ` (${useApp.title} at ${useApp.company})` : ' (no application selected: base resume)'}`);
  let snap = await snapshotTab(tabId);
  if (snap.success || snap.already) return { status: 'success', note: 'This page says the application was submitted.', profile, app: useApp };
  if (snap.fields.some((f) => f.kind === 'combobox' && !f.options)) {
    await call(tabId, 'probeOptions', [], { allFrames: true }).catch(() => {});
    snap = await snapshotTab(tabId);
  }
  if (!snap.fields.length) {
    return { status: 'none', note: snap.captcha ? `Solve the ${snap.captcha} first, then press autofill again.` : 'No form fields on this page. If it is the job posting, press its Apply button first.', profile, app: useApp };
  }

  const personal = {
    ...profile.personal,
    years_experience: profile.personal.years_experience || String(totalYears(profile.resume)),
    current_title: profile.personal.current_title || resume.work?.[0]?.position || '',
    current_company: profile.personal.current_company || (resume.work?.[0] && !resume.work[0].endDate ? resume.work[0].name : '')
  };
  await loadKB();
  const saved = await store.getSaved(profile.id);
  const coverLetter = useApp?.coverLetter || '';
  const needFiles = snap.fields.some((f) => f.kind === 'file');
  let files = null;
  if (needFiles) {
    onLog('Preparing the resume file for upload');
    files = await filesFor(useApp, profile, resume, settings);
  }
  const secrets = secretsFor(profile.personal);
  const results = [];
  // types actions into the page (never a navigation button); returns the ones that worked
  const run = async (list, page) => {
    const safe = list.filter((a) => {
      if (a.op !== 'click') return true;
      const b = page.buttons.find((x) => x.id === a.id);
      return b && !NAV.test(b.text);
    });
    if (safe.some((a) => a.op === 'upload_resume' || a.op === 'upload_cover') && !files) files = await filesFor(useApp, profile, resume, settings);
    for (const a of safe) {
      if (stopped()) break;
      const { frameId, local } = splitId(a.id);
      const r = await call(tabId, 'act', [[{ ...a, id: local }], files, secrets], { frameId }).catch((err) => [{ ok: false, note: err.message }]);
      // keep the frame-qualified id (the page reports its local id)
      results.push({ ...a, ok: !!r?.[0]?.ok, note: r?.[0]?.note || '' });
    }
  };
  // an answer already on the page is never changed
  const keepIn = (page) => {
    const byId = new Map(page.fields.map((f) => [f.id, f]));
    return (a) => !byId.has(a.id) || !isFilled(byId.get(a.id));
  };

  // ---- phase 1: the base data from the profile (name, e-mail, phone, address, links, work
  // authorization, EEO, ...) and the resume upload, typed into the empty fields first
  const rp = rulePlan(snap, { profile: personal, saved, uploadCover: settings.fill.uploadCover && !!files?.cover, coverLetter, jobSalary: useApp?.salary || '' });
  const filledBefore = snap.fields.filter(isFilled).length;
  const base = rp.page_type === 'job_posting' ? [] : rp.actions.filter(keepIn(snap));
  onLog(`Step 1/2: ${snap.fields.length} fields (${filledBefore} already filled, kept); filling ${base.length} from your profile`);
  await run(base, snap);
  const baseOk = results.filter((r) => r.ok).length;
  if (base.length) onLog(`Profile data: ${baseOk} of ${base.length} filled`);

  if (stopped()) return { status: 'stopped', filled: baseOk, failed: [], left: 0, note: 'Stopped.', profile, app: useApp, uploaded: results.some((r) => r.ok && r.op.startsWith('upload')) };

  // ---- phase 2: read the page again (filling can reveal or change fields) and send the questions
  // that are still empty, with their answer choices, to the AI together with the resume
  if (base.length) {
    await new Promise((r) => setTimeout(r, 700));
    snap = await snapshotTab(tabId).catch(() => snap);
    if (snap.fields.some((f) => f.kind === 'combobox' && !f.options && !isFilled(f))) {
      await call(tabId, 'probeOptions', [], { allFrames: true }).catch(() => {});
      snap = await snapshotTab(tabId).catch(() => snap);
    }
  }
  const doneIds = new Set(results.filter((r) => r.ok).map((r) => r.id));
  const aiFields = snap.fields.filter((f) => !doneIds.has(f.id) && !isFilled(f) && f.kind !== 'file' && f.kind !== 'password'
    && !(/cover letter/i.test(`${f.label} ${f.question}`) && !coverLetter));
  const engine = apiEngine(FILL_ENGINES[pick] ? pick : FILL_ENGINES[settings.ai.fillEngine] ? settings.ai.fillEngine : 'openai', settings.ai);
  const notReady = engineReady(engine, settings.ai);
  let aiNote = '';
  if (!aiFields.length) onLog('Step 2/2: no empty questions left for the AI');
  else if (notReady) aiNote = `${aiFields.length} question${aiFields.length > 1 ? 's' : ''} need AI: ${notReady}.`;
  else {
    onLog(`Step 2/2: asking ${ENGINE_NAME[engine]} about ${aiFields.length} empty question${aiFields.length > 1 ? 's' : ''}`);
    const learned = await store.getLearned(profile.id);
    const examples = examplesForAI(aiFields, { url: snap.url, profile: personal, learned });
    const userFor = (qs, page) => [
      '<resume_json>', JSON.stringify(resume).slice(0, 24000), '</resume_json>',
      '', '<questions>', 'The empty questions on this page: [id] type, the question, and its answer choices (options=[...]) when it has them.',
      snapshotBlock({ ...page, fields: qs }, page.fields.length - qs.length), '</questions>',
      '', '<candidate_facts>', Object.entries(personalForAI(personal)).map(([k, v]) => `${k}: ${v}`).join('\n'), '</candidate_facts>',
      '', '<job>', `Company: ${useApp?.company || ''}`, `Role: ${useApp?.title || ''}`, `Location: ${useApp?.location || ''}`, `Salary: ${useApp?.salary || ''}`,
      useApp?.jd ? `Description:\n${String(useApp.jd).slice(0, 5000)}` : '', '</job>',
      coverLetter ? `\n<cover_letter>\n${coverLetter}\n</cover_letter>` : '',
      `\n<files>Resume file ready: ${files ? 'yes' : 'not needed on this page'}. Cover letter file ready: ${files?.cover ? 'yes' : 'no'}.</files>`,
      examples ? `\n<examples>\n${examples.slice(0, 9000)}\n</examples>` : '',
      '', 'Answer every question in <questions>. Return the actions as JSON.'
    ].join('\n');
    try {
      let round = aiFields;
      let retryNote = '';
      for (let pass = 1; pass <= 2 && round.length && !stopped(); pass++) {
        const ask = pass === 1 ? userFor(round, snap) : userFor(round, snap) + `\n\nThese questions are STILL EMPTY after the first try:\n${retryNote}\nAnswer each of them now; for choice questions copy one of the options exactly.`;
        if (pass > 1) onLog(`Asking again about ${round.length} question${round.length > 1 ? 's' : ''} still empty`);
        const plan = await askPlan(engine, settings, { system: SYSTEM, user: ask, onLog, tabId, signal, grab });
        if (stopped()) throw new Error('Stopped');
        const btnIds = new Set(snap.buttons.map((b) => b.id));
        const ids = new Set(round.map((f) => f.id));
        const keep = keepIn(snap);
        const ai = fitActions(plan.actions, round, btnIds).filter((a) => (ids.has(a.id) || btnIds.has(a.id)) && !doneIds.has(a.id) && keep(a));
        const before = results.length;
        await run(ai, snap);
        const mine = results.slice(before);
        mine.filter((r) => r.ok).forEach((r) => doneIds.add(r.id));
        onLog(`AI answers: ${mine.filter((r) => r.ok).length} of ${ai.length} filled${ai.length < round.length ? ` (${round.length - ai.length} not answered)` : ''}`);
        if (pass === 1) aiNote = plan.needs_human || '';
        await store.addSaved(profile.id, answersToSave(snap, ai.filter((a) => doneIds.has(a.id))));
        await store.setLearned(profile.id, mergeLearned(await store.getLearned(profile.id), learnFrom(snap, ai, { host: hostOf(snap.url), company: useApp?.company || '' })));
        // what is still empty: read the page again and try once more with the reasons
        await new Promise((r) => setTimeout(r, 500));
        const now = await snapshotTab(tabId).catch(() => null);
        if (!now) break;
        const nowById = new Map(now.fields.map((f) => [f.id, f]));
        round = round.filter((f) => !doneIds.has(f.id) && nowById.has(f.id) && !isFilled(nowById.get(f.id))).map((f) => nowById.get(f.id));
        retryNote = round.map((f) => {
          const fail = mine.find((r) => r.id === f.id && !r.ok);
          return `- [${f.id}] ${f.label || f.question}: ${fail ? `your answer "${fail.value}" failed (${fail.note || 'not accepted'})` : 'no answer was given'}`;
        }).join('\n');
        snap = now;
      }
      if (round.length && !stopped()) onLog(`${round.length} question${round.length > 1 ? 's' : ''} still empty: ${round.map((f) => f.label || f.question).slice(0, 5).join('; ')}`, 'warn');
    } catch (err) {
      if (stopped() || err.name === 'AbortError') aiNote = 'Stopped: the AI answers were not filled.';
      else {
        onLog('AI step failed: ' + err.message, 'warn');
        aiNote = err.message;
      }
    }
  }

  const ok = results.filter((r) => r.ok).length;
  const failed = results.filter((r) => !r.ok);
  const answers = results.filter((r) => r.ok && r.question && r.value && !/\{\{/.test(r.value)).map((r) => ({ question: r.question, answer: r.value }));
  if (useApp && answers.length) {
    const prev = useApp.answers || [];
    const keep = prev.filter((p) => !answers.some((a) => a.question === p.question));
    await store.put('applications', { ...useApp, answers: [...keep, ...answers].slice(-80), applyUrl: useApp.applyUrl || snap.url, status: useApp.status === 'applied' ? 'applied' : 'filling' });
  }
  const left = snap.fields.filter((f) => f.required && !isFilled(f) && !results.some((r) => r.ok && r.id === f.id)).length;
  return {
    status: 'filled', filled: ok, failed: failed.map((f) => `${f.op} ${f.question || f.id}: ${f.note || 'failed'}`).slice(0, 6),
    left, note: aiNote, profile, app: useApp, uploaded: results.some((r) => r.ok && r.op.startsWith('upload'))
  };
}

// Whether the tab now shows a thank-you / submitted page.
export async function tabSucceeded(tabId) {
  try {
    const s = await snapshotTab(tabId);
    return s.success || s.already;
  } catch {
    return false;
  }
}
