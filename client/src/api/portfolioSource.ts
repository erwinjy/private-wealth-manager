import { request } from './client'
export interface PortfolioSourcePreview { item_id:number;source_file_sha256:string;snapshot_date:string;currency:'CNY';portfolio_total:string;account_count:number;product_count:number;status:'REVIEW_REQUIRED';classification_status:'ESTIMATED';date_precision:'DAY';fingerprint:string;writes_database:false;auto_posted:false;is_financial_truth:false }
export interface PortfolioSourceResult { source_evidence_id:number;duplicate:boolean;replayed:boolean;status:'SOURCE_EVIDENCE_CONFIRMED';classification_status:'ESTIMATED';is_financial_truth:false;auto_posted:false;canonical_event_count:0;ledger_entry_count:0 }
export const portfolioSource={
  preview:(intent:Record<string,unknown>)=>request<PortfolioSourcePreview>('/client/portfolio-source/preview',{method:'POST',body:JSON.stringify(intent)}),
  confirm:(intent:Record<string,unknown>,fingerprint:string)=>request<PortfolioSourceResult>('/client/portfolio-source/confirm',{method:'POST',body:JSON.stringify({...intent,fingerprint,explicit_confirmation:true,confirm_household_source:true})}),
}
