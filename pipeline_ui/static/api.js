const PREFIX = document.querySelector('meta[name="pipeline-prefix"]').content;
const etags = new Map();

async function req(method, path, body) {
  const r = await fetch(PREFIX + '/api' + path, {
    method, headers: body ? { 'Content-Type': 'application/json' } : {}, body: body ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try { data = await r.json(); } catch (_) {}
  if (!r.ok) { const e = new Error((data && data.error) || r.statusText); e.status = r.status; throw e; }
  return data;
}

// GET with ETag: returns the cached object on 304 so polling stays cheap
async function getCached(path) {
  const h = etags.get(path);
  const r = await fetch(PREFIX + '/api' + path, { headers: h ? { 'If-None-Match': h.tag } : {} });
  if (r.status === 304 && h) return h.data;
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).error || m; } catch (_) {} const e = new Error(m); e.status = r.status; throw e; }
  const data = await r.json();
  const tag = r.headers.get('ETag');
  if (tag) etags.set(path, { tag, data });
  return data;
}

export const api = {
  surveys: () => getCached('/surveys'),
  survey: (s) => getCached('/surveys/' + s),
  rescan: (s) => req('POST', `/surveys/${s}/rescan`),
  nextNumber: () => req('GET', '/surveys/next-number'),
  events: (s, off) => req('GET', `/surveys/${s}/events?offset=${off}`),
  phases: () => req('GET', '/phases'),
  insv: () => req('GET', '/insv'),
  plan: (b) => req('POST', '/plan', b),
  execute: (b) => req('POST', '/execute', b),
  jobs: () => getCached('/jobs'),
  jobLog: (id, off) => req('GET', `/jobs/${id}/log?offset=${off}`),
  cancel: (id) => req('POST', `/jobs/${id}/cancel`),
  trash: () => req('GET', '/trash'),
  restore: (id) => req('POST', `/trash/${id}/restore`),
  purge: (id) => req('DELETE', `/trash/${id}`),
};
