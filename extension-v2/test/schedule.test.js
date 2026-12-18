import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseTimes, nextRun } from '../lib/schedule.js';

test('times of day are read in several forms', () => {
  assert.deepEqual(parseTimes('18:00, 8, 12:30; 7pm, 12am, 25:00, x'), [0, 480, 750, 1080, 1140]);
});

test('next automatic fetch', () => {
  const at = (y, mo, d, h, mi = 0) => new Date(y, mo - 1, d, h, mi).getTime();
  const wed10 = at(2026, 12, 16, 10); // a Wednesday
  const times = { autoMode: 'times', autoTimes: '08:00, 12:00, 18:00' };
  assert.equal(nextRun(times, 0, wed10), at(2026, 12, 16, 12));
  assert.equal(nextRun(times, 0, at(2026, 12, 16, 19)), at(2026, 12, 17, 8));            // tomorrow morning
  assert.equal(nextRun({ ...times, autoWeekdays: true }, 0, at(2026, 12, 18, 19)), at(2026, 12, 21, 8)); // Fri evening -> Mon
  assert.equal(nextRun({ autoMode: 'off' }, 0, wed10), null);
  assert.equal(nextRun({ autoMode: 'interval', refreshHours: 6 }, wed10 - 3600000, wed10), wed10 + 5 * 3600000);
  assert.equal(nextRun({ autoMode: 'interval', refreshHours: 6 }, 0, wed10), wed10 + 60000); // never fetched: soon
});
