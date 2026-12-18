#!/usr/bin/env node
// Lets Bid Assistant v2 use Claude Code (your Claude login) for form answers.
//   node extension-v2/bridge/claude-code-bridge.js        (keep the window open while you fill)
// Listens on 127.0.0.1:8765 only and answers only the Chrome extension (Origin chrome-extension://…),
// so web pages cannot use it. Each request runs `claude -p` with no tools and the prompt on stdin.
// Port: set AB_BRIDGE_PORT. Claude Code binary: set CLAUDE_BIN, else `claude` from PATH or the VS Code extension.
import http from 'node:http';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const PORT = Number(process.env.AB_BRIDGE_PORT || 8765);
const TIMEOUT_MS = 6 * 60 * 1000;

function findClaude() {
  if (process.env.CLAUDE_BIN) return process.env.CLAUDE_BIN;
  const exts = process.platform === 'win32' ? ['.exe', '.cmd', ''] : [''];
  for (const dir of String(process.env.PATH || '').split(path.delimiter)) {
    for (const e of exts) {
      const p = path.join(dir, 'claude' + e);
      if (dir && fs.existsSync(p)) return p;
    }
  }
  const vs = path.join(os.homedir(), '.vscode', 'extensions');
  if (fs.existsSync(vs)) {
    const dirs = fs.readdirSync(vs).filter((d) => d.startsWith('anthropic.claude-code-')).sort();
    for (const d of dirs.reverse()) {
      const bin = path.join(vs, d, 'resources', 'native-binary');
      if (fs.existsSync(bin)) {
        const f = fs.readdirSync(bin).find((x) => /^claude(\.exe)?$/.test(x));
        if (f) return path.join(bin, f);
      }
    }
  }
  return null;
}

const CLAUDE = findClaude();

function ask(prompt, model) {
  return new Promise((resolve, reject) => {
    const args = ['-p', '--output-format', 'text', '--tools', ''];
    if (model) args.push('--model', model);
    // .cmd shims need a shell on Windows; the arguments are fixed or checked, the prompt goes in on stdin
    const shell = /\.cmd$/i.test(CLAUDE);
    const child = spawn(shell ? `"${CLAUDE}"` : CLAUDE, shell ? args.map((a) => (a === '' ? '""' : a)) : args, { shell, windowsHide: true });
    let out = '';
    let err = '';
    const timer = setTimeout(() => child.kill(), TIMEOUT_MS);
    child.stdout.on('data', (d) => (out += d));
    child.stderr.on('data', (d) => (err += d));
    child.on('error', (e) => {
      clearTimeout(timer);
      reject(e);
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      if (code === 0 && out.trim()) resolve(out.trim());
      else reject(new Error((err || out || `claude exited with ${code}`).trim().slice(0, 400)));
    });
    child.stdin.end(prompt);
  });
}

const server = http.createServer((req, res) => {
  const origin = req.headers.origin || '';
  const send = (status, body) => {
    res.writeHead(status, { 'content-type': 'application/json', ...(origin.startsWith('chrome-extension://') ? { 'access-control-allow-origin': origin, 'access-control-allow-headers': 'content-type' } : {}) });
    res.end(JSON.stringify(body));
  };
  if (!origin.startsWith('chrome-extension://')) return send(403, { error: 'Only the Bid Assistant extension may use this bridge.' });
  if (req.method === 'OPTIONS') return send(204, {});
  if (req.method === 'GET' && req.url === '/health') return send(200, { ok: true, claude: !!CLAUDE });
  if (req.method !== 'POST' || req.url !== '/ask') return send(404, { error: 'Not found' });
  let body = '';
  req.on('data', (d) => {
    body += d;
    if (body.length > 2_000_000) req.destroy();
  });
  req.on('end', async () => {
    let j;
    try {
      j = JSON.parse(body);
    } catch {
      return send(400, { error: 'Bad JSON' });
    }
    const model = String(j.model || '');
    if (model && !/^[\w.-]{1,60}$/.test(model)) return send(400, { error: 'Bad model name' });
    if (!CLAUDE) return send(500, { error: 'Claude Code (claude) was not found. Install it or set CLAUDE_BIN.' });
    const t = Date.now();
    try {
      const text = await ask(String(j.prompt || ''), model);
      console.log(`answered in ${((Date.now() - t) / 1000).toFixed(0)}s (${text.length} chars)`);
      send(200, { text });
    } catch (e) {
      console.log('failed:', e.message);
      send(500, { error: e.message });
    }
  });
});

server.listen(PORT, '127.0.0.1', () => {
  console.log(`Bid Assistant Claude Code bridge on http://127.0.0.1:${PORT}  (claude: ${CLAUDE || 'NOT FOUND'})`);
});
