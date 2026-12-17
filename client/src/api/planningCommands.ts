import { request } from './client'

export type OperationKind = 'goal' | 'budget' | 'member' | 'insurance'
export interface PersonOption { id: number; code: string; display_name: string }
export interface PersonPage { items: PersonOption[]; next_cursor: number | null; semantics: 'CURRENT_OPERATIONAL_SELECTOR_NOT_FINANCIAL_TRUTH' }
export interface DeclarationResult { id?: number; person_id?: number; relationship_id?: number; scope: string; evidence_quality: string }
export const commandPaths: Record<OperationKind, string> = { goal: '/planning/goals', budget: '/planning/budgets', member: '/household/members', insurance: '/protection/insurance' }
export const planningCommands = {
  people: (cursor = 0) => request<PersonPage>(`/client/people?limit=50&cursor=${cursor}`),
  create: (kind: OperationKind, payload: Record<string, string | number | boolean | null>) => request<DeclarationResult>(commandPaths[kind], { method: 'POST', body: JSON.stringify(payload) }),
}

export const timestampPattern = '^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(\\.\\d{1,6})?(Z|[+-]\\d{2}:\\d{2})$'
export function isAwareTimestamp(value: string) { return new RegExp(timestampPattern).test(value) && Number.isFinite(Date.parse(value)) }
export function decimalInput(value: string) { return /^\d+(\.\d+)?$/.test(value) }
