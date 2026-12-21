import { test } from 'node:test';
import assert from 'node:assert/strict';

// chrome.storage.local in memory
const mem = {};
globalThis.chrome = {
  storage: { local: {
    get: async (keys) => Object.fromEntries((Array.isArray(keys) ? keys : [keys]).filter((k) => k in mem).map((k) => [k, structuredClone(mem[k])])),
    set: async (o) => Object.assign(mem, structuredClone(o))
  } },
  runtime: { getURL: (x) => x }
};
const jobs = await import('../lib/jobs.js');

const jr = (id, link, extra = {}) => ({ jobId: id, title: `Engineer ${id}`, company: 'Acme', location: 'Remote', workModel: 'Remote', posted: '2026-12-18 10:00:00', link, jobrightUrl: `https://jobright.ai/jobs/info/${id}`, ...extra });

test('Jobright jobs: own store, moved from the job feed, never saved twice, removed when applied', async () => {
  // an older version kept them in the job feed cache
  mem.jobs = { v: 2, fetchedAt: 1, items: [{ id: 'jobright:old1', source: 'jobright', title: 'Old', postedAt: 5 }, { id: 'greenhouse:1', source: 'greenhouse', title: 'GH', postedAt: 6 }] };
  let store = await jobs.getJobright();
  assert.deepEqual(store.items.map((j) => j.id), ['jobright:old1']);
  assert.deepEqual(mem.jobs.items.map((j) => j.id), ['greenhouse:1']);

  const r = await jobs.addJobright([
    jr('a1', 'https://job-boards.greenhouse.io/acme/jobs/1'),
    jr('a2', 'https://www.linkedin.com/jobs/view/2'), // left out
    jr('a3', '', { workModel: 'Hybrid' }) // no original link: opens on Jobright
  ]);
  assert.equal(r.added, 2);
  store = await jobs.getJobright();
  const a3 = store.items.find((j) => j.id === 'jobright:a3');
  assert.equal(a3.url, 'https://jobright.ai/jobs/info/a3');
  assert.equal(a3.workMode, 'Hybrid');
  assert.equal(store.items.find((j) => j.id === 'jobright:a1').url, 'https://job-boards.greenhouse.io/acme/jobs/1');

  assert.equal(await jobs.removeJob('jobright:a1'), true);
  assert.equal((await jobs.addJobright([jr('a1', 'https://job-boards.greenhouse.io/acme/jobs/1')])).added, 0); // applied: not saved again
  store = await jobs.getJobright();
  assert.deepEqual(store.items.map((j) => j.id).sort(), ['jobright:a3', 'jobright:old1']);
  assert.ok((await jobs.jobrightKnown()).includes('a1'));
  assert.equal(mem.jobs.items.length, 1); // the job feed is untouched
});
