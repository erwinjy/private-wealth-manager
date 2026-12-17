import { request } from './client'
export const tasks = ['chat','analysis','coding','summarize','research','structured_output'] as const
export type Task = typeof tasks[number]
export interface AIModel { key: string; model: string; enabled: boolean; endpoint: string; provider?: string; provider_id?: string; cloud?: boolean; local_protocol: string; connection?: {cloud_allowed:boolean;has_credential:boolean;output_limit:number;context_bytes:number;timeout_seconds:number;rate_card:ModelConnection['rate_card']|null}|null }
export interface AIProvider { id: string; kind: string; endpoint: string; status: 'ONLINE' | 'OFFLINE' | 'PROTOCOL_ERROR'; reason: string | null; models: AIModel[]; complete: boolean }
export interface ModelCatalog { providers: AIProvider[]; configured_models: AIModel[]; default_key: string | null; default_invalid: boolean; task_routes: Partial<Record<Task,string[]>>; can_configure: boolean; configuration_revision: string; discovery_location: string; financial_writes: 0 }
export interface AnalysisResult { status: string; analysis: string | null; model_key?: string; reason?: string; financial_writes: 0; attempts?: { key: string; state: string; called: boolean }[] }
export interface ModelConnection {
  provider: 'local' | 'openai' | 'compatible'; endpoint: string; model: string;
  local_protocol: 'ollama' | 'openai-compatible'; api_key?: string;
  enabled: boolean; cloud_allowed: boolean;
  output_limit?:number;context_bytes?:number;timeout_seconds?:number;
  rate_card?: {version:string;effective_at:string;currency:string;input_per_million:string;output_per_million:string}
}
export interface ConnectionCheck { status:string;reason:string|null;models:string[];selected_model_available:boolean;inference_verified:false;financial_writes:0 }
export interface InferenceCheck extends AnalysisResult {inference_verified:boolean;synthetic_context_only:true;usage?:{input_units:number;output_units:number};cost?:string|null;cost_currency?:string|null;idempotent_replay:boolean}
export const ai = {
  models: () => request<ModelCatalog>('/s12/models'),
  health: () => request<ModelCatalog>('/s12/models/health'),
  configure: (catalog: ModelCatalog, body: {action: string; key: string; task?: Task; keys?: string[]}) => request<ModelCatalog>('/s12/models/configuration', { method: 'POST', body: JSON.stringify({...body, expected_revision: catalog.configuration_revision}) }),
  saveConnection: (catalog: ModelCatalog, body: ModelConnection) => request<ModelCatalog>('/s12/models/connections', {method:'POST',body:JSON.stringify({...body,expected_revision:catalog.configuration_revision})}),
  checkConnection: (body: ModelConnection) => request<ConnectionCheck>('/s12/models/connections/check', {method:'POST',body:JSON.stringify(body)}),
  testInference: (key:string, body:{cloud_consent:boolean;budget:string;budget_currency:string}, requestKey:string) => request<InferenceCheck>(`/s12/models/${encodeURIComponent(key)}/test`, {method:'POST',headers:{'Idempotency-Key':requestKey},body:JSON.stringify(body)}),
  analyze: (body: Record<string,unknown>, key: string) => request<AnalysisResult>('/s12/analysis', { method:'POST', headers: {'Idempotency-Key':key}, body: JSON.stringify(body) }),
}
export function modelStatus(catalog: ModelCatalog, model: AIModel) {
  if (model.cloud) return 'UNVERIFIED'
  const provider = catalog.providers.find(p => p.endpoint === model.endpoint)
  if (!provider || provider.status !== 'ONLINE') return provider?.status ?? 'OFFLINE'
  return provider.models.some(m=>m.key === model.key) ? 'ONLINE' : 'MODEL_UNAVAILABLE'
}
