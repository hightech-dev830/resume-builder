// Jobright (jobright.ai/jobs/recommend), started from the side panel ("Jobright: save latest jobs").
// In YOUR signed-in Jobright tab, one job card after the other:
//   1. reads the job (title, company, place, salary, and its original job link from the data the page loaded)
//   2. sends it to the extension, which saves it unless it is a LinkedIn / Indeed / iCIMS job
//   3. opens the card's "..." menu and presses "Already Applied", so Jobright stops showing it
// It scrolls for more cards and stops at the number asked for (1000), when no new cards come, or on Stop.
(() => {
  if (window.__abJr) return;
  const clean = (t) => String(t || '').replace(/\s+/g, ' ').trim();
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const BLOCKED = /(^|[/.])(linkedin\.com|indeed\.com|icims\.com)([/:?#]|$)/i;
  const data = new Map(); // jobId -> job data from the page's own responses
  let fields = '';

  // the job link in Jobright's data: the original posting, never a Jobright page or a picture
  const LINK_KEY = /^(apply|original|origin|external|source|job|redirect|company[_-]?job)[_-]?(url|link|uri)$|^apply[_-]?(link|url)s?$|^url$|^link$/i;
  function linkIn(o, depth = 0) {
    if (!o || typeof o !== 'object' || depth > 3) return '';
    const urls = [];
    for (const [k, v] of Object.entries(o)) {
      if (typeof v === 'string' && /^https?:\/\//.test(v) && LINK_KEY.test(k) && !/jobright\.ai|\.(png|jpe?g|svg|webp|gif)(\?|$)|licdn\.com\/dms/i.test(v)) urls.push([k, v]);
    }
    const best = urls.find(([k]) => /apply|original|origin|external|source/i.test(k)) || urls[0];
    if (best) return best[1];
    for (const v of Object.values(o)) {
      if (v && typeof v === 'object' && !Array.isArray(v)) {
        const u = linkIn(v, depth + 1);
        if (u) return u;
      }
    }
    return '';
  }

  function collect(o, depth = 0) {
    if (!o || typeof o !== 'object' || depth > 9) return;
    if (Array.isArray(o)) return o.forEach((x) => collect(x, depth + 1));
    const jr = o.jobResult && typeof o.jobResult === 'object' ? o.jobResult : o.jobId && (o.jobTitle || o.title) ? o : null;
    if (jr?.jobId) {
      if (!fields) fields = Object.keys(jr).slice(0, 80).join(', ');
      const prev = data.get(jr.jobId) || {};
      data.set(jr.jobId, {
        id: jr.jobId,
        title: jr.jobTitle || jr.title || prev.title,
        company: o.companyResult?.companyName || jr.companyName || jr.company || prev.company || '',
        location: jr.jobLocation || prev.location || '',
        workModel: jr.workModel || (jr.isRemote ? 'Remote' : '') || prev.workModel || '',
        posted: jr.publishTime || prev.posted || '',
        salary: jr.salaryDesc || prev.salary || '',
        type: jr.employmentType || prev.type || '',
        seniority: jr.jobSeniority || prev.seniority || '',
        summary: [jr.jobSummary, ...(Array.isArray(jr.coreResponsibilities) ? jr.coreResponsibilities : [])].filter((x) => typeof x === 'string').join('\n') || prev.summary || '',
        link: linkIn(jr) || linkIn(o.applyInfo || o.apply || {}) || prev.link || ''
      });
      return;
    }
    for (const v of Object.values(o)) if (v && typeof v === 'object') collect(v, depth + 1);
  }
  window.addEventListener('message', (e) => {
    if (e.source === window && e.data?.__abJr) collect(e.data.payload);
  });

  // ---------- the job cards ----------

  const visible = (el) => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const APPLY = /^apply( with autofill| now)?$/i;
  function applyButtons() {
    let list = [...document.querySelectorAll('button, a, [role="button"]')].filter((b) => APPLY.test(clean(b.innerText)) && visible(b));
    if (!list.length) list = [...document.querySelectorAll('span, div')].filter((b) => APPLY.test(clean(b.innerText)) && !b.children.length && visible(b));
    return list;
  }
  // a card = the largest box around one Apply button that holds no other Apply button
  function cards() {
    const btns = applyButtons();
    const set = new Set(btns);
    const count = (el) => btns.filter((b) => el.contains(b)).length;
    const out = [];
    for (const b of btns) {
      let c = b;
      while (c.parentElement && c.parentElement !== document.body && count(c.parentElement) === 1) c = c.parentElement;
      if (!out.includes(c) && !set.has(c)) out.push(c);
    }
    return out;
  }

  function readCard(card) {
    const html = card.outerHTML;
    const id = /jobs\/info\/([0-9a-f]{24})/i.exec(html)?.[1] || /\b([0-9a-f]{24})\b/i.exec(html)?.[1] || '';
    const titleEl = card.querySelector('h1, h2, h3, [class*="job-title" i], [class*="jobTitle" i], [class*="title" i]');
    const title = clean(titleEl?.innerText).split('\n')[0];
    let d = id && data.get(id);
    if (!d && title) {
      const hits = [...data.values()].filter((x) => clean(x.title) === title);
      if (hits.length === 1) d = hits[0];
    }
    const lines = String(card.innerText || '').split('\n').map(clean).filter(Boolean);
    const at = lines.indexOf(title);
    const companyLine = at >= 0 ? lines[at + 1] || '' : '';
    const text = lines.join('\n');
    const job = {
      jobId: d?.id || id,
      title: d?.title || title,
      company: d?.company || clean(card.querySelector('[class*="company" i]')?.innerText) || companyLine.split(' / ')[0],
      location: d?.location || lines.find((l) => /united states|remote|, [A-Z]{2}\b/i.test(l) && l.length < 60) || '',
      workModel: d?.workModel || (lines.find((l) => /^(remote|hybrid|on-?site)$/i.test(l)) || ''),
      posted: d?.posted || '',
      postedText: lines.find((l) => /\b(minutes?|hours?|days?) ago\b/i.test(l)) || '',
      salary: d?.salary || lines.find((l) => /\$\s?\d/.test(l)) || '',
      type: d?.type || lines.find((l) => /^(full-time|part-time|contract|internship|temporary)$/i.test(l)) || '',
      seniority: d?.seniority || '',
      summary: d?.summary || text.slice(0, 1500),
      link: d?.link || ''
    };
    job.jobrightUrl = job.jobId ? `https://jobright.ai/jobs/info/${job.jobId}` : '';
    return job.title ? job : null;
  }

  // ---------- "..." menu -> "Already Applied" ----------

  function realClick(el) {
    const r = el.getBoundingClientRect();
    const o = { bubbles: true, cancelable: true, composed: true, view: window, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 };
    for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup']) el.dispatchEvent(new (t.startsWith('pointer') ? PointerEvent : MouseEvent)(t, o));
    el.click();
  }
  function menuButton(card, applyBtn) {
    const cr = card.getBoundingClientRect();
    const cands = [...card.querySelectorAll('button, [role="button"], [class*="more" i], [class*="ellipsis" i], [class*="dots" i], [aria-label]')]
      .filter((el) => visible(el) && el !== applyBtn && !el.contains(applyBtn))
      .filter((el) => {
        const t = clean(el.innerText);
        const label = `${el.getAttribute('aria-label') || ''} ${el.className?.baseVal ?? el.className ?? ''}`;
        return /^(\.\.\.|…|⋯|⋮)$/.test(t) || /more|ellipsis|dots|option|menu/i.test(label);
      });
    if (cands.length) return cands.sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top)[0];
    // no label: the small icon button nearest the card's top-right corner
    const icons = [...card.querySelectorAll('button, [role="button"], svg')].filter((el) => {
      const r = el.getBoundingClientRect();
      return visible(el) && r.width < 48 && r.height < 48 && !clean(el.innerText) && r.top < cr.top + cr.height / 3;
    });
    return icons.sort((a, b) => b.getBoundingClientRect().right - a.getBoundingClientRect().right)[0] || null;
  }
  async function alreadyApplied(card) {
    const btn = menuButton(card, applyButtons().find((b) => card.contains(b)));
    if (!btn) return false;
    realClick(btn.closest('button, [role="button"]') || btn);
    for (let i = 0; i < 10; i++) {
      await sleep(200);
      const item = [...document.querySelectorAll('li, [role="menuitem"], button, div, span')]
        .find((el) => /^already applied$/i.test(clean(el.innerText)) && visible(el) && !el.querySelector('li, [role="menuitem"]'));
      if (item) {
        realClick(item.closest('li, [role="menuitem"], button') || item);
        await sleep(700);
        return true;
      }
    }
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    return false;
  }

  function scrollMore(card) {
    let el = card?.parentElement;
    while (el && el !== document.body) {
      const s = getComputedStyle(el);
      if (/(auto|scroll)/.test(s.overflowY) && el.scrollHeight > el.clientHeight + 20) {
        el.scrollTop = el.scrollHeight;
        break;
      }
      el = el.parentElement;
    }
    window.scrollTo(0, document.documentElement.scrollHeight);
  }

  // ---------- the run ----------

  let stop = false;
  let running = false;
  const send = (msg) => chrome.runtime.sendMessage(msg).catch(() => {});

  async function run({ max = 1000, known = [] }) {
    if (running) return;
    running = true;
    stop = false;
    const seen = new Set(known);
    const marked = new Set();
    const st = { saved: 0, skipped: 0, blocked: 0, marked: 0, noLink: 0 };
    let batch = [];
    const flush = async () => {
      if (batch.length) await send({ type: 'jobright:batch', jobs: batch });
      batch = [];
    };
    const progress = (note = '') => send({ type: 'jobright:progress', ...st, max, note, fields });
    progress('Reading Jobright…');
    await sleep(2500);
    let idle = 0;
    let last = null;
    try {
      while (!stop && st.saved < max) {
        const list = cards().filter((c) => !c.dataset.abJr);
        if (!list.length) {
          if (++idle > 8) break;
          scrollMore(last);
          progress('Loading more jobs…');
          await sleep(2000);
          continue;
        }
        idle = 0;
        for (const card of list) {
          if (stop || st.saved >= max) break;
          card.dataset.abJr = '1';
          last = card;
          card.scrollIntoView({ block: 'center' });
          await sleep(250);
          const j = readCard(card);
          if (!j) continue;
          const key = j.jobId || `${j.title}|${j.company}`;
          if (!seen.has(key)) {
            seen.add(key);
            if (j.link && BLOCKED.test(j.link)) st.blocked++;
            else {
              if (!j.link) st.noLink++;
              batch.push(j);
              st.saved++;
            }
          } else st.skipped++;
          // hide it in Jobright, once per job
          if (!marked.has(key) && (await alreadyApplied(card))) {
            marked.add(key);
            st.marked++;
          }
          if (batch.length >= 10) await flush();
          progress();
          await sleep(500);
        }
      }
    } finally {
      await flush();
      running = false;
      send({ type: 'jobright:done', ...st, max, stopped: stop, fields });
    }
  }

  window.__abJr = { run, stop: () => { stop = true; }, state: () => ({ running, jobs: data.size, fields }) };
  chrome.runtime.onMessage.addListener((msg, sender, reply) => {
    if (msg?.type === 'jobright:start') {
      run(msg);
      reply({ ok: true });
    } else if (msg?.type === 'jobright:stop') {
      stop = true;
      reply({ ok: true });
    } else if (msg?.type === 'jobright:state') reply({ ok: true, data: window.__abJr.state() });
  });
})();
