/** Browser session integration. Credentials/tokens never enter persistent storage. */
const base = import.meta.env.VITE_API_BASE ?? '/api'
type AuthState = 'unknown' | 'required' | 'authenticated'
type Session = { session_id: string; csrf_token: string; refresh_token: string; expires_at: string }
let state: AuthState = 'unknown'
let epoch = 0
let session: Session | null = null
let refreshFlight: Promise<boolean> | null = null
const listeners = new Set<() => void>()
function update(next: AuthState) { state = next; epoch++; for (const listener of listeners) listener() }
export const authEpoch = () => epoch
export const subscribeAuth = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener) } }
export const authState = () => state
export const authCsrf = () => session?.csrf_token ?? null
export function requireLogin() { session = null; update('required') }

async function exchange(path: string, payload: Record<string, string>): Promise<Session> {
  const response = await fetch(`${base}${path}`, { method: 'POST', credentials: 'same-origin', cache: 'no-store',
    headers: { 'Content-Type': 'application/json', 'X-PWOS-Session': '1' }, body: JSON.stringify(payload) })
  const body = await response.json()
  if (!response.ok) throw new Error(response.status === 429 ? '尝试次数过多，请稍后再试。' : '登录或会话验证失败，请核对用户名、密码或已有设备授权。')
  const data = body.data as Session
  if (!data || !data.session_id || !data.csrf_token || !data.refresh_token || !Number.isFinite(Date.parse(data.expires_at))) {
    throw new Error('认证服务返回不完整，未建立登录状态。')
  }
  return data
}
export async function login(deviceId: string, credential: string) {
  if (deviceId.trim().length < 8 || deviceId.trim().length > 128 || credential.length < 32 || credential.length > 256) {
    throw new Error('请填写有效的设备 ID 和授权凭据。')
  }
  session = await exchange('/auth/session', { device_id: deviceId.trim(), device_credential: credential })
  update('authenticated')
}
function validatePassword(username: string, password: string) {
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$/.test(username) || password.length < 15 || password.length > 128 || password.includes('\0')) {
    throw new Error('请填写有效用户名及 15–128 个字符的密码。')
  }
}
export async function passwordLogin(username: string, password: string) {
  validatePassword(username, password)
  session = await exchange('/auth/password/login', { username, password })
  update('authenticated')
}
export async function enrollPassword(username: string, password: string, deviceId: string, credential: string) {
  validatePassword(username, password)
  if (deviceId.length < 8 || credential.length < 32) throw new Error('首次设置需要现有设备授权，以绑定原有身份。')
  const response = await fetch(`${base}/auth/password/enroll`, { method: 'POST', credentials: 'same-origin', cache: 'no-store',
    headers: { 'Content-Type': 'application/json', 'X-PWOS-Session': '1' },
    body: JSON.stringify({ username, password, device_id: deviceId, device_credential: credential, explicit_confirmation: true }) })
  const body = await response.json()
  if (!response.ok) throw new Error('设置未完成，请核对已有授权；已经设置过密码时请直接登录。')
  const data = body.data as Session
  if (!data?.session_id || !data.csrf_token || !data.refresh_token || !Number.isFinite(Date.parse(data.expires_at))) throw new Error('认证返回不完整。')
  session = data; update('authenticated')
}
let resumeFlight: Promise<boolean> | null = null
export function resumeSession(): Promise<boolean> {
  if (state !== 'unknown') return Promise.resolve(state === 'authenticated')
  if (resumeFlight) return resumeFlight
  const issuedEpoch = epoch
  resumeFlight = (async () => {
    try {
      const recovered = await exchange('/auth/resume', {})
      if (epoch === issuedEpoch) { session = recovered; update('authenticated') }
      return authState() === 'authenticated'
    } catch {
      if (epoch === issuedEpoch) requireLogin()
      return false
    } finally { resumeFlight = null }
  })()
  return resumeFlight
}
export function refreshSession(): Promise<boolean> {
  if (!session) return Promise.resolve(false)
  if (refreshFlight) return refreshFlight
  const token = session.refresh_token
  refreshFlight = (async () => {
    try { session = await exchange('/auth/refresh', { refresh_token: token }); update('authenticated'); return true }
    catch { requireLogin(); return false }
    finally { refreshFlight = null }
  })()
  return refreshFlight
}
export async function prepareSession() {
  // Refresh only when a request is made, not a background keep-alive loop.
  if (session && Date.now() >= Date.parse(session.expires_at) - 30_000) return refreshSession()
  return true
}
export async function logout() {
  if (!session) { requireLogin(); return }
  const response = await fetch(`${base}/auth/logout`, { method: 'POST', credentials: 'same-origin', cache: 'no-store',
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': session.csrf_token } })
  if (!response.ok) throw new Error('服务端退出未确认，请重试；不会伪报已注销。')
  requireLogin()
}
