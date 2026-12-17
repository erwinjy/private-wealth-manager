import { useRef, useState, type FormEvent } from 'react'
import { request } from '../api/client'
import { isAwareTimestamp } from '../api/planningCommands'
interface Context {target_binding:string;format:'PWOS_RD_TRANSFER_V1';ownership:'HOUSEHOLD_NOT_ERWIN_PERSONAL'}
interface Preview {fingerprint:string;bundle_sha256:string;source_rows:number;account_aliases:number;existing_fact_count:number;financial_facts_to_confirm:number;ownership:'HOUSEHOLD_NOT_ERWIN_PERSONAL';status:'REVIEW_REQUIRED';writes_database:false;auto_posted:false;knowledge_policy:string}
interface Result {source_evidence_id:number;source_rows:number;account_aliases:number;confirmed_facts:number;status:'RD_ONBOARDING_CONFIRMED';replayed:boolean;auto_posted:false;balance_quality:'REVIEW_REQUIRED';ownership:'HOUSEHOLD_NOT_ERWIN_PERSONAL'}
type Intent={bundle_json:string;expected_bundle_sha256:string;reason:string;source_reference:string;recorded_at:string;idempotency_key:string;import_run_id:string;confirm_existing_fact:boolean}
const fields=[['source_reference','来源与已确认决策依据'],['reason','本次接入原因'],['recorded_at','本次 NAS 确认时间（含时区）']] as const
export function RDTransferReview(){
  const [open,setOpen]=useState(false),[context,setContext]=useState<Context|null>(null),[file,setFile]=useState<File|null>(null)
  const [values,setValues]=useState<Record<string,string>>({}),[history,setHistory]=useState(false),[ack,setAck]=useState(false)
  const [review,setReview]=useState<{intent:Intent;result:Preview}|null>(null),[success,setSuccess]=useState(''),[error,setError]=useState('')
  const [busy,setBusy]=useState(false),[uncertain,setUncertain]=useState(false);const lock=useRef(false)
  async function start(){
    if(lock.current)return;lock.current=true;setBusy(true);setError('')
    try{const c=await request<Context>('/client/rd-transfer/context')
      if(c.format!=='PWOS_RD_TRANSFER_V1'||c.ownership!=='HOUSEHOLD_NOT_ERWIN_PERSONAL'||!/^[a-f0-9]{64}$/.test(c.target_binding))throw Error('invalid context')
      setContext(c);setOpen(true)
    }catch{setError('RD 接入入口或家庭授权不可用；未传输文件、未导入。')}
    finally{lock.current=false;setBusy(false)}
  }
  async function preview(event:FormEvent){
    event.preventDefault();if(lock.current||uncertain)return
    if(!context||!file||file.size>8*1024*1024||!isAwareTimestamp(values.recorded_at??'')){setError('请选择当前家庭的 RD 接入包，并明确填写含时区确认时间。');return}
    lock.current=true;setBusy(true);setError('')
    try{const raw=await file.text();const parsed=JSON.parse(raw)
      if(parsed.format!=='PWOS_RD_TRANSFER_V1'||parsed.target_binding!==context.target_binding)throw Error('wrong household')
      const bytes=new TextEncoder().encode(raw)
      if(bytes.length>8*1024*1024)throw Error('oversize')
      const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),v=>v.toString(16).padStart(2,'0')).join('')
      const key=crypto.randomUUID()
      const intent:Intent={bundle_json:raw,expected_bundle_sha256:hash,reason:(values.reason??'').trim(),
        source_reference:(values.source_reference??'').trim(),recorded_at:values.recorded_at.trim(),
        idempotency_key:`rd-transfer-${key}`,import_run_id:`rd-run-${key}`,confirm_existing_fact:history}
      const result=await request<Preview>('/client/rd-transfer/preview',{method:'POST',body:JSON.stringify(intent)})
      if(result.bundle_sha256.toLowerCase()!==hash||!/^[a-f0-9]{64}$/.test(result.fingerprint)||result.writes_database!==false
        ||result.auto_posted!==false||result.ownership!=='HOUSEHOLD_NOT_ERWIN_PERSONAL'||result.status!=='REVIEW_REQUIRED'
        ||!Number.isSafeInteger(result.source_rows)||result.source_rows<1||result.source_rows>10000
        ||!Number.isSafeInteger(result.account_aliases)||result.account_aliases<1||result.account_aliases>50
        ||result.existing_fact_count<0||result.existing_fact_count>1
        ||result.financial_facts_to_confirm!==(history?result.existing_fact_count:0))throw Error('invalid preview')
      setReview({intent,result});setAck(false)
    }catch{setError('接入包、家庭范围或预览合同不匹配。未确认，不会导入或记账。')}
    finally{lock.current=false;setBusy(false)}
  }
  async function confirm(){
    if(!review||!ack||lock.current||uncertain)return;lock.current=true;setBusy(true);setError('')
    try{const r=await request<Result>('/client/rd-transfer/confirm',{method:'POST',body:JSON.stringify({...review.intent,
        fingerprint:review.result.fingerprint,explicit_confirmation:true,confirm_household_ownership:true})})
      if(r.status!=='RD_ONBOARDING_CONFIRMED'||r.auto_posted!==false||r.balance_quality!=='REVIEW_REQUIRED'
        ||r.ownership!=='HOUSEHOLD_NOT_ERWIN_PERSONAL'||r.source_rows!==review.result.source_rows
        ||r.account_aliases!==review.result.account_aliases||r.confirmed_facts!==review.result.financial_facts_to_confirm)throw Error('invalid result')
      setSuccess(`接入已确认：${r.source_rows} 条来源、${r.account_aliases} 个家庭账户、${r.confirmed_facts} 条明确选择的原确认事实。余额证据不足仍为 REVIEW_REQUIRED；原 Windows 数据未覆盖。`)
    }catch{setUncertain(true);setError('未得到可信成功确认。保留当前请求，不要换标识重复提交；先核查服务端结果。')}
    finally{lock.current=false;setBusy(false)}
  }
  return <section className="declaration-editor" aria-label="真实 RD 独立接入"><h2>真实 RD 独立接入</h2><p>仅接受当前家庭哈希绑定的接入包；不整库覆盖，不把家庭所有权改成个人所有权。原确认历史作为审计证据保留，NAS 不假装过去已知道这些记录。</p>
    {!open?<button disabled={busy} onClick={start}>打开 RD 接入流程</button>:success?<p role="status">{success}</p>:review?<div className="declaration-review"><h3>只读接入预览</h3><dl>
      <div><dt>来源记录 / 独立账户</dt><dd>{review.result.source_rows} / {review.result.account_aliases}</dd></div>
      <div><dt>明确选择的原确认事实</dt><dd>{review.result.financial_facts_to_confirm}</dd></div>
      <div><dt>包 SHA256</dt><dd style={{overflowWrap:'anywhere'}}>{review.result.bundle_sha256}</dd></div>
      <div><dt>质量边界</dt><dd>REVIEW_REQUIRED；不补造余额</dd></div></dl>
      <label><input type="checkbox" checked={ack} disabled={busy||uncertain} onChange={e=>setAck(e.target.checked)}/>我确认来源属于当前家庭，已核对包及原确认历史；未知、冲突和未确认记录继续隔离。</label>
      <button disabled={busy||uncertain} onClick={()=>setReview(null)}>返回修改 RD 接入</button>
      <button disabled={!ack||busy||uncertain} onClick={confirm}>确认 RD 接入</button>
    </div>:<form onSubmit={preview}><label>当前家庭接入绑定（用于本地打包）<input readOnly value={context?.target_binding??''}/></label>
      <label>本地 RD 接入包<input type="file" accept=".json,application/json" required={!file} onChange={e=>setFile(e.target.files?.[0]??null)}/></label>
      {fields.map(([key,label])=><label key={key}>{label}<input required maxLength={key==='recorded_at'?64:256} value={values[key]??''} onChange={e=>setValues(v=>({...v,[key]:e.target.value}))}/></label>)}
      <label><input type="checkbox" checked={history} onChange={e=>setHistory(e.target.checked)}/>同时迁入包内已经确认且符合原核心语义的单条事实（默认不选择）</label>
      <button disabled={busy||uncertain} type="submit">只读 RD 预览</button></form>}
    {error&&<p role="alert">{error}</p>}
  </section>
}
