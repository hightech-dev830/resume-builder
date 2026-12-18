import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.chrome ??= { storage: { local: { get: async () => ({}), set: async () => {} } }, runtime: { getURL: (x) => x } };
const { workMode, officeInText } = await import('../lib/jobs.js');

test('the board workplace type wins over its remote flag (Ashby Hybrid has isRemote=true)', () => {
  assert.equal(workMode('Mountain View, CA Hardware Engineer', true, 'Hybrid'), 'Hybrid');
  assert.equal(workMode('New York, NY', false, 'OnSite'), 'Onsite');
  assert.equal(workMode('United States', true, 'Remote'), 'Remote');
  assert.equal(workMode('Remote - US', undefined, ''), 'Remote');
  assert.equal(workMode('Remote (Hybrid) Austin', true, ''), 'Hybrid');
});

test('office days in the description', () => {
  assert.equal(officeInText('Hybrid: 3 days a week in the office, in Mountain View, New York or London.'), true);
  assert.equal(officeInText('You will be in the office 2 days per week.'), true);
  assert.equal(officeInText('This is a fully remote role. We use hybrid cloud infrastructure.'), false);
  assert.equal(officeInText('Experience with hybrid cloud and Kubernetes.'), false);
});
