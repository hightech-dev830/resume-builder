// Service worker: opens the side panel from the toolbar, runs "fill this page" for the page button and
// the side panel, notices when a filled tab reaches a thank-you page (marks the application applied),
// and refreshes the job feed on a timer.
import { fillTab, tabSucceeded, readJob } from './lib/fill.js';
import * as store from './lib/store.js';
import * as jobs from './lib/jobs.js';
import { keepAlive } from './lib/util.js';
import { nextRun } from './lib/schedule.js';

// the automatic job fetch: one alarm at the next scheduled time (Settings → Jobs → Auto fetch),
// set again after every run and whenever the settings are saved
async function scheduleJobs() {
  const s = await store.getSettings();
  const cache = await jobs.getCache();
  await chrome.alarms.clear('jobs');
  const when = nextRun(s.jobs, cache.fetchedAt);
  if (when) chrome.alarms.create('jobs', { when });
  await chrome.storage.local.set({ jobsNextRun: when || 0 });
  return when;
}

chrome.runtime.onInstalled.addListener(async () => {
  await chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
  await scheduleJobs();
});
chrome.runtime.onStartup.addListener(async () => {
  await chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
  await scheduleJobs();
});

const broadcast = (msg) => chrome.runtime.sendMessage(msg).catch(() => {});

// tabs filled for an application, watched for the confirmation page: { [tabId]: appId }
async function watch(tabId, appId) {
  const { watch: w = {} } = await chrome.storage.session.get('watch');
  w[tabId] = appId;
  await chrome.storage.session.set({ watch: w });
}

async function markApplied(appId, tabId) {
  const app = appId && (await store.getDoc('applications', appId));
  if (!app || app.status === 'applied') return null;
  const tab = tabId ? await chrome.tabs.get(tabId).catch(() => null) : null;
  const saved = await store.put('applications', { ...app, status: 'applied', appliedAt: Date.now(), applyUrl: app.applyUrl || tab?.url || '' });
  await store.markResumeRowApplied(app.resumeRowId, saved.appliedAt).catch((e) => console.warn('Supabase status not updated:', e));
  chrome.notifications.create(`applied-${appId}`, { type: 'basic', iconUrl: 'icons/icon128.png', title: 'Application submitted', message: `${app.title} at ${app.company} saved as applied.` });
  broadcast({ type: 'app:changed', id: appId });
  // a saved Jobright job you have now applied to: out of the saved list
  if (/^jobright:/.test(app.jobId || '') && (await jobs.removeJob(app.jobId))) broadcast({ type: 'jobs:changed' });
  return saved;
}

// the fill that is running, so the side panel can stop it or take the chat's answer now
let current = null;

async function runFill(tabId) {
  current?.ctl.abort(); // a new fill replaces one still running
  const run = { ctl: new AbortController(), grab: false };
  current = run;
  let res;
  try {
    res = await keepAlive(fillTab(tabId, { onLog: (text, level) => broadcast({ type: 'fill:log', text, level }), signal: run.ctl.signal, grab: () => run.grab }));
  } finally {
    if (current === run) current = null;
  }
  if (res.app) {
    if (res.status === 'success') await markApplied(res.app.id, tabId);
    else await watch(tabId, res.app.id);
  }
  broadcast({ type: 'fill:done', data: slim(res) });
  return slim(res);
}

// the page button only needs a summary (profiles and applications are large)
const slim = (r) => ({ ...r, profile: r.profile ? { id: r.profile.id, name: r.profile.name } : null, app: r.app ? { id: r.app.id, title: r.app.title, company: r.app.company } : null });

chrome.tabs.onUpdated.addListener(async (tabId, info) => {
  if (info.status !== 'complete') return;
  const { watch: w = {} } = await chrome.storage.session.get('watch');
  const appId = w[tabId];
  if (!appId) return;
  // give single-page apps a moment to show their thank-you message
  setTimeout(async () => {
    if (await tabSucceeded(tabId)) {
      await markApplied(appId, tabId);
      delete w[tabId];
      await chrome.storage.session.set({ watch: w });
      chrome.tabs.sendMessage(tabId, { type: 'fab:toast', text: 'Application submitted\nSaved as applied in Bid Assistant.' }).catch(() => {});
    }
  }, 2500);
});
chrome.tabs.onRemoved.addListener(async (tabId) => {
  const { watch: w = {} } = await chrome.storage.session.get('watch');
  if (w[tabId]) {
    delete w[tabId];
    await chrome.storage.session.set({ watch: w });
  }
});

chrome.alarms.onAlarm.addListener(async (a) => {
  if (a.name !== 'jobs') return;
  try {
    if (await store.getSession()) {
      const s = await store.getSettings();
      broadcast({ type: 'jobs:progress', text: 'Auto fetch: fetching new jobs…' });
      await keepAlive(jobs.refresh(s, (text) => broadcast({ type: 'jobs:progress', text })));
      broadcast({ type: 'jobs:changed' });
    }
  } catch (e) {
    console.warn('Job refresh failed:', e);
  } finally {
    await scheduleJobs();
  }
});

// "Jobright: save latest jobs": the signed-in Jobright tab does the work (content/jobright.js); its progress
// is kept here so the side panel shows it after reopening
const JOBRIGHT_URL = 'https://jobright.ai/jobs/recommend';
async function jobrightTab() {
  const tabs = await chrome.tabs.query({ url: 'https://jobright.ai/*' });
  const tab = tabs.find((t) => /\/jobs\/recommend/.test(t.url || '')) || tabs[0];
  return tab || null;
}
const tabLoaded = (tabId) => new Promise((resolve) => {
  const done = () => {
    chrome.tabs.onUpdated.removeListener(on);
    clearTimeout(timer);
    resolve();
  };
  const on = (id, info) => id === tabId && info.status === 'complete' && done();
  const timer = setTimeout(done, 30000);
  chrome.tabs.onUpdated.addListener(on);
});
const setJobrightRun = (r) => chrome.storage.session.set({ jobrightRun: r }).catch(() => {});

const handlers = {
  'jobright:start': async (msg) => {
    let tab = await jobrightTab();
    // (re)loaded, so the page's job data is seen from its first list
    if (tab && /\/jobs\/recommend/.test(tab.url || '')) await chrome.tabs.reload(tab.id);
    else if (tab) await chrome.tabs.update(tab.id, { url: JOBRIGHT_URL });
    else tab = await chrome.tabs.create({ url: JOBRIGHT_URL, active: false });
    await tabLoaded(tab.id);
    const known = await jobs.jobrightKnown();
    await setJobrightRun({ running: true, saved: 0, max: msg.max || 1000, note: 'Starting…', tabId: tab.id, at: Date.now() });
    let ok = false;
    for (let i = 0; i < 10 && !ok; i++) {
      ok = await chrome.tabs.sendMessage(tab.id, { type: 'jobright:start', max: msg.max || 1000, known }).then(() => true, () => false);
      if (!ok) await new Promise((r) => setTimeout(r, 1000));
    }
    if (!ok) {
      await setJobrightRun({ running: false, note: 'Could not start on the Jobright tab: reload the extension and the Jobright tab, then try again.' });
      throw new Error('Could not start on the Jobright tab: reload the extension and the Jobright tab, then try again.');
    }
    if (/\/(login|signin|sign-in)/i.test((await chrome.tabs.get(tab.id)).url || '')) throw new Error('Sign in to Jobright in that tab first, then start again.');
    return { tabId: tab.id };
  },
  'jobright:stop': async () => {
    const { jobrightRun: r } = await chrome.storage.session.get('jobrightRun');
    if (r?.tabId) await chrome.tabs.sendMessage(r.tabId, { type: 'jobright:stop' }).catch(() => {});
    return true;
  },
  'jobright:batch': async (msg) => {
    const r = await jobs.addJobright(msg.jobs);
    broadcast({ type: 'jobs:changed' });
    return r;
  },
  'jobright:progress': async (msg, sender) => {
    await setJobrightRun({ running: true, saved: msg.saved, blocked: msg.blocked, marked: msg.marked, noLink: msg.noLink, max: msg.max, note: msg.note || '', fields: msg.fields || '', tabId: sender.tab?.id, at: Date.now() });
  },
  'jobright:done': async (msg, sender) => {
    await setJobrightRun({ running: false, saved: msg.saved, blocked: msg.blocked, marked: msg.marked, noLink: msg.noLink, max: msg.max, stopped: msg.stopped, fields: msg.fields || '', tabId: sender.tab?.id, at: Date.now(),
      note: `${msg.stopped ? 'Stopped' : 'Done'}: ${msg.saved} saved, ${msg.marked} marked "Already Applied"${msg.blocked ? `, ${msg.blocked} LinkedIn / Indeed / iCIMS left out` : ''}${msg.noLink ? `, ${msg.noLink} without their original link (they open on Jobright)` : ''}.` });
    chrome.notifications.create('jobright-done', { type: 'basic', iconUrl: 'icons/icon128.png', title: 'Jobright jobs saved', message: `${msg.saved} jobs saved${msg.stopped ? ' (stopped)' : ''}.` });
  },
  'fill:sender': (msg, sender) => runFill(sender.tab.id),
  'fill:tab': async (msg) => {
    const tabId = msg.tabId || (await chrome.tabs.query({ active: true, lastFocusedWindow: true }))[0]?.id;
    if (!tabId) throw new Error('No tab to fill.');
    return runFill(tabId);
  },
  'fill:stop': () => {
    current?.ctl.abort();
    return !!current;
  },
  'fill:grab': () => {
    if (current) current.grab = true;
    return !!current;
  },
  'job:read': async (msg) => {
    const tabId = msg.tabId || (await chrome.tabs.query({ active: true, lastFocusedWindow: true }))[0]?.id;
    return readJob(tabId);
  },
  'app:applied': (msg) => markApplied(msg.id, msg.tabId),
  'jobs:schedule': () => scheduleJobs(),
  'jobs:refresh': async () => {
    const s = await store.getSettings();
    const cache = await keepAlive(jobs.refresh(s, (text) => broadcast({ type: 'jobs:progress', text })));
    broadcast({ type: 'jobs:changed' });
    return { count: cache.items.length, report: cache.report };
  }
};

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  const h = handlers[msg?.type];
  if (!h) return false;
  Promise.resolve()
    .then(() => h(msg, sender))
    .then((data) => sendResponse({ ok: true, data }))
    .catch((err) => sendResponse({ ok: false, error: err.message || String(err) }));
  return true;
});
