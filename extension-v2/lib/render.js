// Renderers used for generated resume / cover letter files (PDF, Word) and the preview.
// LinkedIn links are left out of every generated document.
import { renderResumeHtml as resumeHtml, renderCoverLetterHtml as coverHtml } from './templates.js';

const isLinkedIn = (s) => /linkedin/i.test(String(s || ''));

export function withoutLinkedIn(resume) {
  const b = resume?.basics;
  if (!b) return resume;
  const basics = { ...b, profiles: (b.profiles || []).filter((p) => !isLinkedIn(p.network) && !isLinkedIn(p.url) && !isLinkedIn(p.username)) };
  if (isLinkedIn(basics.url)) delete basics.url;
  return { ...resume, basics };
}

export const renderResumeHtml = (resume, ...rest) => resumeHtml(withoutLinkedIn(resume), ...rest);
export const renderCoverLetterHtml = (resume, ...rest) => coverHtml(withoutLinkedIn(resume), ...rest);
