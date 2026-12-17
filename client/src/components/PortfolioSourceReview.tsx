import { useRef, useState, type FormEvent } from 'react'
import { portfolioSource, type PortfolioSourcePreview } from '../api/portfolioSource'
import { isAwareTimestamp } from '../api/planningCommands'
import { formatMoney } from '../utils/money'
const fields=[['source_reference','来源 / 确认依据'],['reason','来源复核原因'],['recorded_at','实际确认时间（含时区）'],['idempotency_key','来源确认请求唯一标识']] as const
export function PortfolioSourceReview({itemId}:{itemId:number}){
  const [values,setValues]=useState<Record<string,string>>({}),[busy,setBusy]=useState(false)
  const [review,setReview]=useState<{intent:Record<string,unknown>;result:PortfolioSourcePreview}|null>(null)
  const [ack,setAck]=useState(false),[error,setError]=useState(''),[success,setSuccess]=useState(''),[uncertain,setUncertain]=useState(false)
  const lock=useRef(false)
  async function prepare(event:FormEvent){
    event.preventDefault();if(lock.current||uncertain)return
    if(!isAwareTimestamp(values.recorded_at??'')){setError('请填写含时区的实际确认时间；系统不会补造日期。');return}
    const intent={item_id:itemId,...Object.fromEntries(fields.map(([key])=>[key,(values[key]??'').trim()]))}
    lock.current=true;setBusy(true);setError('')
    try{const result=await portfolioSource.preview(intent)
      if(result.item_id!==itemId||result.writes_database!==false||result.auto_posted!==false||result.is_financial_truth!==false||result.classification_status!=='ESTIMATED'||!/^\d+(\.\d+)?$/.test(result.portfolio_total)||!/^[a-f0-9]{64}$/.test(result.fingerprint))throw Error('invalid preview')
      setReview({intent,result});setAck(false)
    }catch{setError('未获得有效资产来源预览。格式、金额、层级或完整性需要复核，不会自动入账。')}
    finally{lock.current=false;setBusy(false)}
  }
  async function confirm(){
    if(!review||!ack||lock.current||uncertain)return
    lock.current=true;setBusy(true);setError('')
    try{const result=await portfolioSource.confirm(review.intent,review.result.fingerprint)
      if(result.is_financial_truth!==false||result.auto_posted!==false||result.ledger_entry_count!==0||result.canonical_event_count!==0||result.classification_status!=='ESTIMATED')throw Error('invalid result')
      setSuccess(`已保存资产来源证据 #${result.source_evidence_id}。可在资产分类详情中按日期查看；分类仍为 ESTIMATED。本操作未修改财务真值，未创建交易或 Journal。`)
    }catch{setUncertain(true);setError('未获得确认成功结果。请保留原请求标识核查，不要换标识重复提交。')}
    finally{lock.current=false;setBusy(false)}
  }
  return <section className="declaration-editor" aria-label="资产 JSON 来源确认"><h2>资产 JSON 来源确认</h2><p>仅保存资产快照来源，不生成账户、交易或 Journal，也不会自动改变首页净资产。来源的日期精度为 DAY；成本缺失、未知及估算穿透分类继续保留。</p>
    {success?<p role="status">{success}</p>:review?<div className="declaration-review"><h3>只读来源预览</h3><dl><div><dt>快照日期</dt><dd>{review.result.snapshot_date} · DAY</dd></div><div><dt>来源总额</dt><dd>{formatMoney(review.result.portfolio_total,'CNY')}</dd></div><div><dt>账户 / 产品数</dt><dd>{review.result.account_count} / {review.result.product_count}</dd></div><div><dt>分类质量</dt><dd>ESTIMATED</dd></div><div><dt>来源 SHA256</dt><dd>{review.result.source_file_sha256}</dd></div></dl>
      <label><input type="checkbox" checked={ack} onChange={e=>setAck(e.target.checked)} disabled={busy||uncertain}/>我确认该文件中所有资产来源属于当前家庭，并已核对快照日期及金额；只确认来源证据，不将估算升级为已验证财务事实</label>
      <button disabled={busy||uncertain} onClick={()=>setReview(null)}>返回修改来源确认</button><button disabled={!ack||busy||uncertain} onClick={confirm}>确认资产来源证据（不记账）</button>
    </div>:<form onSubmit={prepare}>{fields.map(([key,label])=><label key={key}>{label}<input required maxLength={key==='recorded_at'?64:key==='idempotency_key'?128:256} value={values[key]??''} onChange={e=>setValues(old=>({...old,[key]:e.target.value}))}/></label>)}<button type="submit" disabled={busy||uncertain}>只读资产预览</button></form>}
    {error&&<p role="alert">{error}</p>}
  </section>
}
