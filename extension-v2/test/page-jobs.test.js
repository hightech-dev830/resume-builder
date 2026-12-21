import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.chrome ??= { storage: { local: { get: async () => ({}), set: async () => {} } }, runtime: { getURL: (x) => x } };
const { isJobLink } = await import('../lib/jobs.js');

test('job posting links on pages you add', () => {
  for (const u of [
    'https://zebra.wd501.myworkdayjobs.com/en-US/Zebra_careers/job/Lincolnshire-Illinois/Cloud-Engineering--Advanced_JR101889',
    'https://jobright.ai/jobs/info/6762a1b2c3d4e5f6a7b8c9d0',
    'https://job-boards.greenhouse.io/anthropic/jobs/4020305008',
    'https://jobs.ashbyhq.com/NormalComputing/468572cb-828e-4350-84b0-f49eae30c0ec',
    'https://jobs.lever.co/palantir/3a1b2c3d-1111-2222-3333-444455556666',
    'https://example.com/careers/senior-engineer-12345'
  ]) assert.equal(isJobLink(u), true, u);
  for (const u of ['https://www.linkedin.com/jobs/view/123456789', 'https://careers-acme.icims.com/jobs/12345/job', 'https://jobright.ai/jobs', 'https://example.com/about'])
    assert.equal(isJobLink(u), false, u);
});
