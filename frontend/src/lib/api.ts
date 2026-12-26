const TOKEN_KEY = 'stw_token'

export class ApiError extends Error {
  status: number
  detail: unknown
  constructor(status: number, message: string, detail?: unknown) {
    super(message)
    this.status = status
    this.detail = detail
  }
}

export const tokenStore = {
  get: () => sessionStorage.getItem(TOKEN_KEY),
  set: (token: string) => sessionStorage.setItem(TOKEN_KEY, token),
  clear: () => sessionStorage.removeItem(TOKEN_KEY),
}

/** What to tell someone when the server gave no useful words of its own. */
const PLAIN: Record<number, string> = {
  401: 'Your session has ended. Sign in again.', 403: 'You are not allowed to do that. Ask your manager if you need it.',
  404: 'That could not be found. It may have been removed.', 413: 'That file is too large. Use one under 5 MB.',
  415: 'That kind of file is not accepted. Use a JPEG, PNG, WebP or PDF.', 429: 'Too many tries. Wait a few minutes and try again.',
}
const GENERIC = new Set(['Request failed', 'Not Found', 'Forbidden', 'Unauthorized', 'Not authenticated', 'Internal Server Error', 'Method Not Allowed', 'Bad Request'])

export function plainMessage(status: number, message: string): string {
  if (!GENERIC.has(message)) return message
  return PLAIN[status] ?? (status >= 500 ? 'Something went wrong on our side. Try again, and tell your manager if it keeps happening.' : 'That did not work. Check what you entered and try again.')
}

function messageOf(detail: unknown): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const text = detail.filter((d) => d?.msg).map((d) => {
      const msg = String(d.msg).replace(/^Value error, /, '')
      const field = Array.isArray(d.loc) ? String(d.loc[d.loc.length - 1]) : ''
      return field && field !== 'body' && !/^\d+$/.test(field) && d.type !== 'value_error' ? `${field.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase())}: ${msg}` : msg
    })
    return text.join('; ') || 'Invalid input'
  }
  if (detail && typeof detail === 'object' && 'message' in detail) return String((detail as { message: unknown }).message)
  return 'Request failed'
}

let sessionEnded: (() => void) | null = null
/** The app registers what to do when the server says the sign-in has expired. */
export function onSessionEnded(handler: (() => void) | null) { sessionEnded = handler }

async function send<T>(path: string, init: RequestInit): Promise<T> {
  const token = tokenStore.get()
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      ...init,
      headers: { ...(init.headers ?? {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    })
  } catch {
    throw new ApiError(0, 'Cannot reach the server. Check your connection and try again. Nothing you entered is lost until you close this screen.')
  }
  if (response.status === 401 && token && !path.startsWith('/auth/')) sessionEnded?.()  // an expired sign-in goes to the sign-in page, not an error on every action
  if (!response.ok) {
    const detail = await response.json().then((d) => d.detail).catch(() => undefined)
    throw new ApiError(response.status, plainMessage(response.status, messageOf(detail)), detail)
  }
  return response.json() as Promise<T>
}

export function api<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  return send<T>(path, {
    method: init.method ?? (init.body !== undefined ? 'POST' : 'GET'),
    headers: init.body !== undefined ? { 'Content-Type': 'application/json' } : {},
    body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
  })
}

export async function uploadFile(file: File): Promise<string> {
  const form = new FormData()
  form.append('file', file)
  const { name } = await send<{ name: string }>('/uploads', { method: 'POST', body: form })
  return name
}

export async function uploadLogo(file: File): Promise<void> {
  const form = new FormData()
  form.append('file', file)
  await send('/organization/logo', { method: 'POST', body: form })
}

export async function uploadItemImage(itemId: number, file: File): Promise<void> {
  const form = new FormData()
  form.append('file', file)
  await send(`/inventory/items/${itemId}/image`, { method: 'POST', body: form })
}
