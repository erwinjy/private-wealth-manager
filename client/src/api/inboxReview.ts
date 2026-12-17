import { request } from './client'
export interface Receipt {item_id:number;filename_safe:string;account_id:number;content_hash:string;mime_type:string;size:number;received_at:string;status:string}
export interface SourcePreview {item_id:number;kind:'STATEMENT_PDF'|'PORTFOLIO_JSON';record_count:number;balance_anchor_count:number;status:string;diagnostics:string[];adapter:string;confirmation_supported:boolean;source_file_sha256:string;fingerprint:string;writes_database:false;auto_posted:false}
export const inboxReview={
  page:(cursor=0)=>request<{items:Receipt[];next_cursor:number|null}>(`/client/inbox?limit=50&cursor=${cursor}`),
  preview:(intent:Record<string,unknown>)=>request<SourcePreview>('/client/inbox/preview',{method:'POST',body:JSON.stringify(intent)}),
  confirm:(intent:Record<string,unknown>,fingerprint:string,anchors:boolean)=>request<{source_evidence_id:number;source_event_count:number;canonical_event_count:number;ledger_entry_count:number;replayed:boolean;auto_posted:false}>('/client/inbox/confirm',{method:'POST',body:JSON.stringify({...intent,fingerprint,explicit_confirmation:true,confirm_balance_anchors:anchors})}),
}
