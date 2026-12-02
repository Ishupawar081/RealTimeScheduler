let token = typeof sessionStorage !== 'undefined' ? sessionStorage.getItem('t') : null

export const getToken = () => token
export function setToken(t) {
  token = t
  if (t) sessionStorage.setItem('t', t)
  else sessionStorage.removeItem('t')
}

/** Thin fetch wrapper; throws Error(message) using the API's `detail`. */
export async function api(path, method = 'GET', body, headers = {}) {
  const res = await fetch('/api' + path, {
    method,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: 'Bearer ' + token } : {}),
      ...headers,
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  let json = null
  try { json = await res.json() } catch { /* empty body */ }
  if (!res.ok) {
    const d = json && json.detail
    throw new Error(typeof d === 'string' ? d : d ? JSON.stringify(d) : res.statusText)
  }
  return json
}

// the API returns naive UTC timestamps
export const fmt = (d) => {
  if (!d) return ''
  const s = /Z|[+-]\d\d:?\d\d$/.test(d) ? d : d + 'Z'
  return new Date(s).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
}
export const toUtcIso = (local) => new Date(local).toISOString().slice(0, 19)
export const uuid = () => (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2) + Date.now())
