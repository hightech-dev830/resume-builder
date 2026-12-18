// When the job feed fetches new jobs by itself (Settings → Jobs → Auto fetch):
//   off       never (only the ↻ button)
//   interval  every N hours after the last fetch
//   times     at set times of day on this computer's clock, e.g. "08:00, 12:00, 18:00"
// Optionally on weekdays (Mon-Fri) only. Pure functions, so they can be tested without Chrome.

export const AUTO_MODES = [['off', 'Off (only the ↻ button)'], ['interval', 'Every few hours'], ['times', 'At set times of day']];

/** "8, 12:30, 18:00" -> minutes after midnight, sorted, no duplicates; bad entries are left out */
export function parseTimes(text) {
  const out = new Set();
  for (const part of String(text || '').split(/[\s,;]+/)) {
    const m = /^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$/i.exec(part.trim());
    if (!m) continue;
    let h = Number(m[1]);
    const min = Number(m[2] || 0);
    const ap = (m[3] || '').toLowerCase();
    if (ap === 'pm' && h < 12) h += 12;
    if (ap === 'am' && h === 12) h = 0;
    if (h > 23 || min > 59) continue;
    out.add(h * 60 + min);
  }
  return [...out].sort((a, b) => a - b);
}

export const formatTimes = (mins) => mins.map((m) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`).join(', ');

const weekday = (d) => d.getDay() >= 1 && d.getDay() <= 5;

/**
 * Time (ms) of the next automatic fetch, or null when it is off.
 * @param {object} jobs     settings.jobs: autoMode, refreshHours, autoTimes, autoWeekdays
 * @param {number} lastFetch  when the jobs were last fetched (0 = never)
 */
export function nextRun(jobs, lastFetch = 0, now = Date.now()) {
  const mode = jobs.autoMode || 'interval';
  if (mode === 'off') return null;
  if (mode === 'interval') {
    const hours = Math.max(1, Number(jobs.refreshHours) || 6);
    let t = Math.max((lastFetch || 0) + hours * 3600000, now + 60000);
    // weekdays only: a run that would fall on a weekend waits for Monday morning
    if (jobs.autoWeekdays) {
      const d = new Date(t);
      while (!weekday(d)) {
        d.setDate(d.getDate() + 1);
        d.setHours(0, 5, 0, 0);
      }
      t = d.getTime();
    }
    return t;
  }
  const times = parseTimes(jobs.autoTimes);
  if (!times.length) return null;
  const start = new Date(now);
  for (let day = 0; day < 8; day++) {
    const d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + day);
    if (jobs.autoWeekdays && !weekday(d)) continue;
    for (const m of times) {
      const t = new Date(d.getFullYear(), d.getMonth(), d.getDate(), Math.floor(m / 60), m % 60).getTime();
      if (t > now + 30000) return t;
    }
  }
  return null;
}
