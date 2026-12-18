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

const handlers = {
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
