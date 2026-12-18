// Uses ChatGPT, DeepSeek or Claude in a normal browser tab, signed in with your own account, instead of an API:
// opens (or reuses) the chat tab, types the prompt, waits for the full answer and returns its text.
// Runs in the side panel, which stays alive for the minutes a long answer can take.
import { sleep } from './util.js';

export const CHAT_SITES = {
  deepseek: { name: 'DeepSeek', home: 'https://chat.deepseek.com/', match: ['https://chat.deepseek.com/*'] },
  chatgpt: { name: 'ChatGPT', home: 'https://chatgpt.com/', match: ['https://chatgpt.com/*', 'https://chat.openai.com/*'] },
  claude: { name: 'Claude', home: 'https://claude.ai/new', match: ['https://claude.ai/*'] }
};

async function waitComplete(tabId, timeout = 30000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    const t = await chrome.tabs.get(tabId).catch(() => null);
    if (!t) throw new Error('The chat tab was closed.');
    if (t.status === 'complete') return t;
    await sleep(300);
  }
  return chrome.tabs.get(tabId);
}

const call = async (tabId, method, ...args) => {
  const [res] = await chrome.scripting.executeScript({
    target: { tabId },
    func: (m, a) => (window.__abChat ? window.__abChat[m](...a) : null),
    args: [method, args]
  });
  return res?.result;
};

const inject = (tabId) => chrome.scripting.executeScript({ target: { tabId }, files: ['content/chat.js'] });

const squash = (s) => String(s || '').replace(/\s+/g, ' ').trim();

// ChatGPT: press a Copy button of the newest answer (number `i` in order of preference) and catch what
// it puts on the clipboard. Runs in the page's own world so the site's clipboard calls can be seen.
// The copy gives the answer as ChatGPT formats it, including all of a long JSON block that its code
// viewer only partly draws on screen.
async function clickCopy(tabId, i) {
  const [res] = await chrome.scripting.executeScript({
    target: { tabId },
    world: 'MAIN',
    args: [i],
    func: async (i) => {
      const pick = (sel) => [...document.querySelectorAll(sel)];
      const label = (b) => `${b.getAttribute('aria-label') || ''} ${b.getAttribute('data-testid') || ''} ${b.title || ''}`;
      // candidates, best first: the answer's own Copy button(s), then any other copy button (a code
      // block's), newest first; at most 6
      const turnBtns = pick('[data-testid="copy-turn-action-button"]').reverse();
      const others = pick('button, [role="button"]').filter((b) => /copy/i.test(label(b)) && !turnBtns.includes(b)).reverse();
      const cands = [...turnBtns, ...others].slice(0, 6);
      const btn = cands[i];
      if (!btn) return { count: cands.length, got: '' };
      let got = '';
      const cb = navigator.clipboard;
      const origText = cb && cb.writeText ? cb.writeText.bind(cb) : null;
      const origWrite = cb && cb.write ? cb.write.bind(cb) : null;
      const onCopy = (e) => {
        // the site's own data, or (a plain copy of a selection) the selected text
        const t = (e.clipboardData && e.clipboardData.getData('text/plain')) || String(window.getSelection() || '');
        if (t) got = t;
      };
      try {
        if (cb) {
          cb.writeText = (t) => {
            got = String(t);
            return origText ? origText(t).catch(() => {}) : Promise.resolve();
          };
          cb.write = async (items) => {
            try {
              for (const it of items || []) {
                if (it.types.includes('text/plain')) got = await (await it.getType('text/plain')).text();
              }
            } catch (e) {}
            return origWrite ? origWrite(items).catch(() => {}) : undefined;
          };
        }
        window.addEventListener('copy', onCopy);
        btn.click();
        for (let i = 0; i < 20 && !got; i++) await new Promise((r) => setTimeout(r, 100));
      } finally {
        if (cb) {
          cb.writeText = origText;
          cb.write = origWrite;
        }
        window.removeEventListener('copy', onCopy);
      }
      return { count: cands.length, got };
    }
  }).catch(() => [null]);
  return (res && res.result) || null;
}

// tries the Copy buttons in turn; reads the clipboard itself when the copy could not be caught
async function copyLastAnswer(tabId) {
  const before = (await call(tabId, 'paste').catch(() => '')) || '';
  let count = 0;
  for (let i = 0; i < 6; i++) {
    const r = await clickCopy(tabId, i);
    if (!r) break;
    count = r.count;
    if (i >= r.count) break;
    let text = r.got;
    if (!text) {
      await sleep(300);
      const c = (await call(tabId, 'paste').catch(() => '')) || '';
      if (c && c !== before) text = c;
    }
    if (text && /[{[]/.test(text)) return { text, count };
  }
  return { text: '', count };
}

// after a navigation is asked for, the tab can still report the old page as "complete" for a moment
async function waitNavigated(tabId, oldUrl, timeout = 5000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    const t = await chrome.tabs.get(tabId).catch(() => null);
    if (!t) return;
    if (t.status === 'loading' || (t.url && t.url !== oldUrl)) return;
    await sleep(150);
  }
}

/**
 * Sends `message` to the chat and returns the answer text.
 * @param {'deepseek'|'chatgpt'|'claude'} provider
 * @param {object} o  newChat: start a new conversation (false = continue the one in the tab, for fix rounds)
 *                    tabId: a chat tab from an earlier call; onStatus(text); signal: AbortSignal; returnTo: tab id
 *                    grab(): true once the user asks to take the answer as it is now
 */
export async function askChat(provider, message, { newChat = true, tabId = null, onStatus = () => {}, signal, returnTo = null, timeoutMin = 8, grab = () => false } = {}) {
  const site = CHAT_SITES[provider];
  if (!site) throw new Error('Unknown chat ' + provider);
  const check = () => {
    if (signal?.aborted) throw new Error('Stopped');
  };

  let tab = tabId ? await chrome.tabs.get(tabId).catch(() => null) : null;
  if (!tab) [tab] = await chrome.tabs.query({ url: site.match });
  if (!tab) tab = await chrome.tabs.create({ url: site.home, active: true });
  else if (newChat) {
    const oldUrl = tab.url;
    tab = await chrome.tabs.update(tab.id, { url: site.home, active: true });
    await waitNavigated(tab.id, oldUrl);
  }
  else tab = await chrome.tabs.update(tab.id, { active: true });
  await chrome.windows.update(tab.windowId, { focused: true }).catch(() => {});
  onStatus(`Opening ${site.name}…`);
  await waitComplete(tab.id);

  // wait for the chat box (or a sign-in page)
  let st = null;
  for (let i = 0; i < 60; i++) {
    check();
    await inject(tab.id).catch(() => {});
    st = await call(tab.id, 'state').catch(() => null);
    if (st?.ready) break;
    if (st?.loggedOut && i > 3) throw new Error(`Sign in to ${site.name} in the opened tab, then press Generate again.`);
    await sleep(700);
  }
  if (!st?.ready) throw new Error(`${site.name} did not show its chat box. Check the tab (sign in, close pop-ups) and try again.`);
  // a freshly loaded chat shows its box before its editor is ready to take text
  await sleep(1200);
  check();

  let before = st.count;
  await call(tab.id, 'overlay', true, `Bid Assistant is generating your application content with ${site.name}…`);
  try {
    onStatus(`Sending the prompt to ${site.name}…`);
    const sent = await call(tab.id, 'send', message);
    if (!sent?.ok) throw new Error(`Could not send the prompt to ${site.name} (${sent?.note || 'no response'}).`);
    if (Number.isInteger(sent.before)) before = sent.before; // counted on the page that really got the prompt
    const beforeSig = sent.beforeSig ?? st.sig ?? '';
    const head = squash(message).slice(0, 60);

    // the answer is complete once a new one exists, nothing is streaming and its length holds still
    const end = Date.now() + timeoutMin * 60000;
    let lastLen = -1;
    let still = 0;
    let started = false;
    let resent = 0;
    const sentAt = Date.now();
    while (Date.now() < end) {
      check();
      await sleep(1500);
      st = await call(tab.id, 'state').catch(() => null);
      if (!st) {
        await inject(tab.id).catch(() => {});
        continue;
      }
      // the user pressed "Use answer now": take whatever is on the page
      if (grab()) {
        started = true;
        break;
      }
      // an answer has started: more answers than before; or (ChatGPT) the last user message is our
      // prompt and an answer follows it; or the chat shows its Stop button; or the newest answer is a
      // different one than before sending. Any one of these is enough, as ChatGPT's markup changes.
      if (st.count > before || (st.answered && squash(st.lastUser).startsWith(head)) || st.generating || (st.length > 0 && st.sig !== beforeSig)) started = true;
      // the prompt is still in the chat box: it was not sent, send it again
      if (!started && resent < 3 && Date.now() - sentAt > 6000 * (resent + 1) && (await call(tab.id, 'pending', head).catch(() => false))) {
        resent++;
        onStatus(`The prompt was not sent; sending it again (${resent})…`);
        await call(tab.id, 'send', message).catch(() => null);
        continue;
      }
      if (!started) {
        onStatus(`${site.name} is thinking… (if the answer is already finished, press "Use answer now")`);
        continue;
      }
      onStatus(`${site.name} is writing… ${st.length.toLocaleString()} characters`);
      still = st.length === lastLen && !st.generating ? still + 1 : 0;
      lastLen = st.length;
      // length 0 = the answer's text could not be read from the page; once the chat has been quiet a
      // while, go on and take it through the Copy button
      if (still >= (provider === 'deepseek' ? 4 : 3) && (st.length > 0 || still >= 6)) break;
    }
    if (!started) throw new Error(`${site.name} did not answer in time.`);
    const ans = (await call(tab.id, 'lastAnswer').catch(() => null)) || {};
    // ChatGPT: the answer's Copy button gives the complete text; reading the page is the fallback
    let copyNote = '';
    if (provider === 'chatgpt') {
      onStatus('Copying the answer…');
      const copied = await copyLastAnswer(tab.id);
      if (copied.text && copied.text.length >= (ans.text || '').length * 0.6) return { text: copied.text, plain: copied.text, tabId: tab.id };
      copyNote = `copy buttons ${copied.count}`;
    }
    if (!ans.text) {
      // say what was seen, so a change on the chat site can be pinned down
      const seen = await call(tab.id, 'diag').catch(() => '');
      throw new Error(`Could not read ${site.name}'s answer (${[copyNote, seen].filter(Boolean).join('; ')}). Copy the answer in the chat and paste it into Resume_3J's JSON box, or press Generate again.`);
    }
    return { text: ans.text, plain: ans.plain, tabId: tab.id };
  } finally {
    await call(tab.id, 'overlay', false).catch(() => {});
    if (returnTo) await chrome.tabs.update(returnTo, { active: true }).catch(() => {});
  }
}
