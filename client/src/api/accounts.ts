import { request } from './client'

export interface AccountMetadata {
  id:number;name:string;alias:string|null;platform:string;institution_type:string;account_type:string
  currency:string;owner_id:number;active:boolean;note:string;scope:string;quality:'UNKNOWN'
  semantics:'CURRENT_OPERATIONAL_METADATA_NOT_BALANCE_OR_HISTORICAL_TRUTH';metadata_fingerprint:string
}
export interface AccountPreview {fingerprint:string;operation:'CREATE'|'RENAME';is_financial_truth:false;quality:'MANUAL_CONFIRMED'}
export const accountOperations={
  page:(cursor=0)=>request<{items:AccountMetadata[];next_cursor:number|null}>(`/client/accounts?limit=50&cursor=${cursor}`),
  detail:(id:number)=>request<AccountMetadata>(`/client/accounts/${id}`),
  preview:(intent:Record<string,unknown>)=>request<AccountPreview>('/client/accounts/preview',{method:'POST',body:JSON.stringify(intent)}),
  confirm:(intent:Record<string,unknown>,fingerprint:string)=>request<{account_id:number;replayed:boolean;is_financial_truth:false}>('/client/accounts/confirm',{method:'POST',body:JSON.stringify({...intent,fingerprint,explicit_confirmation:true})}),
}
