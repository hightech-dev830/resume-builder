import { test } from 'node:test';
import assert from 'node:assert/strict';
import { relevance } from '../lib/roles.js';

test('relevance of a job title matches the Python bots', () => {
  const pct = (t) => relevance(t).pct;
  assert.equal(pct('Full Stack Software Engineer'), 100);
  assert.equal(pct('Senior AI Engineer'), 95);
  assert.equal(pct('Machine Learning Engineer'), 90);
  assert.equal(pct('Data Engineer'), 85);
  assert.equal(pct('AWS Cloud Engineer'), 80);
  assert.equal(pct('AI Trainer'), 75);
  assert.equal(pct('Network Engineer'), 65);
  assert.equal(pct('PCB Design Engineer'), 65);
  assert.equal(pct('Electrical Engineer III'), 65);
  assert.equal(pct('Technical Product Manager - AI Finance'), 55);
  assert.equal(pct('Account Executive'), 0);
  assert.equal(pct('Data Coordinator'), -1); // unsorted
});
