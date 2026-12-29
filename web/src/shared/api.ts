// One fetch wrapper for the whole web app.
// Two sign-in areas: "app" (students, parents, faculty, college admins) and "staff" (support desk + console).
// The short-lived access token lives only in memory; the refresh token is an httpOnly cookie the browser sends to
// /api/auth/refresh. On load, and on any 401, we ask for a fresh access token once, then give up and sign out.
export type Area = 'app' | 'staff'

const access: Record<Area, string | null> = { app: null, staff: null }
const refreshing: Partial<Record<Area, Promise<boolean>>> = {}

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

type Options = { body?: unknown; method?: string; signal?: AbortSignal; area?: Area; retry?: boolean }

async function call(path: string, { body, method, signal, area = 'app' }: Options) {
  const token = access[area]
  const form = body instanceof FormData  // file uploads: the browser sets the multipart boundary itself
  return fetch('/api' + path, {
    method: method ?? (body !== undefined ? 'POST' : 'GET'),
    signal,
    credentials: 'same-origin',
    headers: { ...(form ? {} : { 'Content-Type': 'application/json' }), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: body === undefined ? undefined : form ? body : JSON.stringify(body),
  })
}

/** fetch with the area's token; on a 401, refresh once and retry. */
async function request(path: string, opts: Options): Promise<Response> {
  const area = opts.area ?? 'app'
  let r = await call(path, opts)
  if (r.status === 401 && access[area] && opts.retry !== false && !path.startsWith('/auth/')) {
    if (await refresh(area)) r = await call(path, opts)
    else window.dispatchEvent(new CustomEvent('signed-out', { detail: area }))
  }
  return r
}

/** A file the API serves (needs the token, so not a plain link). */
export async function apiBlob(path: string, opts: Options = {}): Promise<Blob> {
  const r = await request(path, opts)
  if (!r.ok) throw new ApiError(r.status === 404 ? 'Not available' : r.statusText, r.status)
  return r.blob()
}

export async function api<T = unknown>(path: string, opts: Options = {}): Promise<T> {
  const r = await request(path, opts)
  const j = await r.json().catch(() => ({}))
  if (!r.ok) {
    const d = (j as { detail?: unknown }).detail
    const msg = Array.isArray(d) ? d.map((x: { msg?: string }) => x.msg).filter(Boolean).join('; ') || 'Invalid input'
      : typeof d === 'string' ? d : r.statusText
    throw new ApiError(msg, r.status)
  }
  return j as T
}

export const auth = {
  signedIn: (area: Area) => !!access[area],
  /** Store the access token from a sign-in response. */
  accept(area: Area, j: { access_token?: string; token?: string }) {
    access[area] = j.access_token ?? j.token ?? null
  },
  async signOut(area: Area) {
    await api('/auth/logout', { body: { area } }).catch(() => {})
    access[area] = null
  },
}

/** Swap the refresh cookie for a new access token. Concurrent callers share one request. */
export function refresh(area: Area): Promise<boolean> {
  refreshing[area] ??= fetch('/api/auth/refresh', {
    method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ area }),
  }).then(async r => {
    access[area] = r.ok ? (await r.json()).access_token : null
    return r.ok
  }).catch(() => false).finally(() => { delete refreshing[area] })
  return refreshing[area]!
}
