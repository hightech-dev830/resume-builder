import { test } from 'node:test';
import assert from 'node:assert/strict';
import { isBlocked } from '../lib/jobs.js';

test('LinkedIn, Indeed and iCIMS postings are blocked', () => {
  assert.equal(isBlocked({ url: 'https://www.linkedin.com/jobs/view/123' }), true);
  assert.equal(isBlocked({ url: 'https://himalayas.app/x', applyUrl: 'https://www.indeed.com/viewjob?jk=1' }), true);
  assert.equal(isBlocked({ applyUrl: 'https://careers-acme.icims.com/jobs/1234/job' }), true);
  assert.equal(isBlocked({ url: 'https://x.com', platform: 'iCIMS' }), true);
  assert.equal(isBlocked({ url: 'https://job-boards.greenhouse.io/acme/jobs/1' }), false);
  assert.equal(isBlocked({ url: 'https://notlinkedin.company.com/jobs/1' }), false);
});

test('repeated jobs are listed once', async () => {
  const { uniqueJobs } = await import('../lib/jobs.js');
  const jobs = [
    { id: 'a', company: 'Bjak Inc.', title: 'Lead Engineer (Remote)', url: 'https://himalayas.app/companies/bjak/jobs/lead-1' },
    { id: 'b', company: 'Bjak', title: 'Lead Engineer', url: 'https://remotive.com/job/9' },                                // same company + title
    { id: 'c', company: 'Kpler', title: 'Solution Engineer II', applyUrl: 'https://jobs.lever.co/kpler/1f2e3d' },
    { id: 'd', company: 'Kpler SAS', title: 'Solutions Engineer 2', applyUrl: 'https://jobs.lever.co/kpler/1f2e3d/apply' }, // same apply link
    { id: 'e', company: 'Acme', title: 'Backend Engineer', applyUrl: 'https://acme.com/careers' },
    { id: 'f', company: 'Acme', title: 'Frontend Engineer', applyUrl: 'https://acme.com/careers' },                       // general careers page: kept
    { id: 'g', company: 'Bjak', title: 'Lead Engineer - Payments', url: 'https://himalayas.app/companies/bjak/jobs/lead-2' } // a different job
  ];
  assert.deepEqual(uniqueJobs(jobs).map((j) => j.id), ['a', 'c', 'e', 'f', 'g']);
});
