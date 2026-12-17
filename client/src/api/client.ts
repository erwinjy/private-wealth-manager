import type {
  AccountsData, AttentionData, CapabilitiesData, ConfirmData, DataEnvelope,
  FamilyWealthData, LedgerData, PreviewData, ReconciliationData,
  LiabilitiesData, LiabilityDetailData, ReceiveSessionData, InboxItemsData, InboxItem,
} from './types'
import { authCsrf, authEpoch, authState, prepareSession, refreshSession, requireLogin } from './auth'

const API_BASE = import.meta.env.VITE_API_BASE ?? '/api'
let csrfToken: string | null = null

export class ApiContractError extends Error {
  constructor(public code: string, message: string, public status: number, public details: Record<string, unknown> = {}) {
    super(message)
    this.name = 'ApiContractError'
  }
}

function query(params: Record<string, string | number | null | undefined>) {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) if (value !== null && value !== undefined && value !== '') search.set(key, String(value))
  const rendered = search.toString()
  return rendered ? `?${rendered}` : ''
}

export async function request<T>(path: string, init: RequestInit = {}, retried = false): Promise<T> {
  const method = (init.method ?? 'GET').toUpperCase()
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method) && typeof navigator !== 'undefined' && !navigator.onLine) {
    throw new ApiContractError('OFFLINE_READ_ONLY', '离线状态只允许查看已加载的数据', 503)
  }
  await prepareSession()
  const sessionCsrf = authCsrf() ?? csrfToken
  const issuedEpoch = authEpoch()
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    cache: 'no-store',
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      ...(sessionCsrf && !['GET', 'HEAD', 'OPTIONS'].includes(method) ? { 'X-CSRF-Token': sessionCsrf } : {}),
      ...(init.headers ?? {}),
    },
  })
  const payload = await response.json()
  if (response.status === 401 && payload?.error?.code === 'AUTHENTICATION_REQUIRED') {
    // A pre-login request must not invalidate a newer authenticated session.
    if (issuedEpoch !== authEpoch() && authState() === 'authenticated') {
      if (!retried && method === 'GET') return request<T>(path, init, true)
      throw new ApiContractError('AUTHENTICATION_REQUIRED', '旧请求未获认证，请重新操作。', 401)
    }
    // Never replay a mutation automatically: the server may already have acted.
    if (!retried && method === 'GET' && await refreshSession()) return request<T>(path, init, true)
    requireLogin()
  }
  if (!response.ok) {
    const error = payload?.error ?? {}
    throw new ApiContractError(error.code ?? 'INTERNAL_ERROR', error.message ?? '请求失败', response.status, error.details ?? {})
  }
  return (payload as DataEnvelope<T>).data
}

export function setCsrfToken(value: string | null) {
  csrfToken = value
}

export const s04 = {
  capabilities: () => request<CapabilitiesData>('/capabilities'),
  accounts: (asOf?: string) => request<AccountsData>(`/accounts${query({ as_of: asOf, scope: 'personal' })}`),
  liabilities: (economicAsOf: string) => request<LiabilitiesData>(
    `/liabilities${query({ economic_as_of: economicAsOf, scope: 'personal', currency: 'CNY' })}`,
  ),
  liability: (id: number, economicAsOf: string) => request<LiabilityDetailData>(
    `/liabilities/${id}${query({ economic_as_of: economicAsOf, scope: 'personal', currency: 'CNY' })}`,
  ),
  inboxItems: () => request<InboxItemsData>('/inbox/items'),
  inboxItem: (id: number) => request<{ item: InboxItem }>(`/inbox/items/${id}`),
  createReceiveSession: (accountId?: number, connection: 'home_wifi'|'tailscale' = 'home_wifi') => request<ReceiveSessionData>('/inbox/receive-sessions', {
    method: 'POST', body: JSON.stringify({ ...(accountId ? { account_id: accountId } : {}), connection }),
  }),
  receiveSession: (sessionId: string, token?: string) => request<ReceiveSessionData>(`/inbox/receive-sessions/${encodeURIComponent(sessionId)}`, {
    headers: token ? { 'X-Receive-Token': token } : {},
  }),
  revokeReceiveSession: (sessionId: string, token: string) => request<ReceiveSessionData>(
    `/inbox/receive-sessions/${encodeURIComponent(sessionId)}/revoke`,
    { method: 'POST', headers: { 'X-Receive-Token': token } },
  ),
  uploadInboxFile: (sessionId: string, token: string, body: { filename: string; mime_type: string; content_base64: string; account_id?: number }) => request<{ item: InboxItem }>(
    `/inbox/receive-sessions/${encodeURIComponent(sessionId)}/files`, { method: 'POST', headers: { 'X-Receive-Token': token }, body: JSON.stringify(body) },
  ),
  familyWealth: (economicAsOf: string, knowledgeAsOf?: string) => request<FamilyWealthData>(
    `/family-wealth-view${query({ economic_as_of: economicAsOf, knowledge_as_of: knowledgeAsOf, scope: 'personal', currency: 'CNY' })}`,
  ),
  ledger: (economicAsOf: string, knowledgeAsOf?: string, page = 1, account?: string) => request<LedgerData>(
    `/ledger${query({ economic_as_of: economicAsOf, knowledge_as_of: knowledgeAsOf, scope: 'personal', currency: 'CNY', account, page, page_size: 100 })}`,
  ),
  attention: (economicAsOf: string, knowledgeAsOf?: string) => request<AttentionData>(
    `/attention-required${query({ economic_as_of: economicAsOf, knowledge_as_of: knowledgeAsOf, scope: 'personal', currency: 'CNY' })}`,
  ),
  reconciliation: (economicAsOf: string, knowledgeAsOf?: string) => request<ReconciliationData>(
    `/reconciliation${query({ economic_as_of: economicAsOf, knowledge_as_of: knowledgeAsOf, mode: 'CURRENT_STATE_VALIDATION', scope: 'personal', currency: 'CNY' })}`,
  ),
  correctionPreview: (body: Record<string, unknown>) => request<PreviewData>('/corrections/preview', { method: 'POST', body: JSON.stringify(body) }),
  correctionConfirm: (body: Record<string, unknown>, idempotencyKey: string) => request<ConfirmData>('/corrections/confirm', {
    method: 'POST', headers: { 'Idempotency-Key': idempotencyKey }, body: JSON.stringify({ ...body, idempotency_key: idempotencyKey }),
  }),
}

export type S04Client = typeof s04
