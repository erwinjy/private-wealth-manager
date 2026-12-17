import { useRef, useState, type FormEvent } from 'react'
import { inboxReview, type SourcePreview } from '../api/inboxReview'
import { isAwareTimestamp } from '../api/planningCommands'
import { StatusBadge } from './Status'

const fields=[['source_reference','来源 / 确认依据'],['reason','来源复核原因'],['recorded_at','实际确认时间（含时区）'],['idempotency_key','来源确认请求唯一标识']] as const
export function InboxReview({itemId}:{itemId:number}){
  const [values,setValues]=useState<Record<string,string>>({}),[busy,setBusy]=useState(false)
  const [preview,setPreview]=useState<{intent:Record<string,unknown>;result:SourcePreview}|null>(null)
  const [anchors,setAnchors]=useState(false),[error,setError]=useState(''),[success,setSuccess]=useState(''),[uncertain,setUncertain]=useState(false)
  const lock=useRef(false)
  async function prepare(event:FormEvent){
    event.preventDefault();if(lock.current||uncertain)return
    const intent={item_id:itemId,...Object.fromEntries(fields.map(([key])=>[key,(values[key]??'').trim()]))}
    if(!isAwareTimestamp(values.recorded_at??'')){setError('需要明确填写含时区的确认时间，不会使用机器时间补值。');return}
    lock.current=true;setBusy(true);setError('')
    try{const result=await inboxReview.preview(intent);if(result.writes_database!==false||result.auto_posted!==false||result.item_id!==itemId||!/^[a-f0-9]{64}$/.test(result.fingerprint))throw Error('invalid preview');setPreview({intent,result});setAnchors(false)}
    catch{setError('未获得有效解析预览。文件可能是扫描件、未支持格式或完整性不符；不会自动入账。')}
    finally{lock.current=false;setBusy(false)}
  }
  async function confirm(){
    if(!preview||lock.current||uncertain||!preview.result.confirmation_supported)return
    lock.current=true;setBusy(true);setError('')
    try{const result=await inboxReview.confirm(preview.intent,preview.result.fingerprint,anchors);if(result.auto_posted!==false)throw Error('invalid result');setSuccess(`已保留来源证据 #${result.source_evidence_id}，${result.source_event_count} 条原始事件、${result.canonical_event_count} 条规范候选。候选不等于已记账；本操作不自动生成 Journal。`)}
    catch{setUncertain(true);setError('未获得来源入库成功确认。请核查原请求标识；本页不会自动重发，也不要换标识重复提交。')}
    finally{lock.current=false;setBusy(false)}
  }
  return <section className="declaration-editor" aria-label="来源解析与确认"><header><h2>来源解析与复核</h2></header><p>预览只读。PDF 使用已有确定性账单适配器；不支持的布局、低置信度及未分类记录继续保留待复核。JSON 目前仅预览，不在 NAS 上执行 SQLite 专用导入。</p>
    {success?<p role="status">{success}</p>:preview?<div className="declaration-review"><h3>解析预览</h3><StatusBadge value={preview.result.status}/><dl><div><dt>适配器</dt><dd>{preview.result.adapter}</dd></div><div><dt>记录数</dt><dd>{preview.result.record_count}</dd></div><div><dt>余额锚点</dt><dd>{preview.result.balance_anchor_count}</dd></div><div><dt>来源 SHA256</dt><dd>{preview.result.source_file_sha256}</dd></div></dl>
      {preview.result.diagnostics.map((note,index)=><p key={index}>{note}</p>)}
      {preview.result.balance_anchor_count>0&&<label><input type="checkbox" checked={anchors} onChange={e=>setAnchors(e.target.checked)} disabled={busy||uncertain}/>我已核对来源账户及账单日期，明确确认这些余额锚点；不将旧日期余额当作今天余额</label>}
      <button disabled={busy||uncertain} onClick={()=>setPreview(null)}>返回修改来源确认</button>
      {preview.result.confirmation_supported?<button disabled={busy||uncertain||(preview.result.balance_anchor_count>0&&!anchors)} onClick={confirm}>确认来源证据入库（不自动记账）</button>:<p role="status">此格式仅可预览，正式入库能力未开放。原文件保持不变。</p>}
    </div>:<form onSubmit={prepare}>{fields.map(([key,label])=><label key={key}>{label}<input required maxLength={key==='idempotency_key'?128:256} value={values[key]??''} onChange={e=>setValues(old=>({...old,[key]:e.target.value}))}/></label>)}<button type="submit" disabled={busy||uncertain}>只读解析预览</button></form>}
    {error&&<p role="alert">{error}</p>}
  </section>
}
