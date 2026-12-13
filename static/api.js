export async function api(url, opt = {}) {
  const r = await fetch(url, {
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', ...(opt.headers || {}) },
    ...opt,
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok || d.ok === false) throw Error(d.error || 'Request failed');
  return d;
}
