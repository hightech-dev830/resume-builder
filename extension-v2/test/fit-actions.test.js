import { test } from 'node:test';
import assert from 'node:assert/strict';

globalThis.chrome ??= { storage: { local: { get: async () => ({}), set: async () => {} } }, runtime: { getURL: (x) => x } };
const { fitActions } = await import('../lib/fill.js');

const fields = [
  { id: '0:5', kind: 'combobox', label: 'AI Policy for Application', options: ['Yes'] },
  { id: '0:6', kind: 'textarea', label: 'Why Anthropic?' },
  { id: '0:7', kind: 'combobox', label: 'Are you open to working in-person 50% of the time?', options: ['Yes', 'No'] },
  { id: '0:8', kind: 'text', label: 'When is the earliest you would want to start working with us?' }
];

test('fitActions maps loose ids and question text to fields and fixes ops', () => {
  const out = fitActions([
    { id: '[0:5]', op: 'fill', value: 'Yes', question: '' },
    { id: '6', op: 'fill', value: 'Because…', question: 'Why Anthropic?' },
    { id: 'x', op: 'fill', value: 'Yes', question: 'Are you open to working in-person 50% of the time?' },
    { id: '0:8', op: 'choose', value: '2 weeks', question: '' },
    { id: 'nope', op: 'fill', value: 'z', question: 'Unknown question' }
  ], fields, new Set());
  assert.deepEqual(out.map((a) => [a.id, a.op]), [['0:5', 'select'], ['0:6', 'fill'], ['0:7', 'select'], ['0:8', 'fill']]);
  assert.equal(out[0].question, 'AI Policy for Application');
});
