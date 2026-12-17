import { request } from './client'
import type { DecimalString } from './types'

export interface PageData<T> { items: T[]; next_cursor: number | null; economic_as_of?: string; knowledge_as_of?: string | null; scope?: string }
export interface Goal { id: number; title: string; goal_type: string; target_amount: DecimalString; target_date: string; currency: string; evidence_quality: string; source_reference: string }
export interface Budget { id: number; category: string; flow_kind: string; monthly_amount: DecimalString; start_month: string; end_month: string; currency: string; evidence_quality: string; source_reference: string }
export interface Member { id: number; display_name: string; relation_type: string; evidence_quality: string; source_reference: string; effective_at: string; recorded_at: string }
export interface Position { position_id: number; instrument_name: string; currency?: string; market_value: DecimalString | null; cost_basis: DecimalString | null; realized_pnl: DecimalString | null; unrealized_pnl: DecimalString | null; status: string; as_of: string; provenance: { snapshot_source: string; snapshot_status: string; position_id: number } }
export interface RealAsset { id: number; name: string; asset_type: string; asset_subtype: string; currency: string; market_value: DecimalString | null; purchase_cost: DecimalString | null; valuation_as_of: string | null; data_quality: string; valuation_sources: string[] }
export interface Valuation { id: number; currency?: string; market_value: DecimalString; valuation_status: string; valuation_as_of: string; recorded_at: string; evidence_status: string; sources: string[] }
export interface Returns { status: string; twr: DecimalString | null; mwr: DecimalString | null; reason: string | null; mwr_reason?: string | null }
export interface HouseholdReport { net_worth: DecimalString | null; status: string | null; quality: string | null; economic_as_of: string; knowledge_as_of: string | null; performance: Returns; tax_status: string; benchmark_status: string; contradictions: Record<string, unknown>[] }
export interface Insurance { id: number; provider: string; protection_type: string; coverage_amount: DecimalString; annual_premium: DecimalString | null; currency: string; coverage_start: string; coverage_end: string | null; source_reference: string; evidence_quality: string }
export interface Forecast { status: string; reason: string | null; truth_mode: 'FORWARD_ASSUMPTION_FORECAST'; is_financial_truth: false; month: string; income: DecimalString | null; expense: DecimalString | null; net_cash_flow: DecimalString | null; currency: string; sources: {budget_id:number;quality:string;source_reference:string}[] }

function params(economic: string, knowledge: string, cursor = 0) {
  const query = new URLSearchParams({ economic_as_of: economic, scope: 'personal', limit: '50', cursor: String(cursor) })
  if (knowledge) query.set('knowledge_as_of', knowledge)
  return query
}
export const modules = {
  insurance: (e: string,k: string,c=0) => request<PageData<Insurance>>(`/protection/insurance?${params(e,k,c)}`),
  forecast: (e: string,k: string,month:string,currency:string) => {const p=params(e,k);p.delete('limit');p.delete('cursor');p.set('month',month);p.set('currency',currency);return request<Forecast>(`/planning/cashflow-forecast?${p}`)},
  goals: (e: string, k: string, c = 0) => request<PageData<Goal>>(`/planning/goals?${params(e,k,c)}`),
  budgets: (e: string, k: string, c = 0) => request<PageData<Budget>>(`/planning/budgets?${params(e,k,c)}`),
  members: (e: string, k: string, c = 0) => request<PageData<Member>>(`/household/members?${params(e,k,c)}`),
  positions: (e: string, k: string, c = 0) => request<PageData<Position>>(`/s11/performance/positions?${params(e,k,c)}`),
  realAssets: (e: string, k: string, c = 0) => request<PageData<RealAsset>>(`/real-assets?${params(e,k,c)}`),
  valuations: (id: number, e: string, k: string, c = 0) => request<PageData<Valuation>>(`/real-assets/${id}/valuations?${params(e,k,c)}`),
  report: (e: string, k: string) => { const p=params(e,k);p.delete('limit');p.delete('cursor');return request<HouseholdReport>(`/s11/reports/household?${p}`) },
}
