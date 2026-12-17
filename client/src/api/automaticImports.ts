import { request } from './client'
export type ImportState='WAITING_PLATFORM'|'QUEUED'|'RECOGNIZING'|'SYNCING'|'SYNCED'|'NEEDS_ATTENTION'|'FAILED'
export interface ImportAccount {id:number;name:string;platform:string;currency:string}
export interface ImportPlatform {code:string;label:string;accounts:ImportAccount[]}
export interface ImportIssue {code:string;locator:string;message:string}
export interface ImportOmission {field:string;locator:string;reason:'LOW_CONFIDENCE'|'DIFFERENT_EFFECTIVE_DATE'}
export interface ImportResult {synced_count:number;omitted_field_count?:number;duplicate_count:number;review_count:number;skipped_count:number;source_evidence_id:number;ledger_entry_ids:number[];snapshot_ids:number[];snapshot_quality:string|null;authoritative_snapshot_created:false}
export interface ExtractedRecord {record_key:string;locator:string;occurred_at:string;external_id:string|null;amount:string;currency:string;nature:string;event_type:string;merchant:string;payment_method:string;issue_code:string|null}
export interface ImportItem {item_id:number;filename_safe:string;mime_type:string;size:number;received_at:string;state:ImportState;message:string;suggested_platform:string;platform:string|null;platform_label:string;account_id:number;account_name:string;updated_at:string|null;result:ImportResult|null;issues:ImportIssue[];can_retry:boolean;effective_date?:string|null;extraction?:{kind:string|null;snapshot:{date:string|null;fields:Record<string,string>;positions:Record<string,string>[];quality:string;omitted_fields?:ImportOmission[]}|null;records:ExtractedRecord[]}}
export interface ImportCorrection {amount?:string;occurred_at?:string;external_id?:string;event_type?:string;payment_account_id?:number;counterpart_account_id?:number}
export interface ImportSubmission {item_ids:number[];platform:string;account_id?:number;effective_date?:string;corrections?:Record<string,ImportCorrection>;retry?:boolean}
export const importStateLabel:Record<ImportState,string>={WAITING_PLATFORM:'确认平台',QUEUED:'等待识别',RECOGNIZING:'正在识别',SYNCING:'正在同步',SYNCED:'同步完成',NEEDS_ATTENTION:'需要补充',FAILED:'处理未完成'}
export const isImportActive=(state:ImportState)=>['QUEUED','RECOGNIZING','SYNCING'].includes(state)
export const automaticImports={
  platforms:()=>request<{platforms:ImportPlatform[];processing_location:'NAS_LOCAL';external_uploads:false;batch_limit:20}>('/client/imports/platforms'),
  page:(cursor=0)=>request<{items:ImportItem[];next_cursor:number|null}>(`/client/imports?limit=50&cursor=${cursor}`),
  detail:(id:number)=>request<ImportItem>(`/client/imports/items/${id}`),
  submit:(body:ImportSubmission)=>request<{items:ImportItem[]}>('/client/imports/submit',{method:'POST',body:JSON.stringify({...body,confirm_platform_and_sync:true})}),
  receive:(platform:string,connection:'home_wifi'|'tailscale',account_id?:number)=>request<import('./types').ReceiveSessionData>('/client/imports/receive-sessions',{method:'POST',body:JSON.stringify({platform,connection,...(account_id?{account_id}:{}),confirm_platform_and_sync:true})}),
  sourceUrl:(id:number)=>`${import.meta.env.VITE_API_BASE??'/api'}/client/imports/items/${id}/source`,
}
