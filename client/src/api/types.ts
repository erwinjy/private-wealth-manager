export type DecimalString = string

export type SurfaceState =
  | 'INITIAL' | 'LOADING' | 'READY' | 'REFRESHING' | 'EMPTY'
  | 'STALE' | 'REVIEW_REQUIRED' | 'OFFLINE_READONLY' | 'DEGRADED' | 'ERROR'

export interface Capability {
  capability_id: string
  enabled: boolean
  health: string
  packaged: boolean
  tested: boolean
  route?: string | null
}

export interface CapabilitiesData {
  candidate: string
  core_baseline: string
  schema: number
  api_version: string
  capabilities: Capability[]
  future_stage_capabilities: Record<string, boolean>
}

export interface WealthComponent {
  value: DecimalString | null
  status: string
  quality: string
  provenance: Array<{ module_id: string; updated_at: string | null }>
}

export interface FamilyWealthData {
  net_worth: DecimalString | null
  investable_assets: DecimalString | null
  cash: WealthComponent
  equities: WealthComponent
  bonds: WealthComponent
  gold: WealthComponent
  real_estate: WealthComponent
  retirement: WealthComponent
  provident_fund: WealthComponent
  liabilities: DecimalString | null
  data_quality: string
  alerts: string[]
  attention_required: boolean
  as_of: string
  knowledge_as_of: string | null
  provenance: { source: string; truth_mode: string; source_quality: string }
}

export interface AccountItem {
  id: number
  name: string
  platform: string
  alias: string | null
  type: string
  institution_type: string
  ownership: string
  scope: string
  status: string
  currency: string
  as_of: string | null
  quality: string
}

export interface AccountsData { items: AccountItem[]; count: number; scope: string; as_of: string | null }

export interface LiabilityItem {
  liability_id: number
  display_name: string
  liability_type: string
  institution: string | null
  account_id: number | null
  currency: string
  balance: DecimalString | null
  balance_status: string
  quality: string
  apr: DecimalString | null
  apr_status: string
  due_date: string | null
  due_date_status: string
  minimum_payment: DecimalString | null
  minimum_payment_status: string
  owner: string
  scope: string
  as_of: string
  last_updated: string | null
  reconciliation_status: string
  source_summary: string
}
export interface LiabilitiesData { items: LiabilityItem[]; count: number; total: DecimalString | null; currency: string; scope: string; as_of: string; quality: string; source: string }
export interface LiabilityDetailData extends LiabilityItem {
  repayment_history: Array<Record<string, unknown>>
  linked_account: string | null
  evidence: Array<Record<string, unknown>>
}

export interface ReceiveSessionData {
  session_id: string
  token?: string | null
  created_at: string
  expires_at: string
  status: 'ACTIVE' | 'EXPIRED' | 'REVOKED' | 'COMPLETED'
  received_count: number
  receive_url: string | null
  qr_image_data_url: string | null
  phone_reachable: boolean
  host_summary: string | null
  configuration_status: 'READY' | 'PWOS_RECEIVE_HOST_REQUIRED' | 'PHONE_REACHABLE_LAN_HOST_REQUIRED' | 'UNKNOWN'
}
export interface InboxItem {
  item_id: number
  received_at: string
  source_kind: string
  filename_safe: string
  content_hash: string
  mime_type: string
  size: number
  status: 'RECEIVED' | 'REVIEW_REQUIRED' | 'UNSUPPORTED' | 'FAILED'
  review_state: string
  account_id: number | null
  source_reference: string
}
export interface InboxItemsData { items: InboxItem[]; count: number }

export interface LedgerItem {
  entry_id: number
  transaction_id: number
  effective_at: string
  recorded_at: string
  posted_at: string
  event_type: string
  account_code: string
  debit: DecimalString
  credit: DecimalString
  amount: DecimalString
  currency: string
  status: string
  quality: string
  provenance: { transaction_id: number; providers: string[] }
}

export interface LedgerData {
  items: LedgerItem[]
  total: number
  page: number
  page_size: number
  economic_as_of: string
  knowledge_as_of: string | null
  truth_mode: string
}

export interface AttentionItem { kind: string; status: string; details: Record<string, unknown> }
export interface AttentionData { status: string; items: AttentionItem[]; count: number; economic_as_of: string }

export interface ReconciliationData {
  status: string
  reconciliation_state: string
  obligation_reconciliation_holds: boolean
  value: DecimalString | null
  contradictions: Array<Record<string, unknown>>
  economic_as_of: string | null
  knowledge_as_of: string | null
}

export interface ProposalData {
  id: number
  proposal_type: string
  state: string
  payload: Record<string, unknown>
  impact: Record<string, DecimalString | null>
  evidence: Record<string, unknown>
}

export interface PreviewData {
  writes_database: false
  status: string
  proposal: ProposalData
  preview_token: string
  preview_fingerprint: string
  target_version: string
  candidate: string
  token_version: number
}

export interface ConfirmData {
  status: string
  proposal: ProposalData
  idempotency_key: string
  confirmation_id: string
  idempotent_replay: boolean
}

export interface ApiErrorBody { code: string; message: string; details: Record<string, unknown> }
export interface ApiErrorEnvelope { error: ApiErrorBody }
export interface DataEnvelope<T> { data: T }
