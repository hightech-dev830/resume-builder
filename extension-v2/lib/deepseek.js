// DeepSeek API (platform.deepseek.com), called straight from the extension with your API key.
// Used for the step-3 form answers when Settings → Autofill → "Use API key" is on and the AI is DeepSeek.
// The API works like OpenAI's Chat Completions; it returns JSON when asked for a json_object.

const URL_ = 'https://api.deepseek.com/chat/completions';

export async function deepseekJson({ apiKey, model = 'deepseek-chat', system, user, maxTokens = 8000, signal }) {
  if (!apiKey) throw new Error('Add your DeepSeek API key in Settings → Autofill.');
  const body = {
    model,
    messages: [...(system ? [{ role: 'system', content: system }] : []), { role: 'user', content: `${user}\n\nReply with the JSON object only.` }],
    response_format: { type: 'json_object' },
    max_tokens: Math.min(maxTokens, 8192),
    temperature: 0.3
  };
  let res;
  try {
    res = await fetch(URL_, { method: 'POST', headers: { Authorization: `Bearer ${apiKey}`, 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal });
  } catch (err) {
    if (err.name === 'AbortError') throw err;
    throw new Error('Could not reach DeepSeek: ' + err.message);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data?.error?.message || `HTTP ${res.status}`;
    if (res.status === 401) throw new Error('DeepSeek rejected the API key (Settings → Autofill).');
    if (res.status === 402) throw new Error('DeepSeek: the account has no balance left (top up at platform.deepseek.com).');
    if (res.status === 429) throw new Error('DeepSeek rate limit reached: ' + msg);
    throw new Error('DeepSeek: ' + msg);
  }
  const text = data.choices?.[0]?.message?.content || '';
  if (!text) throw new Error('DeepSeek returned an empty answer; try again.');
  try {
    return JSON.parse(text);
  } catch {
    throw new Error('DeepSeek did not return valid JSON; try again.');
  }
}
