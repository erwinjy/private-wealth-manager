import { ApiContractError, request } from './client'
import { authCsrf, prepareSession, requireLogin } from './auth'

// This file is published through the existing signed static release channel.
// It contains public endpoint metadata only; never credentials or a command.
const DISCOVERY_PATH = '/operations-control-plane.json'
let enrolledOrigin: string | null | undefined

export async function boundedOperationsJson(response: Response, limit: number) {
  const reader = response.body?.getReader()
  if (!reader) throw new Error('运维响应为空')
  const chunks: Uint8Array[] = []; let bytes = 0
  try {
    while (true) {
      const chunk = await reader.read()
      if (chunk.done) break
      bytes += chunk.value.byteLength
      if (bytes > limit) { await reader.cancel(); throw new Error('运维响应超出安全上限') }
      chunks.push(chunk.value)
    }
  } finally { reader.releaseLock() }
  const raw = new Uint8Array(bytes); let offset = 0
  for (const chunk of chunks) { raw.set(chunk, offset); offset += chunk.byteLength }
  return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(raw))
}

export async function discoverOperationsOrigin(): Promise<string | null> {
  enrolledOrigin = undefined
  const response = await fetch(DISCOVERY_PATH, { credentials: 'omit', cache: 'no-store',
    redirect: 'error', referrerPolicy: 'no-referrer', signal: AbortSignal.timeout(5000) })
  // A missing static file on the existing SPA can return its HTML index. This
  // means NO enrollment, not an offline enrolled service or a success claim.
  if (response.status === 404 || (response.ok && !response.headers.get('Content-Type')?.includes('application/json'))) {
    enrolledOrigin = null
    return null
  }
  if (!response.ok) throw new Error('无法核验运维通道配置，不会改走未授权通道')
  const value = await boundedOperationsJson(response, 2048)
  if (!value || Object.keys(value).sort().join(',') !== 'format,gateway_source_sha256,origin' ||
      value.format !== 'PWOS_OPERATIONS_CONTROL_PLANE_V1' || typeof value.origin !== 'string' ||
      typeof value.gateway_source_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(value.gateway_source_sha256)) {
    throw new Error('运维通道配置格式无效')
  }
  const url = new URL(value.origin)
  if (url.protocol !== 'https:' || url.hostname !== window.location.hostname ||
      value.origin !== url.origin || url.username || url.password ||
      url.origin === window.location.origin) {
    throw new Error('运维通道必须使用已注册的同主机独立 HTTPS 入口')
  }
  enrolledOrigin = url.origin
  return enrolledOrigin
}

export async function operationsRequest<T>(path: string, init: RequestInit = {}, refreshDiscovery = false): Promise<T> {
  if (!/^\/admin\/operations(?:\/jobs\/[a-f0-9]{32}(?:\/progress-access)?)?$/.test(path)) {
    throw new Error('运维通道只允许固定 API 路径')
  }
  const origin = refreshDiscovery || enrolledOrigin === undefined ? await discoverOperationsOrigin() : enrolledOrigin
  if (origin === null) return request<T>(path, init)
  // The browser reaches this listener directly. It must not rely on the business
  // proxy surviving long enough to forward a mutation acknowledgement.
  const method = (init.method ?? 'GET').toUpperCase()
  if (!['GET','POST'].includes(method)) throw new Error('运维通道不支持该请求方式')
  if (method === 'POST' && !navigator.onLine) throw new Error('离线状态不能提交运维操作')
  await prepareSession()
  const csrf = authCsrf()
  const response = await fetch(origin + path, { method, body: init.body,
    cache: 'no-store', credentials: 'include', redirect: 'error', referrerPolicy: 'no-referrer',
    signal: AbortSignal.timeout(15000), headers: { 'Content-Type': 'application/json',
      ...(method === 'POST' && csrf ? { 'X-CSRF-Token': csrf } : {}) } })
  const payload = await boundedOperationsJson(response, 65536)
  if (!response.ok) {
    if (response.status === 401 && payload?.error?.code === 'AUTHENTICATION_REQUIRED') requireLogin()
    throw new ApiContractError(payload?.error?.code ?? 'INTERNAL_ERROR',
      payload?.error?.message ?? 'NAS 运维通道暂不可用', response.status)
  }
  return payload.data as T
}
