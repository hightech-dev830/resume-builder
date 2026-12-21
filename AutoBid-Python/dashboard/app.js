// AutoBid dashboard (served by dashboard.py): plain JS, no build step.
'use strict';

const S = {
  tab: location.hash.slice(1) || 'overview',
  meta: null,
  summary: null,
  jobs: { f: { platform: '', profile: '', status: '', q: '', posted: '', sort: 'posted', relevant: '1', active: '1', applied: '' }, page: 1, data: null },
  resumes: { f: { platform: '', profile: '', bot_status: '', q: '', from: '', to: '' }, page: 1, data: null },
  drawer: null
};
const $app = document.getElementById('app');
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (n) => Number(n || 0).toLocaleString();
const when = (t) => (t ? new Date(t).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '');
const day = (t) => (t ? new Date(t).toLocaleDateString([], { month: 'short', day: 'numeric' }) : '');
const opt = (v, l, cur) => `<option value="${esc(v)}"${String(v) === String(cur) ? ' selected' : ''}>${esc(l)}</option>`;
const STATUS_NAME = { new: 'New', ready: 'Ready', needs_you: 'Needs you', applied: 'Applied', failed: 'Failed', skipped: 'Skipped', needs_attention: 'Needs you', preparing: 'Preparing', generated: 'Generated' };
const st = (s) => `<span class="st ${esc(s)}">${esc(STATUS_NAME[s] || s || '—')}</span>`;
const botName = (p) => S.meta?.platforms.find((x) => x.key === p)?.name || p;

async function api(path, params) {
  const url = params ? `${path}?${new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '' && v != null))}` : path;
  const r = await fetch(url);
  if (r.status === 401) location.href = '/login';
  const d = await r.json();
  if (!r.ok) throw new Error(d.error || r.statusText);
  return d;
}
async function post(path, body) {
  const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Token': window.TOKEN }, body: JSON.stringify(body) });
  const d = await r.json();
  if (!r.ok) throw new Error(d.error || r.statusText);
  return d;
}
function toast(text, kind = '', ms = 3500) {
  const el = document.createElement('div');
  el.className = kind;
  el.textContent = text;
  document.getElementById('toast').append(el);
  setTimeout(() => el.remove(), ms);
}

// ---------- overview ----------

function viewOverview() {
  const s = S.summary;
  if (!s) return '<div class="empty"><span class="spin"></span></div>';
  const bots = Object.entries(s.bots);
  const tot = (k) => bots.reduce((n, [, b]) => n + (b[k] || 0), 0);
  const max = Math.max(1, ...s.days.map((d) => Math.max(d.applied, d.resumes)));
  const runningAny = Object.entries(s.running).filter(([, r]) => r.tasks.length);
  return `<div class="top">
      ${[['applied_today', 'Applied today', 'g'], ['resumes_today', 'Resumes today', 'p'], ['ready', 'Ready to bid', 'b'], ['needs_you', 'Need you', 'a'], ['applied', 'Applied (all time)', 'g'], ['interviews', 'Interviews', 'p']]
        .map(([k, l]) => `<div class="big"><div class="n">${fmt(tot(k))}</div><div class="l">${l}</div></div>`).join('')}
    </div>
    <h2>Running now</h2>
    <div class="card">${runningAny.length ? runningAny.map(([p, r]) => r.tasks.map((t) => `<div style="margin:3px 0"><span class="pill run"><span class="dot"></span>${esc(botName(p))}</span> ${esc(t.label)} since ${when(t.started_at)}${r.paused ? ' <span class="pill pause">paused</span>' : ''}${r.stopping ? ' <span class="pill stop">stopping after this job</span>' : ''}</div>`).join('')).join('') : '<span class="dim">No bot is collecting, making resumes or bidding right now.</span>'}</div>
    <h2>Bots</h2>
    <div class="grid">${bots.map(([p, b]) => `<div class="card"><h3>${esc(b.name)} ${s.running[p]?.tasks.length ? '<span class="pill run"><span class="dot"></span>running</span>' : ''}</h3>
      <div class="dim">Profile in use: <b style="color:var(--text)">${esc(b.profile || '—')}</b> · ${fmt(b.relevant)} relevant of ${fmt(b.jobs)} jobs</div>
      <div class="stats">
        ${[['ready', 'Ready', 'b', { status: 'ready' }], ['needs_you', 'Need you', 'a', { status: 'needs_you' }], ['failed', 'Failed', 'r', { status: 'failed' }], ['new', 'No details', '', { status: 'new' }],
          ['applied_today', 'Applied today', 'g', { status: 'applied+', applied: 'today' }], ['applied', 'Applied', 'g', { status: 'applied+' }], ['interviews', 'Interviews', 'p', { status: '1Interview' }], ['resumes_today', 'CVs today', 'p', null]]
          .map(([k, l, c, f]) => `<div class="stat ${c}" data-act="${f ? 'gotoJobs' : 'gotoResumes'}" data-p="${p}" data-f='${esc(JSON.stringify(f || {}))}'><div class="n">${fmt(b[k])}</div><div class="l">${l}</div></div>`).join('')}
      </div></div>`).join('') || '<div class="empty">No bot data yet. Start a bot once, or run <span class="mono">python import_supabase.py</span>.</div>'}</div>
    <h2>Last 14 days</h2>
    <div class="card"><div class="chart">${s.days.map((d) => `<div class="col" title="${esc(d.day)}: ${d.applied} applied, ${d.resumes} resumes"><div class="bars"><div class="bar ap" style="height:${(d.applied / max) * 100}%"></div><div class="bar rs" style="height:${(d.resumes / max) * 100}%"></div></div><div class="d">${esc(d.day.slice(5))}</div></div>`).join('')}</div>
      <div class="legend"><span><i style="background:var(--green)"></i>Applied</span><span><i style="background:var(--accent)"></i>Resumes made</span></div></div>
    <h2>Latest resumes</h2>
    ${resumeTable(s.recent, true)}
    <div class="note">Database: <span class="mono">${esc(S.meta?.db || '')}</span>${S.meta?.imported ? ` · Supabase data copied ${when(S.meta.imported)}` : ' · Old Supabase data not copied yet: run <span class="mono">python import_supabase.py</span> once.'}</div>`;
}

// ---------- jobs ----------

function profileOptions(cur, platform) {
  return (S.meta?.platforms || []).filter((p) => !platform || p.key === platform)
    .flatMap((p) => p.profiles.map((pr) => opt(`${p.key}:${pr.id}`, `${p.name} · ${pr.name}${pr.active ? ' (in use)' : ''}`, cur))).join('');
}

function viewJobs() {
  const J = S.jobs;
  const f = J.f;
  const d = J.data;
  const statuses = S.meta?.statuses || [];
  const counts = d?.counts || {};
  const allN = Object.values(counts).reduce((a, b) => a + b, 0);
  const appliedN = ['applied', ...(S.meta?.myStatuses || [])].reduce((n, k) => n + (counts[k] || 0), 0);
  return `<div class="filters">
      <input type="search" data-jf="q" placeholder="Search title, company, location" value="${esc(f.q)}">
      <select data-jf="platform">${opt('', 'All bots', f.platform)}${(S.meta?.platforms || []).map((p) => opt(p.key, p.name, f.platform)).join('')}</select>
      <select data-jf="profile">${opt('', 'Profile in use (each bot)', f.profile)}${profileOptions(f.profile, f.platform)}</select>
      <select data-jf="posted">${opt('', 'Posted any time', f.posted)}${[[0, 'Posted today'], [1, 'Since yesterday'], [3, 'Past 3 days'], [7, 'Past week'], [30, 'Past month']].map(([v, l]) => opt(v, l, f.posted)).join('')}</select>
      <select data-jf="sort">${opt('posted', 'Newest posted', f.sort)}${opt('applied', 'Last applied', f.sort)}${opt('status', 'Status changed', f.sort)}${opt('company', 'Company A-Z', f.sort)}</select>
      <label class="dim"><input type="checkbox" data-jc="relevant"${f.relevant === '1' ? ' checked' : ''}> Relevant only</label>
      <label class="dim"><input type="checkbox" data-jc="active"${f.active === '1' ? ' checked' : ''}> Open jobs only</label>
      ${f.applied ? '<span class="chip on" data-act="clearApplied">Applied today ✕</span>' : ''}
    </div>
    <div class="chips"><span class="chip${!f.status ? ' on' : ''}" data-act="jobStatus" data-s="">All<b>${fmt(allN)}</b></span>
      <span class="chip${f.status === 'applied+' ? ' on' : ''}" data-act="jobStatus" data-s="applied+">Applied &amp; later<b>${fmt(appliedN)}</b></span>
      ${statuses.map((s) => `<span class="chip${f.status === s ? ' on' : ''}" data-act="jobStatus" data-s="${s}">${esc(STATUS_NAME[s] || s)}<b>${fmt(counts[s] || 0)}</b></span>`).join('')}</div>
    ${!d ? '<div class="empty"><span class="spin"></span></div>' : !d.rows.length ? '<div class="empty">No jobs match.</div>' : `<table><thead><tr><th>Job</th><th>Bot · profile</th><th>Status</th><th>Posted</th><th>Applied</th><th>Resume</th></tr></thead><tbody>
      ${d.rows.map((r) => `<tr class="row" data-act="openJob" data-p="${esc(r.platform)}" data-id="${esc(r.id)}" data-pr="${esc(r.profile_id)}">
        <td><div class="t">${esc(r.title)}</div><div class="s">${esc(r.company)}${r.location ? ` · ${esc(r.location)}` : ''}${r.compensation ? ` · ${esc(r.compensation)}` : ''}</div></td>
        <td>${esc(botName(r.platform))}<div class="s">${esc(r.profile)}</div></td>
        <td>${st(r.status)}${r.note ? `<div class="s">${esc(r.note.slice(0, 80))}</div>` : ''}</td>
        <td class="s">${day(r.published_at || r.first_seen_at)}</td><td class="s">${when(r.applied_at)}</td>
        <td>${r.resume_row ? `<button class="btn sm" data-act="openFile" data-id="${r.resume_row}" data-what="pdf">PDF</button>` : '<span class="s">—</span>'}</td></tr>`).join('')}
      </tbody></table>${pager(d, 'jobs')}`}`;
}

function pager(d, key) {
  const pages = Math.max(1, Math.ceil(d.total / d.per));
  return `<div class="pager"><span>${fmt(d.total)} ${key === 'jobs' ? 'jobs' : 'resumes'}</span><span class="row-btns">
    <button class="btn sm" data-act="page" data-k="${key}" data-d="-1"${d.page <= 1 ? ' disabled' : ''}>Prev</button>
    <span style="padding:4px 8px">Page ${d.page} of ${pages}</span>
    <button class="btn sm" data-act="page" data-k="${key}" data-d="1"${d.page >= pages ? ' disabled' : ''}>Next</button></span></div>`;
}

// ---------- resumes ----------

function resumeTable(rows, compact = false) {
  if (!rows?.length) return '<div class="card dim">No resumes yet.</div>';
  return `<table><thead><tr><th>Job</th><th>Bot · profile</th><th>Bid status</th><th>Made</th>${compact ? '' : '<th>AI</th>'}<th>Files</th></tr></thead><tbody>
    ${rows.map((r) => `<tr class="row" data-act="openResume" data-id="${r.id}">
      <td><div class="t">${esc(r.role || '(no title)')}</div><div class="s">${esc(r.company || '')}${r.location && !compact ? ` · ${esc(r.location)}` : ''}</div></td>
      <td>${esc(botName(r.platform))}<div class="s">${esc(r.profile || r.profile_name || '')}</div></td>
      <td>${st(r.bot_status || r.status)}${r.source === 'supabase' ? '<div class="s">from Supabase</div>' : ''}</td>
      <td class="s">${when(r.created_at || r.updated_at)}</td>
      ${compact ? '' : `<td class="s">${esc([r.ai_provider, r.ai_model].filter(Boolean).join(' · '))}</td>`}
      <td><div class="row-btns"><button class="btn sm" data-act="openFile" data-id="${r.id}" data-what="pdf">PDF</button><button class="btn sm" data-act="openFile" data-id="${r.id}" data-what="docx">Word</button>${window.REMOTE ? '' : `<button class="btn sm" data-act="openFile" data-id="${r.id}" data-what="folder">Folder</button>`}</div></td></tr>`).join('')}
    </tbody></table>`;
}

function viewResumes() {
  const R = S.resumes;
  const f = R.f;
  const d = R.data;
  const counts = d?.counts || {};
  const exportUrl = `/api/export.csv?${new URLSearchParams({ ...Object.fromEntries(Object.entries(f).filter(([, v]) => v)), token: window.TOKEN })}`;
  return `<div class="filters">
      <input type="search" data-rf="q" placeholder="Search company, role, location" value="${esc(f.q)}">
      <select data-rf="platform">${opt('', 'All bots', f.platform)}${(S.meta?.platforms || []).map((p) => opt(p.key, p.name, f.platform)).join('')}</select>
      <select data-rf="profile">${opt('', 'All profiles', f.profile)}${profileOptions(f.profile, f.platform)}</select>
      <label class="dim">From <input type="date" data-rf="from" value="${esc(f.from)}"></label>
      <label class="dim">to <input type="date" data-rf="to" value="${esc(f.to)}"></label>
      <a class="btn" href="${exportUrl}">Export CSV</a>
    </div>
    <div class="chips"><span class="chip${!f.bot_status ? ' on' : ''}" data-act="resStatus" data-s="">All<b>${fmt(Object.values(counts).reduce((a, b) => a + b, 0))}</b></span>
      ${Object.entries(counts).filter(([k]) => k).map(([k, n]) => `<span class="chip${f.bot_status === k ? ' on' : ''}" data-act="resStatus" data-s="${esc(k)}">${esc(STATUS_NAME[k] || k)}<b>${fmt(n)}</b></span>`).join('')}</div>
    ${!d ? '<div class="empty"><span class="spin"></span></div>' : resumeTable(d.rows) + pager(d, 'resumes')}`;
}

// ---------- bots ----------

function viewBots() {
  const s = S.summary;
  if (!s) return '<div class="empty"><span class="spin"></span></div>';
  return `<div class="grid">${Object.keys(s.running).map((p) => {
    const r = s.running[p];
    const b = s.bots[p] || {};
    return `<div class="card bot"><h3>${esc(botName(p))} ${r.tasks.length ? '<span class="pill run"><span class="dot"></span>running</span>' : '<span class="pill">idle</span>'}${r.paused ? '<span class="pill pause">paused</span>' : ''}${r.stopping ? '<span class="pill stop">stop requested</span>' : ''}</h3>
      <div class="tasks">${r.tasks.length ? r.tasks.map((t) => `${esc(t.label)} since ${when(t.started_at)} (process ${t.pid})`).join('<br>') : 'Nothing running.'}</div>
      <div class="dim">Profile in use: ${esc(b.profile || '—')} · ${fmt(b.ready || 0)} ready · ${fmt(b.applied_today || 0)} applied today</div>
      <div class="row-btns">
        ${r.paused ? `<button class="btn pri" data-act="flag" data-p="${p}" data-f="continue">▶ Continue</button>` : `<button class="btn" data-act="flag" data-p="${p}" data-f="pause"${r.tasks.length ? '' : ' disabled'}>⏸ Pause</button>`}
        ${r.stopping ? `<button class="btn" data-act="flag" data-p="${p}" data-f="clear_stop">Cancel stop</button>` : `<button class="btn red" data-act="flag" data-p="${p}" data-f="stop"${r.tasks.length ? '' : ' disabled'}>■ Stop after this job</button>`}
        ${window.REMOTE ? '' : `<button class="btn" data-act="openApp" data-p="${p}">Open ${esc(botName(p))} app</button>`}
      </div></div>`;
  }).join('')}</div>
  <div class="note">Pause / Stop work like the buttons in each bot's app: the bot finishes its current step first. Start collecting and bidding from the bot's app (profiles, batch size and the other options are there)${window.REMOTE ? ', on the bot computer' : ''}.</div>`;
}

// ---------- drawers ----------

async function openJob(p, id, pr) {
  S.drawer = { kind: 'job', p, id, pr, data: null };
  showDrawer();
  try {
    S.drawer.data = await api('/api/job', { platform: p, id });
  } catch (e) {
    S.drawer.error = e.message;
  }
  showDrawer();
}

function jobDrawer() {
  const D = S.drawer;
  if (D.error) return `<div class="empty">${esc(D.error)}</div>`;
  if (!D.data) return '<div class="empty"><span class="spin"></span></div>';
  const { job, questions, states, resumes } = D.data;
  const cur = states.find((s) => s.profile_id === D.pr) || states.find((s) => s.active) || { status: job.status, note: job.note };
  return `<h3>${esc(job.title)}</h3><div class="dim">${esc(job.company || job.org)} · ${esc(botName(D.p))}</div>
    <div class="row-btns" style="margin-top:10px">${job.job_url ? `<a class="btn" href="${esc(job.job_url)}" target="_blank" rel="noopener">Open job page ↗</a>` : ''}${job.apply_url && job.apply_url !== job.job_url ? `<a class="btn" href="${esc(job.apply_url)}" target="_blank" rel="noopener">Apply page ↗</a>` : ''}</div>
    <div class="box"><h4>Status</h4>
      <div class="status-edit"><select id="dProfile">${states.map((s) => opt(s.profile_id, `${s.profile}${s.active ? ' (in use)' : ''}: ${STATUS_NAME[s.status] || s.status || '—'}`, cur.profile_id)).join('')}</select>
        <select id="dStatus">${(S.meta?.statuses || []).map((s) => opt(s, STATUS_NAME[s] || s, cur.status)).join('')}</select>
        <button class="btn pri" data-act="saveStatus">Save</button>
        <textarea id="dNote" rows="2" placeholder="Note">${esc(cur.note || '')}</textarea></div>
      ${states.length > 1 ? `<div class="note">${states.map((s) => `${esc(s.profile)}: ${st(s.status)}${s.applied_at ? ` applied ${when(s.applied_at)}` : ''}`).join(' &nbsp; ')}</div>` : ''}</div>
    <div class="kv">${[['Location', job.location], ['Workplace', job.workplace_type], ['Pay', job.compensation_tiers || job.compensation], ['Posted', when(job.published_at)], ['First seen', when(job.first_seen_at)], ['Department', job.dept_path || job.department], ['Role', job.role], ['Applied', when(job.applied_at)]]
      .filter(([, v]) => v).map(([k, v]) => `<div>${k}</div><div>${esc(v)}</div>`).join('')}</div>
    ${resumes.length ? `<div class="box"><h4>Resumes (${resumes.length})</h4>${resumes.map((r) => `<div class="q" style="display:flex;gap:8px;align-items:center"><span class="grow">${esc(r.profile)} · ${when(r.created_at)} ${st(r.bot_status || r.status)}</span>
      <button class="btn sm" data-act="openFile" data-id="${r.id}" data-what="pdf">PDF</button><button class="btn sm" data-act="openFile" data-id="${r.id}" data-what="docx">Word</button><button class="btn sm" data-act="openResume" data-id="${r.id}">Details</button></div>`).join('')}</div>` : ''}
    ${questions.length ? `<div class="box"><h4>Application questions (${questions.length})</h4>${questions.map((q) => {
      const a = q.answer || q.prepared;
      let txt = a;
      try { txt = JSON.parse(a); } catch { /* plain text */ }
      if (Array.isArray(txt)) txt = txt.join(', ');
      else if (txt && typeof txt === 'object') txt = JSON.stringify(txt);
      return `<div class="q">${esc(q.title)}${q.required ? ' <span class="dim">*</span>' : ''}${a ? `<div class="a">${esc(txt)}</div>` : ''}</div>`;
    }).join('')}</div>` : ''}
    ${job.description ? `<div class="box"><h4>Description</h4><div class="pre">${esc(job.description)}</div></div>` : ''}`;
}

async function openResume(id) {
  S.drawer = { kind: 'resume', id, data: null };
  showDrawer();
  try {
    S.drawer.data = await api('/api/resume', { id });
  } catch (e) {
    S.drawer.error = e.message;
  }
  showDrawer();
}

function resumeDrawer() {
  const D = S.drawer;
  if (D.error) return `<div class="empty">${esc(D.error)}</div>`;
  if (!D.data) return '<div class="empty"><span class="spin"></span></div>';
  const r = D.data;
  const j = r.resume_json || {};
  const b = j.basics || {};
  const f = r.files || {};
  return `<h3>${esc(r.role || '(no title)')}</h3><div class="dim">${esc(r.company || '')} · ${esc(botName(r.platform))} · ${esc(r.profile || r.profile_name || '')}</div>
    <div class="row-btns" style="margin-top:10px">
      <button class="btn pri" data-act="openFile" data-id="${r.id}" data-what="pdf"${f.pdf ? '' : ' disabled title="Not on the bot computer"'}>${window.REMOTE ? 'View PDF' : 'Open PDF'}</button>
      <button class="btn" data-act="openFile" data-id="${r.id}" data-what="docx"${f.docx ? '' : ' disabled'}>${window.REMOTE ? 'Download Word' : 'Open Word'}</button>
      ${window.REMOTE ? '' : `<button class="btn" data-act="openFile" data-id="${r.id}" data-what="folder"${f.folder ? '' : ' disabled'}>Open folder</button>`}
      ${f.cover ? `<button class="btn" data-act="openFile" data-id="${r.id}" data-what="cover">Cover letter</button>` : ''}
      ${r.job_link ? `<a class="btn" href="${esc(r.job_link)}" target="_blank" rel="noopener">Job page ↗</a>` : ''}
      ${r.job_id ? `<button class="btn" data-act="openJob" data-p="${esc(r.platform)}" data-id="${esc(r.job_id)}" data-pr="${esc(r.profile_id)}">Job &amp; status</button>` : ''}
      <button class="btn" data-act="copyJson">Copy JSON</button>
      <button class="btn red" data-act="delResume" data-id="${r.id}">Remove from list</button></div>
    <div class="kv">${[['Bid status', STATUS_NAME[r.bot_status] || r.bot_status], ['Made', when(r.created_at)], ['Updated', when(r.updated_at)], ['Applied', when(r.applied_at)], ['AI', [r.ai_provider, r.ai_model].filter(Boolean).join(' · ')], ['Template', r.template], ['Location', r.location], ['Salary', r.salary], ['PDF', f.pdf || r.pdf_path], ['Source', r.source === 'supabase' ? 'Copied from Supabase' : 'Made by the bot']]
      .filter(([, v]) => v).map(([k, v]) => `<div>${k}</div><div${k === 'PDF' ? ' class="mono"' : ''}>${esc(v)}</div>`).join('')}</div>
    ${r.resume_json ? `<div class="box"><h4>Resume</h4><b>${esc(b.name || '')}</b> <span class="dim">${esc(b.label || '')}</span>
      ${b.summary ? `<p style="color:#cfd3de">${esc(b.summary)}</p>` : ''}
      ${(j.work || []).map((w) => `<div class="work"><b>${esc(w.position || '')} · ${esc(w.name || '')}</b><span class="dim">${esc([w.startDate, w.endDate || 'present'].filter(Boolean).join(' – '))}</span>
        <ul>${(w.highlights || []).map((h) => `<li>${esc(h)}</li>`).join('')}</ul></div>`).join('')}
      ${(j.skills || []).length ? `<div class="note">${(j.skills || []).map((s) => `<b>${esc(s.name || '')}</b>: ${esc((s.keywords || []).join(', '))}`).join('<br>')}</div>` : ''}</div>` : '<div class="box dim">No resume JSON saved for this one.</div>'}
    ${r.jd ? `<div class="box"><h4>Job description</h4><div class="pre">${esc(r.jd)}</div></div>` : ''}`;
}

function showDrawer() {
  const el = document.getElementById('drawer');
  el.hidden = !S.drawer;
  if (S.drawer) document.getElementById('drawerBody').innerHTML = S.drawer.kind === 'job' ? jobDrawer() : resumeDrawer();
}

// ---------- loading ----------

let jobTimer = null;
async function load(quiet = false) {
  try {
    if (!S.meta) S.meta = await api('/api/meta');
    if (S.tab === 'overview' || S.tab === 'bots') S.summary = await api('/api/summary');
    if (S.tab === 'jobs') S.jobs.data = await api('/api/jobs', { ...S.jobs.f, page: S.jobs.page });
    if (S.tab === 'resumes') S.resumes.data = await api('/api/resumes', { ...S.resumes.f, page: S.resumes.page });
  } catch (e) {
    if (!quiet) toast(e.message, 'err', 6000);
  }
  render();
}

function render() {
  document.querySelectorAll('#tabs button').forEach((b) => b.classList.toggle('on', b.dataset.tab === S.tab));
  const focus = document.activeElement?.dataset;
  const key = focus && (focus.jf || focus.rf);
  const pos = key ? document.activeElement.selectionStart : null;
  $app.innerHTML = { overview: viewOverview, jobs: viewJobs, resumes: viewResumes, bots: viewBots }[S.tab]();
  if (key) {
    const el = $app.querySelector(`[data-jf="${key}"],[data-rf="${key}"]`);
    if (el) {
      el.focus();
      if (pos != null && el.setSelectionRange) el.setSelectionRange(pos, pos);
    }
  }
}

function goTab(tab) {
  S.tab = tab;
  location.hash = tab;
  render();
  load();
}

// ---------- actions ----------

const actions = {
  gotoJobs: (el) => {
    S.jobs.f = { ...S.jobs.f, platform: el.dataset.p, profile: '', status: '', applied: '', ...JSON.parse(el.dataset.f || '{}') };
    S.jobs.page = 1;
    S.jobs.data = null;
    goTab('jobs');
  },
  gotoResumes: (el) => {
    const today = new Date().toISOString().slice(0, 10);
    S.resumes.f = { ...S.resumes.f, platform: el.dataset.p, from: today, to: '' };
    S.resumes.page = 1;
    S.resumes.data = null;
    goTab('resumes');
  },
  jobStatus: (el) => { S.jobs.f.status = el.dataset.s; S.jobs.page = 1; load(); },
  clearApplied: () => { S.jobs.f.applied = ''; S.jobs.page = 1; load(); },
  resStatus: (el) => { S.resumes.f.bot_status = el.dataset.s; S.resumes.page = 1; load(); },
  page: (el) => { S[el.dataset.k].page += Number(el.dataset.d); load(); window.scrollTo(0, 0); },
  openJob: (el) => openJob(el.dataset.p, el.dataset.id, el.dataset.pr),
  openResume: (el) => openResume(Number(el.dataset.id)),
  closeDrawer: () => { S.drawer = null; showDrawer(); },
  openFile: async (el) => {
    if (window.REMOTE) {   // the files are on the bot computer: download / view them here
      if (el.dataset.what === 'folder') return toast('Folders open only on the bot computer.', 'err');
      return window.open(`/api/file?${new URLSearchParams({ id: el.dataset.id, what: el.dataset.what })}`, '_blank');
    }
    try {
      await post('/api/resume/open', { id: Number(el.dataset.id), what: el.dataset.what });
    } catch (e) {
      toast(e.message, 'err');
    }
  },
  saveStatus: async () => {
    const D = S.drawer;
    try {
      await post('/api/job/status', { platform: D.p, id: D.id, profile: document.getElementById('dProfile').value, status: document.getElementById('dStatus').value, note: document.getElementById('dNote').value.trim() || null });
      toast('Status saved.', 'ok');
      D.pr = document.getElementById('dProfile').value;
      D.data = await api('/api/job', { platform: D.p, id: D.id });
      showDrawer();
      load(true);
    } catch (e) {
      toast(e.message, 'err');
    }
  },
  copyJson: async () => {
    await navigator.clipboard.writeText(JSON.stringify(S.drawer.data.resume_json || {}, null, 2));
    toast('Resume JSON copied.', 'ok');
  },
  delResume: async (el) => {
    if (!confirm('Remove this resume from the list? The PDF and Word files stay on your computer.')) return;
    try {
      await post('/api/resume/delete', { id: Number(el.dataset.id) });
      S.drawer = null;
      showDrawer();
      load();
    } catch (e) {
      toast(e.message, 'err');
    }
  },
  flag: async (el) => {
    try {
      const r = await post('/api/bot/flag', { platform: el.dataset.p, flag: el.dataset.f });
      if (S.summary) S.summary.running = r.running;
      render();
      toast({ pause: 'Pausing after the current step…', continue: 'Continuing.', stop: 'Stopping after the current job…', clear_stop: 'Stop cancelled.' }[el.dataset.f], 'ok');
    } catch (e) {
      toast(e.message, 'err');
    }
  },
  openApp: async (el) => {
    try {
      await post('/api/bot/open', { platform: el.dataset.p });
      toast('Opening the app…', 'ok');
    } catch (e) {
      toast(e.message, 'err');
    }
  }
};

document.addEventListener('click', (e) => {
  const tab = e.target.closest('#tabs button');
  if (tab) return goTab(tab.dataset.tab);
  if (e.target.id === 'drawer') return actions.closeDrawer();
  const el = e.target.closest('[data-act]');
  if (!el || el.disabled) return;
  if (el.tagName === 'BUTTON' && el.closest('tr.row')) e.stopPropagation();
  actions[el.dataset.act]?.(el);
});
document.addEventListener('input', (e) => {
  const el = e.target;
  if (el.dataset.jf === 'q' || el.dataset.rf === 'q') {
    const box = el.dataset.jf ? S.jobs : S.resumes;
    box.f.q = el.value;
    box.page = 1;
    clearTimeout(jobTimer);
    jobTimer = setTimeout(load, 300);
  }
});
document.addEventListener('change', (e) => {
  const el = e.target;
  if (el.dataset.jf && el.dataset.jf !== 'q') {
    S.jobs.f[el.dataset.jf] = el.value;
    if (el.dataset.jf === 'platform') S.jobs.f.profile = '';
    S.jobs.page = 1;
    load();
  } else if (el.dataset.jc) {
    S.jobs.f[el.dataset.jc] = el.checked ? '1' : '';
    S.jobs.page = 1;
    load();
  } else if (el.dataset.rf && el.dataset.rf !== 'q') {
    S.resumes.f[el.dataset.rf] = el.value;
    if (el.dataset.rf === 'platform') S.resumes.f.profile = '';
    S.resumes.page = 1;
    load();
  }
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && S.drawer) actions.closeDrawer(); });
document.getElementById('refresh').addEventListener('click', () => load());
if (window.REMOTE) document.getElementById('logout').hidden = false;
// signed out (session ended, dashboard restarted): back to the sign-in page
// what the bots do changes all the time: refresh every 15 s (not while you type or read a drawer)
setInterval(() => {
  if (document.getElementById('autoRefresh').checked && !S.drawer && !document.hidden && !document.activeElement?.matches('input,select,textarea')) load(true);
}, 15000);
window.addEventListener('hashchange', () => { const t = location.hash.slice(1); if (t && t !== S.tab) goTab(t); });

load();
