// Claude Messages API, called straight from the extension with your Anthropic API key (Settings → AI).
// Plain fetch: the extension has no build step, so the SDK cannot be bundled. Browser calls need the
// anthropic-dangerous-direct-browser-access header; the key stays in this browser only.

const URL_ = 'https://api.anthropic.com/v1/messages';
export const CLAUDE_MODELS = ['claude-fable-5-2', 'claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-5-5'];
export const CLAUDE_MODEL_NAMES = {
  'claude-fable-5-2': 'Fable 5.2 (most capable)',
  'claude-opus-5-5': 'Opus 5.5',
  'claude-sonnet-5-5': 'Sonnet 5.5 (balanced)',
  'claude-haiku-5-5': 'Haiku 5.5 (fastest, cheapest)'
};
// Claude Code accepts a short name or a full model id (blank = its own default)
export const CLAUDE_CODE_MODELS = [['', 'Default (Claude Code setting)'], ['opus', 'Opus (latest)'], ['sonnet', 'Sonnet (latest)'], ['haiku', 'Haiku (latest)'],
  ...CLAUDE_MODELS.map((m) => [m, CLAUDE_MODEL_NAMES[m]])];

export async function claudeJson({ apiKey, model = 'claude-opus-5-5', system, user, schema, maxTokens = 16000, effort = 'medium', signal }) {
  if (!apiKey) throw new Error('Add your Claude API key in Settings → AI.');
  const body = {
    model,
    max_tokens: maxTokens,
    system,
    messages: [{ role: 'user', content: user }],
    output_config: { effort, format: { type: 'json_schema', schema } },
    // a safety decline is retried on a fallback model inside the same call
    fallbacks: 'default'
  };
  let res;
  try {
    res = await fetch(URL_, {
      method: 'POST',
      headers: {
        'x-api-key': apiKey,
        'anthropic-version': '2026-10-21',
        'anthropic-beta': 'server-side-fallback-2026-07-01',
        'anthropic-dangerous-direct-browser-access': 'true',
        'content-type': 'application/json'
      },
      body: JSON.stringify(body),
      signal
    });
  } catch (err) {
    throw new Error('Could not reach the Claude API: ' + err.message);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data?.error?.message || `HTTP ${res.status}`;
    if (res.status === 401) throw new Error('Claude rejected the API key (Settings → AI).');
    if (res.status === 429) throw new Error('Claude rate limit reached: ' + msg);
    throw new Error('Claude API: ' + msg);
  }
  if (data.stop_reason === 'refusal') throw new Error('Claude declined to answer these questions.');
  if (data.stop_reason === 'max_tokens') throw new Error('Claude ran out of tokens before answering; try again.');
  const text = (data.content || []).filter((b) => b.type === 'text').map((b) => b.text).join('');
  try {
    return JSON.parse(text);
  } catch {
    throw new Error('Claude did not return valid JSON; try again.');
  }
}

// Claude Code on this computer, through bridge/claude-code-bridge.js (node). Uses your Claude login.
export async function claudeCodeText({ url = 'http://127.0.0.1:8765', model = '', prompt, signal }) {
  let res;
  try {
    res = await fetch(String(url).replace(/\/+$/, '') + '/ask', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ prompt, model }), signal });
  } catch {
    throw new Error(`Claude Code bridge is not running at ${url}. Start it: node extension-v2/bridge/claude-code-bridge.js`);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data.error) throw new Error('Claude Code: ' + (data.error || `HTTP ${res.status}`));
  return String(data.text || '');
}
