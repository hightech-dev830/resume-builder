// Injected into chatgpt.com / chat.deepseek.com / claude.ai while a resume is being generated.
// Types the prompt into the chat box, sends it, and reads the newest answer back.
// lib/chat.js drives it from the side panel; the sites change their markup now and then, so every
// lookup has a generic fallback (largest text box, last markdown block).
(() => {
  // a newer copy replaces an older one left in the page by an earlier version of the extension
  const VERSION = 6;
  if (window.__abChat?.v === VERSION) return;

  const host = location.host;
  const site = /chatgpt\.com|chat\.openai\.com/.test(host) ? 'chatgpt' : /deepseek\.com/.test(host) ? 'deepseek' : /claude\.ai/.test(host) ? 'claude' : 'other';
  const visible = (el) => {
    if (!el || !el.isConnected) return false;
    const r = el.getBoundingClientRect();
    return r.width > 2 && r.height > 2 && getComputedStyle(el).visibility !== 'hidden';
  };
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

  function composer() {
    const known = site === 'chatgpt'
      ? ['#prompt-textarea', 'div[contenteditable="true"].ProseMirror', 'textarea[name="prompt-textarea"]']
      : site === 'deepseek' ? ['textarea#chat-input', 'textarea[placeholder]']
      : site === 'claude' ? ['div[contenteditable="true"].ProseMirror', 'div[contenteditable="true"]'] : [];
    for (const sel of known) {
      const el = $$(sel).find(visible);
      if (el) return el;
    }
    // fallback: the biggest visible text box
    return $$('textarea, [contenteditable="true"]').filter(visible)
      .sort((a, b) => b.getBoundingClientRect().width - a.getBoundingClientRect().width)[0] || null;
  }

  // ChatGPT changes its markup: try each known way to mark a turn and keep the one that finds the most
  const topLevel = (els) => els.filter((el) => !els.some((o) => o !== el && o.contains(el)));
  const best = (...sets) => sets.reduce((a, b) => (b.length > a.length ? b : a), []);
  function gptTurns(role) {
    const found = best(
      topLevel($$(`[data-message-author-role="${role}"]`)),
      topLevel($$(`[data-turn="${role}"]`)),
      role === 'assistant' ? topLevel($$('.markdown')) : []
    );
    if (found.length) return found;
    // last resort: the conversation's turns alternate you / ChatGPT
    const turns = topLevel($$('[data-testid^="conversation-turn"], main article'));
    return turns.filter((_, i) => (turns.length - 1 - i) % 2 === (role === 'assistant' ? 0 : 1));
  }

  // what each way of finding messages sees, for the error message when an answer cannot be read
  function diag() {
    const n = (sel) => $$(sel).length;
    return `roles ${n('[data-message-author-role]')}, turns ${n('[data-turn]')}, markdown ${n('.markdown')}, articles ${n('[data-testid^="conversation-turn"], main article')}, code ${n('pre, code, .cm-content')}`;
  }

  // reads the clipboard by pasting it into a hidden box (the extension has the clipboardRead permission)
  function paste() {
    const ta = document.createElement('textarea');
    ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
    document.documentElement.appendChild(ta);
    ta.focus();
    let ok = false;
    try {
      ok = document.execCommand('paste');
    } catch (e) {}
    const text = ta.value;
    ta.remove();
    return ok ? text : '';
  }

  function answers() {
    if (site === 'chatgpt') return gptTurns('assistant');
    if (site === 'claude') {
      const found = best(topLevel($$('.font-claude-response')), topLevel($$('[data-testid="ai-message"]')), topLevel($$('.font-claude-message')), topLevel($$('[data-is-streaming]')));
      if (found.length) return found;
    }
    if (site === 'deepseek') {
      // the visible answer, not the "thinking" block of DeepThink
      return $$('.ds-markdown').filter((el) => !el.closest('[class*="think" i]') && !el.parentElement?.closest('.ds-markdown'));
    }
    return $$('.markdown, [class*="markdown" i]').filter((el) => !el.parentElement?.closest('.markdown, [class*="markdown" i]'));
  }

  function generating() {
    if (site === 'claude') return !!$$('[data-is-streaming="true"], button[aria-label*="Stop" i]').find((el) => el.matches('[data-is-streaming]') || visible(el));
    if (site === 'chatgpt') return !!$$('[data-testid="stop-button"], button[aria-label*="Stop" i], #composer-submit-button[aria-label*="Stop" i]').find(visible);
    // DeepSeek has no stable "stop" marker (its class names are hashed); the driver waits until the
    // answer's length has held still for several seconds instead
    return !!$$('[aria-label*="Stop generating" i], [title*="Stop" i]').find(visible);
  }

  function loggedOut() {
    if (site === 'deepseek') return /sign_in|login/.test(location.pathname) || !!$$('input[type="password"]').find(visible);
    if (site === 'chatgpt') return /auth|login/.test(location.pathname) && !composer();
    if (site === 'claude') return /login|signup/.test(location.pathname) && !composer();
    return false;
  }

  function lastAnswer() {
    const all = answers();
    const el = all[all.length - 1];
    if (!el) return { text: '', count: 0 };
    // code blocks give the raw JSON (their headers such as "json  Copy" are outside <code>)
    const codes = $$('pre, code, .cm-content', el).map((c) => c.innerText).filter((t) => /[{[]/.test(t)).sort((a, b) => b.length - a.length);
    const text = el.innerText || '';
    return { text: codes[0] && codes[0].length > 200 ? '```json\n' + codes[0] + '\n```' : text, plain: text, count: all.length };
  }

  // the newest message we sent, and whether an answer already follows it (ChatGPT marks both roles)
  function turn() {
    if (site !== 'chatgpt') return { lastUser: '', answered: false };
    const users = gptTurns('user');
    const lu = users[users.length - 1];
    const as = answers();
    const la = as[as.length - 1];
    return {
      lastUser: (lu?.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 200),
      answered: !!(lu && la && lu.compareDocumentPosition(la) & Node.DOCUMENT_POSITION_FOLLOWING)
    };
  }

  function state() {
    const c = composer();
    const a = lastAnswer();
    return { site, ready: !!c && !loggedOut(), loggedOut: loggedOut(), generating: generating(), count: a.count, length: a.text.length, sig: a.text.slice(0, 120), url: location.href, ...turn() };
  }

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function setText(el, text) {
    el.focus();
    if (el.tagName === 'TEXTAREA') {
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
      setter.call(el, text);
      el.dispatchEvent(new Event('input', { bubbles: true }));
      return el.value.length > 0;
    }
    // contenteditable (ChatGPT's ProseMirror): select all, then insert as if typed
    const sel = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(el);
    sel.removeAllRanges();
    sel.addRange(range);
    document.execCommand('insertText', false, text);
    if (!el.innerText.trim()) {
      // older editors: paste event
      const dt = new DataTransfer();
      dt.setData('text/plain', text);
      el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
    }
    return el.innerText.trim().length > 0;
  }

  function sendButton(c) {
    if (site === 'chatgpt' || site === 'claude') {
      const b = $$('[data-testid="send-button"], #composer-submit-button, button[aria-label="Send message"], button[aria-label*="Send" i]').find(visible);
      if (b) return b;
    }
    let box = c;
    for (let i = 0; i < 5 && box; i++, box = box.parentElement) {
      const cands = $$('button, [role="button"]', box).filter((b) => visible(b) && !b.contains(c));
      const named = cands.find((b) => /send/i.test(`${b.getAttribute('aria-label') || ''} ${b.title || ''} ${b.dataset.testid || ''}`));
      if (named) return named;
    }
    return null;
  }

  // text still waiting in the chat box (typed but not sent)
  const boxText = (c = composer()) => (c ? (c.tagName === 'TEXTAREA' ? c.value : c.innerText) : '').trim();
  const canSend = (b) => b && !b.disabled && b.getAttribute('aria-disabled') !== 'true';

  // types the prompt and sends it, then checks that it really left the chat box: right after a page
  // load the editor can still be starting up, take the text without noticing it, and keep its send
  // button disabled. Then the text is typed again and the send retried.
  async function send(text) {
    let c = composer();
    if (!c) return { ok: false, note: 'chat box not found' };
    const before = answers().length;
    const beforeSig = lastAnswer().text.slice(0, 120);
    for (let attempt = 0; attempt < 4; attempt++) {
      c = composer() || c;
      if (!setText(c, text)) {
        await sleep(800);
        continue;
      }
      await sleep(attempt ? 900 : 600);
      let clicked = false;
      for (let i = 0; i < 16 && !clicked; i++) {
        const b = sendButton(c);
        if (canSend(b)) {
          b.click();
          clicked = true;
        } else await sleep(250);
      }
      if (!clicked) {
        // Enter sends on these sites (Shift+Enter is a new line)
        c.focus();
        for (const type of ['keydown', 'keypress', 'keyup']) {
          c.dispatchEvent(new KeyboardEvent(type, { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true }));
        }
      }
      // sent = the box emptied, the chat started answering, or a new message appeared
      for (let i = 0; i < 12; i++) {
        await sleep(250);
        if (generating() || answers().length > before || boxText().length < Math.min(20, text.length / 2)) {
          return { ok: true, how: clicked ? 'button' : 'enter', before, beforeSig, attempt };
        }
      }
    }
    return { ok: false, note: 'the chat did not take the prompt (its send button stayed off)', before, beforeSig };
  }

  // whether our prompt is still sitting unsent in the chat box
  function pending(head) {
    const t = boxText().replace(/\s+/g, ' ');
    return !!t && t.startsWith(head);
  }

  // a dimmed note on top of the chat while it works (clicks still go through)
  function overlay(on, msg = '') {
    let el = document.getElementById('__ab_overlay');
    if (!on) return el?.remove();
    if (!el) {
      el = document.createElement('div');
      el.id = '__ab_overlay';
      el.style.cssText = 'position:fixed;inset:0;z-index:2147483646;pointer-events:none;display:flex;align-items:center;justify-content:center;background:rgba(15,17,26,.35);font:14px/1.5 system-ui,sans-serif';
      el.innerHTML = '<div style="background:rgba(20,22,34,.92);color:#fff;padding:18px 26px;border-radius:14px;text-align:center;box-shadow:0 10px 40px rgba(0,0,0,.4);max-width:420px"><div style="font-weight:700;font-size:16px;margin-bottom:4px">Bid Assistant</div><div class="m"></div><div style="opacity:.7;font-size:12px;margin-top:6px">Keep this tab open until it finishes.</div></div>';
      document.documentElement.appendChild(el);
    }
    el.querySelector('.m').textContent = msg || 'Bid Assistant is generating your application content…';
  }

  window.__abChat = { v: VERSION, state, send, pending, lastAnswer, overlay, paste, diag };
})();
