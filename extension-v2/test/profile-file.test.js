import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { emptyProfile, exportProfileData, importProfile, syncBasics } from '../lib/profiles.js';

const full = () => syncBasics({
  ...emptyProfile(),
  name: 'Jane Doe',
  personal: { ...emptyProfile().personal, first_name: 'Jane', last_name: 'Doe', email: 'jane@example.com', password: 'hunter2', ssn_last4: '1234', dob: '1990-01-31', other_info: 'Has a Secret clearance.', gender: 'Female' },
  resume: {
    basics: { name: 'Jane Doe', label: 'Senior Engineer', summary: 'Builds things.', profiles: [], location: { city: 'Austin', region: 'TX' } },
    work: [{ name: 'Acme', position: 'Engineer', startDate: '2020-01', endDate: '', location: 'Remote', industry: 'Fintech', stack: ['Go', 'AWS'], description: 'Payments', highlights: ['Cut latency 40%'] }],
    education: [{ studyType: 'Bachelor of Science', area: 'Computer Science', institution: 'MSU', startDate: '2008-09', endDate: '2012-05' }],
    skills: [{ name: 'Backend', keywords: ['Go'] }],
    languages: [{ language: 'English', fluency: 'Native' }]
  },
  prefs: { template: 'modern', stackMode: 'strict', instructions: 'Lead with backend.' }
});

test('profile file: one section per tab, everything but the job-site password', () => {
  const f = exportProfileData(full());
  assert.deepEqual(Object.keys(f), ['format', 'version', 'name', 'personal', 'education', 'other_answers', 'experience', 'preferences', 'resume_extras']);
  assert.equal(f.personal.password, undefined);
  assert.equal(f.personal.ssn_last4, '1234');
  assert.equal(f.personal.dob, '1990-01-31');
  assert.equal(f.personal.zip, ''); // every form field, empty ones too
  assert.equal(f.personal.school, undefined); // worked out from education
  assert.equal(f.other_answers, 'Has a Secret clearance.');
  assert.equal(f.experience[0].stack[1], 'AWS');
  assert.equal(f.education[0].institution, 'MSU');
  assert.deepEqual(f.preferences, { template: 'modern', stackMode: 'strict', instructions: 'Lead with backend.' });
  assert.equal(f.resume_extras.basics.summary, 'Builds things.');
  assert.equal(f.resume_extras.work, undefined);
});

test('profile file: import gives the same profile back', () => {
  const p = full();
  const back = importProfile(JSON.stringify(exportProfileData(p)));
  assert.equal(back.name, 'Jane Doe');
  assert.equal(back.personal.password, undefined);
  for (const k of ['first_name', 'email', 'ssn_last4', 'dob', 'other_info', 'gender', 'school']) assert.equal(back.personal[k], p.personal[k], k);
  assert.deepEqual(back.resume.work, p.resume.work);
  assert.deepEqual(back.resume.education, p.resume.education);
  assert.deepEqual(back.resume.skills, p.resume.skills);
  assert.equal(back.resume.basics.label, 'Senior Engineer');
  assert.deepEqual(back.prefs, p.prefs);
});

test('profile file: older files and the sample still import', () => {
  const old = importProfile({ name: 'Old', personal: { first_name: 'A', other_info: 'x' }, resume: { basics: { name: 'A B' }, work: [{ name: 'W' }] }, prefs: { template: 'modern' } });
  assert.equal(old.personal.other_info, 'x');
  assert.equal(old.resume.work[0].name, 'W');
  const sample = importProfile(readFileSync(new URL('../profiles/sample-profile.json', import.meta.url), 'utf8'));
  assert.ok(sample.resume.work.length);
});

test('Save profile: the resume header follows the Personal tab', () => {
  const p = full();
  Object.assign(p.personal, { email: 'new@example.com', phone: '555-0100', city: 'Denver', state: 'CO', linkedin: 'https://linkedin.com/in/jane', github: 'https://github.com/jane', full_name: 'Jane Q Doe' });
  p.resume.basics.profiles = [{ network: 'LinkedIn', url: 'https://linkedin.com/in/old' }];
  const b = syncBasics(p).resume.basics;
  assert.equal(b.name, 'Jane Q Doe');
  assert.equal(b.email, 'new@example.com');
  assert.equal(b.phone, '555-0100');
  assert.deepEqual([b.location.city, b.location.region], ['Denver', 'CO']);
  assert.deepEqual(b.profiles, [{ network: 'LinkedIn', url: 'https://linkedin.com/in/jane' }, { network: 'GitHub', url: 'https://github.com/jane' }]);
  assert.equal(b.label, 'Senior Engineer'); // the headline you wrote stays
  assert.equal(b.summary, 'Builds things.');
});
