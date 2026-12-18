import { test } from 'node:test';
import assert from 'node:assert/strict';
import { relevance, setRoleScores, SCORES } from '../lib/roles.js';

test('your own % and order change relevance; [] restores the defaults', async () => {
  const roles = await import('../lib/roles.js');
  assert.equal(relevance('Senior Data Engineer').pct, 85);
  setRoleScores([['data', 100], ['software', 90], ['bogus', 5]]);
  assert.equal(relevance('Senior Data Engineer').pct, 100);
  assert.equal(relevance('Senior Software Engineer').pct, 90);
  assert.deepEqual(roles.ORDER.slice(0, 3), ['data', 'software', 'ai']);
  setRoleScores([]);
  assert.equal(SCORES.data, 85);
  assert.equal(roles.ORDER[0], 'software');
});
