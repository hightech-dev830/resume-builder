// Resume engine for the Python bots. Self-contained: it uses only AutoBid-Python's own copy of
// the resume code (./engine: prompts, JSON schema, merge rules, HTML templates, PDF renderer).
// It reads no settings and talks to no database: every input comes from the bot (its dashboard
// settings: resume_settings-<bot>.json, ai_settings-<bot>.json).
//
//   node resume_bridge.js defaults
//       -> { prompt, coverPrompt, base, rules, schema, templates }   built-in starting values
//   node resume_bridge.js ai-complete <request.json>
//       request = { provider: 'anthropic' | 'openai', apiKey, proxy?, model, system, user,
//                   schema?, maxTokens, effort }
//       -> { text, model, usage }  one API call with the bot's own key
//   node resume_bridge.js build <request.json>
//       request = { base, tailored, template, outDir, fileBase }
//       -> merges the AI answer into the base resume, writes <outDir>/<fileBase>_Resume.pdf,
//          <fileBase>_Resume.docx (Word, same template style) and <outDir>/resume.json,
//          prints { pdf, docx, resume }
//   node resume_bridge.js cover <request.json>
//       request = { resume, letter, template, job: { company, role }, outDir, fileBase }
//       -> <outDir>/<fileBase>_CoverLetter.pdf + .docx + cover_letter.txt, prints { pdf, docx }
const fs = require('fs');
const path = require('path');

const ENGINE = path.join(__dirname, 'engine');
const ai = require(path.join(ENGINE, 'ai.js'));
const templates = require(path.join(ENGINE, 'templates.js'));
const baseSeed = require(path.join(ENGINE, 'baseResume.js'));
const { webFontsInline } = require(path.join(ENGINE, 'fonts.js'));
const { htmlToPdf } = require(path.join(ENGINE, 'pdf.js'));
const docx = require(path.join(ENGINE, 'docx.js'));

function defaults() {
  return {
    prompt: ai.DEFAULT_RESUME_PROMPT,
    coverPrompt: ai.DEFAULT_COVER_PROMPT,
    base: baseSeed,
    rules: ai.TAILOR_OUTPUT_RULES,     // fixed: how the JSON answer is returned
    schema: ai.TAILOR_SCHEMA,          // the JSON structure the AI must return
    templates: templates.listTemplates()
  };
}

async function aiComplete(requestFile) {
  const req = JSON.parse(fs.readFileSync(requestFile, 'utf8'));
  const provider = req.provider;
  if (!ai.PROVIDERS[provider]) throw new Error(`unknown API provider ${provider}`);
  if (!req.apiKey) throw new Error(`${ai.PROVIDERS[provider].label} API key is not set. Add it in the bot's AI tab.`);
  const cfg = {
    provider,
    apiKey: req.apiKey,
    model: req.model || ai.PROVIDERS[provider].defaultModel,
    proxy: req.proxy || ''
  };
  let usage = null;
  ai.onUsage((u) => { usage = u; });
  const text = await ai.complete(cfg, {
    system: req.system || 'You are a helpful assistant.',
    user: req.user,
    schema: req.schema || undefined,
    maxTokens: req.maxTokens || 16000,
    effort: req.effort || 'medium'
  });
  return { text, model: (usage && usage.model) || cfg.model, usage };
}

async function build(requestFile) {
  const req = JSON.parse(fs.readFileSync(requestFile, 'utf8'));
  const resume = ai.mergeTailored(req.base, req.tailored);
  fs.mkdirSync(req.outDir, { recursive: true });
  const pdfPath = path.join(req.outDir, `${req.fileBase}_Resume.pdf`);
  const html = await webFontsInline(templates.renderResumeHtml(resume, req.template));
  fs.writeFileSync(pdfPath, await htmlToPdf(html));
  // the same resume as a Word file, in the template's font, size and accent colour
  const docxPath = path.join(req.outDir, `${req.fileBase}_Resume.docx`);
  fs.writeFileSync(docxPath, docx.resumeDocx(resume, docx.styleFromHtml(html)));
  fs.writeFileSync(path.join(req.outDir, 'resume.json'), JSON.stringify(resume, null, 2));
  return { pdf: pdfPath, docx: docxPath, resume };
}

async function cover(requestFile) {
  const req = JSON.parse(fs.readFileSync(requestFile, 'utf8'));
  fs.mkdirSync(req.outDir, { recursive: true });
  const pdfPath = path.join(req.outDir, `${req.fileBase}_CoverLetter.pdf`);
  const html = await webFontsInline(templates.renderCoverLetterHtml(req.resume, req.letter, req.template, req.job || {}));
  fs.writeFileSync(pdfPath, await htmlToPdf(html));
  const docxPath = path.join(req.outDir, `${req.fileBase}_CoverLetter.docx`);
  const job = { company: (req.job || {}).company || '', title: (req.job || {}).role || '' };
  fs.writeFileSync(docxPath, docx.coverDocx(req.resume, req.letter, job, docx.styleFromHtml(html)));
  fs.writeFileSync(path.join(req.outDir, 'cover_letter.txt'), req.letter);
  return { pdf: pdfPath, docx: docxPath };
}

(async () => {
  const [cmd, arg] = process.argv.slice(2);
  let result;
  if (cmd === 'defaults') result = defaults();
  else if (cmd === 'build') result = await build(arg);
  else if (cmd === 'cover') result = await cover(arg);
  else if (cmd === 'ai-complete') result = await aiComplete(arg);
  else throw new Error('usage: node resume_bridge.js defaults | build <request.json> | cover <request.json> | ai-complete <request.json>');
  process.stdout.write(JSON.stringify(result));
  process.exit(0);   // the PDF browser would keep Node alive
})().catch((err) => {
  // first line = the readable message (Python shows it), then the stack for debugging
  process.stderr.write(`${(err && err.message) || err}\n${(err && err.stack) || ''}`);
  process.exit(1);
});
