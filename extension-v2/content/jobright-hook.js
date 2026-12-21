// Jobright (jobright.ai), in the page's own context from the first moment: passes a copy of the job data
// the Jobright page itself loads (its list responses) to content/jobright.js, which matches it to the job
// cards. It only reads responses the page already asked for; it sends nothing and changes nothing.
(() => {
  if (window.__abJrHook) return;
  window.__abJrHook = true;
  const pass = (text) => {
    if (typeof text !== 'string' || text.length > 8e6 || !text.includes('jobId')) return;
    try {
      window.postMessage({ __abJr: 1, payload: JSON.parse(text) }, location.origin);
    } catch { /* not JSON */ }
  };
  const origFetch = window.fetch;
  window.fetch = async function (...args) {
    const res = await origFetch.apply(this, args);
    try {
      if (/json/i.test(res.headers.get('content-type') || '')) res.clone().text().then(pass, () => {});
    } catch { /* never break the page */ }
    return res;
  };
  const open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (...args) {
    this.addEventListener('load', () => {
      try {
        if (!this.responseType || this.responseType === 'text') pass(this.responseText);
        else if (this.responseType === 'json') pass(JSON.stringify(this.response));
      } catch { /* never break the page */ }
    });
    return open.apply(this, args);
  };
})();
