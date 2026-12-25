// The key lives only in this browser: for the tab, or longer if asked to.
const STORE = 'monitor-api-key'

export const savedKey = () =>
  sessionStorage.getItem(STORE) ?? localStorage.getItem(STORE) ?? ''

export function saveKey(key, remember) {
  forgetKey()
  ;(remember ? localStorage : sessionStorage).setItem(STORE, key)
}

export function forgetKey() {
  sessionStorage.removeItem(STORE)
  localStorage.removeItem(STORE)
}

export class ApiError extends Error {
  constructor(message, status) {
    super(message)
    this.status = status
  }
}

async function call(path, { method = 'GET', key } = {}) {
  let response
  try {
    response = await fetch(`/api/v1/${path}`, {
      method,
      headers: key ? { 'X-API-Key': key } : {},
      cache: 'no-store',
    })
  } catch {
    throw new ApiError('Monitor did not answer. Check that it is running and that you are online.', 0)
  }
  const body = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new ApiError(body.error ?? body.reason ?? `Monitor answered with ${response.status}.`, response.status)
  }
  return body
}

export const getReady = () => call('health/ready')
export const getRuns = (key, limit) => call(`runs?limit=${limit}`, { key }).then((b) => b.runs)
// Without a date Monitor takes today in its own time zone
export const startRun = (key, date) =>
  call(date ? `run?date=${encodeURIComponent(date)}` : 'run', { method: 'POST', key })
