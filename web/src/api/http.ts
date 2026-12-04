/* 真实 HTTP 客户端（M1：auth / meta / facts / pois 走后端，其余仍走 mock）。
   错误抛出 ApiHttpError，其 .error 字段与 mock 的 err() 信封同形，
   ui.ts 的 errCode() 错误码中枢无需改动（§7.2）。 */
import type { ApiError, Locale, User } from './types'

const BASE: string = import.meta.env.VITE_API_BASE ?? '/api/v1'
const SESSION_KEY = 'zhiyou.v1.session'
const REFRESH_KEY = 'zhiyou.v1.session'

export interface HttpSession {
  access_token: string
  refresh_token?: string
  expires_in?: number
  user: User
}

export class ApiHttpError extends Error {
  constructor(public envelope: ApiError) {
    super(envelope.error.message)
    this.name = 'ApiHttpError'
  }
}

export function loadSession(): HttpSession | null {
  try {
    const raw = localStorage.getItem(SESSION_KEY)
    return raw ? (JSON.parse(raw) as HttpSession) : null
  } catch { return null }
}

export function saveSession(s: HttpSession | null) {
  if (s) localStorage.setItem(SESSION_KEY, JSON.stringify(s))
  else localStorage.removeItem(SESSION_KEY)
}

/* 4xx 不重试；AUTH_INVALID 且持有 refresh token 时自动刷新重试一次。 */
async function request<T>(path: string, init: RequestInit, retry = true): Promise<T> {
  const session = loadSession()
  const headers: Record<string, string> = { 'Content-Type': 'application/json', ...(init.headers as Record<string, string> | undefined) }
  const token = session?.access_token
  if (token) headers.Authorization = `Bearer ${token}`

  let res: Response
  try {
    res = await fetch(BASE + path, { ...init, headers })
  } catch {
    // 网络失败：离线提示，不重试
    throw Object.assign(new Error('network'), { error: { code: 'NETWORK_UNAVAILABLE', message: '网络不可用', request_id: '' } })
  }

  if (res.status === 401 && retry && session?.refresh_token) {
    const refreshed = await tryRefresh(session.refresh_token)
    if (refreshed) return request<T>(path, init, false)
  }

  if (!res.ok) {
    let envelope: ApiError
    try { envelope = await res.json() as ApiError }
    catch { envelope = { error: { code: 'INTERNAL', message: `HTTP ${res.status}`, request_id: '' } } }
    throw new ApiHttpError(envelope)
  }
  if (res.status === 204) return undefined as T
  return await res.json() as T
}

let refreshing: Promise<boolean> | null = null

async function tryRefresh(refreshToken: string): Promise<boolean> {
  refreshing ??= (async () => {
    try {
      const res = await fetch(BASE + '/auth/refresh', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ refresh_token: refreshToken }) })
      if (!res.ok) return false
      const data = await res.json() as { access_token: string; expires_in?: number }
      const current = loadSession()
      if (current) saveSession({ ...current, access_token: data.access_token, expires_in: data.expires_in })
      return true
    } catch { return false }
    finally { setTimeout(() => { refreshing = null }, 0) }
  })()
  return refreshing
}

/* ---- M1 已有后端接口 ---- */

export const http = {
  async register(email: string, password: string, locale: Locale, displayName: string): Promise<HttpSession> {
    const data = await request<HttpSession>('/auth/register', { method: 'POST', body: JSON.stringify({ email, password, locale, display_name: displayName }) })
    saveSession(data)
    return data
  },
  async login(email: string, password: string): Promise<HttpSession> {
    const data = await request<HttpSession>('/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) })
    saveSession(data)
    return data
  },
  logout(): void {
    const s = loadSession()
    if (s?.access_token) void fetch(BASE + '/auth/logout', { method: 'POST', headers: { Authorization: `Bearer ${s.access_token}` } }).catch(() => {})
    saveSession(null)
  },
  async patchMe(patch: Partial<Pick<User, 'locale' | 'display_name' | 'memory_enabled'>>): Promise<User> {
    return request<User>('/auth/me', { method: 'PATCH', body: JSON.stringify(patch) })
  },
  async guestSession(): Promise<{ guest_token: string; device_id: string }> {
    return request<{ guest_token: string; device_id: string }>('/guest/session', { method: 'POST' })
  },
  config(): Promise<{ locales: Locale[]; rhythm: Record<string, { poi_cap: number; walk_cap: number }>; anon: { device_daily: number; ip_daily: number }; demo: boolean }> {
    return request('/meta/config', { method: 'GET' })
  },
}
