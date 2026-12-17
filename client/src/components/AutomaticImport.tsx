import { useEffect,useRef,useState } from 'react'
import { Link } from 'react-router-dom'
import { ApiContractError } from '../api/client'
import { automaticImports,importStateLabel,isImportActive,type ExtractedRecord,type ImportAccount,type ImportItem,type ImportSubmission } from '../api/automaticImports'
import { useRemoteResource } from '../hooks/useRemoteResource'
import { ResourceState,StatusBadge } from './Status'

export function ImportOutcome({item}:{item:ImportItem}){
  return <div className="import-outcome" aria-live="polite"><StatusBadge value={item.state} label={importStateLabel[item.state]}/><p>{item.message}</p>
    {item.result&&<div className="import-counts"><span>新增 <b>{item.result.synced_count}</b></span><span>重复跳过 <b>{item.result.duplicate_count}</b></span><span>无需计入 <b>{item.result.skipped_count}</b></span><span>需要补充 <b>{item.result.review_count}</b></span></div>}
    {item.result?.snapshot_ids.length?<p className="muted-copy">资产信息已保存为自动识别资料，尚未标记为已核实；原有已核实余额和完整持仓不会被覆盖。</p>:null}
    {!!item.result?.omitted_field_count&&<p>有 {item.result.omitted_field_count} 项辅助数据暂未计入，请在详情中查看说明。</p>}
  </div>
}

export function PlatformConfirmation({itemIds,suggestedPlatform='',savedAccountId,onDone,retry=false,effectiveDate,corrections,batchDate=false,dateRequired=false}:{itemIds:number[];suggestedPlatform?:string;savedAccountId?:number;onDone:()=>void;retry?:boolean;effectiveDate?:string;corrections?:ImportSubmission['corrections'];batchDate?:boolean;dateRequired?:boolean}){
  const resource=useRemoteResource(automaticImports.platforms,[])
  const [platform,setPlatform]=useState(suggestedPlatform),[account,setAccount]=useState(''),[needAccount,setNeedAccount]=useState(false)
  const [day,setDay]=useState('')
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[uncertain,setUncertain]=useState(false);const lock=useRef(false)
  const selected=resource.data?.platforms.find(p=>p.code===platform)
  async function submit(){
    if(lock.current||!platform||!itemIds.length||(dateRequired&&!day))return
    lock.current=true;setBusy(true);setError('');setUncertain(false)
    try{
      const selectedDate=day||effectiveDate
      await automaticImports.submit({item_ids:itemIds,platform,...(account?{account_id:Number(account)}:savedAccountId&&platform===suggestedPlatform?{account_id:savedAccountId}:{}),...(selectedDate?{effective_date:selectedDate}:{}),...(corrections?{corrections}:{}),retry})
      onDone()
    }catch(e){
      if(e instanceof ApiContractError){setError(e.message);if(e.details.reason==='ACCOUNT_SELECTION_REQUIRED')setNeedAccount(true)}
      else{setUncertain(true);setError('暂时没有收到处理结果，请先刷新查看。已接收的任务会保留，再次确认也会检查重复。')}
    }finally{lock.current=false;setBusy(false)}
  }
  return <section className="platform-confirmation" aria-label="确认平台并同步"><h3>{retry?'补充后继续处理':'这些文件来自哪个平台？'}</h3><p>确认后，由 NAS 本地识别、检查重复并同步；只有信息不清楚的记录需要补充。</p>
    <ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/>
    <label>来源平台<select value={platform} disabled={busy} onChange={e=>{setPlatform(e.target.value);setAccount('');setNeedAccount(false)}}><option value="">请选择平台</option>{resource.data?.platforms.filter(p=>p.accounts.length>0).map(p=><option key={p.code} value={p.code}>{p.label}</option>)}</select></label>
    {batchDate&&<div><label>这批资产资料的日期{dateRequired?'':'（选填）'}<input type="date" value={day} disabled={busy} onChange={e=>setDay(e.target.value)}/></label><p className="muted-copy">只有所选资产资料都对应同一天时才填写，一次用于这一批。交易日期仍按文件识别；不同日期的资产资料请分批选择。</p></div>}
    {needAccount&&selected&&<label>文件所属账户<select value={account} onChange={e=>setAccount(e.target.value)} disabled={busy}><option value="">请选择账户</option>{selected.accounts.map(a=><option key={a.id} value={a.id}>{a.name} · {a.currency}</option>)}</select></label>}
    {resource.state==='READY'&&!resource.data?.platforms.some(p=>p.accounts.length)&&<p>请先<Link to="/accounts">添加一个平台账户</Link>，之后即可自动匹配。</p>}
    <button className="primary-action" disabled={busy||!selected||itemIds.length===0||itemIds.length>20||(needAccount&&!account)||(dateRequired&&!day)||uncertain} onClick={()=>void submit()}>{busy?'正在提交…':retry?'保存补充并继续':'确认平台并同步'}{itemIds.length>1?`（${itemIds.length} 个文件）`:''}</button>
    {error&&<p role="alert">{error}{uncertain&&<button onClick={onDone}>刷新处理结果</button>}</p>}
  </section>
}

function RowSupplement({record,accounts,item,onDone}:{record:ExtractedRecord;accounts:ImportAccount[];item:ImportItem;onDone:()=>void}){
  const [opened,setOpened]=useState(false),[amount,setAmount]=useState(record.amount),[time,setTime]=useState(record.occurred_at.slice(0,19)),[order,setOrder]=useState(record.external_id??'')
  const [purpose,setPurpose]=useState(['INCOME','CASH_EXPENSE','REFUND','INTERNAL_TRANSFER'].includes(record.event_type)?record.event_type:''),[account,setAccount]=useState(''),[other,setOther]=useState('')
  const [busy,setBusy]=useState(false),[error,setError]=useState('');const lock=useRef(false)
  async function save(){
    if(lock.current)return
    lock.current=true;setBusy(true);setError('')
    try{
      await automaticImports.submit({item_ids:[item.item_id],platform:item.platform??item.suggested_platform,account_id:item.account_id,
        ...(item.effective_date?{effective_date:item.effective_date}:{}),retry:true,
        corrections:{[record.record_key]:{amount,occurred_at:time+'+08:00',external_id:order,...(purpose?{event_type:purpose}:{}),...(account?{payment_account_id:Number(account)}:{}),...(other?{counterpart_account_id:Number(other)}:{})}}})
      onDone();setOpened(false)
    }catch(e){setError(e instanceof ApiContractError?e.message:'没有收到处理结果，请刷新查看，暂时不要更改补充内容。')}
    finally{lock.current=false;setBusy(false)}
  }
  return <div className="import-record"><div><b>{record.merchant||'待核对交易'}</b><span>{record.amount} {record.currency}</span><small>{record.occurred_at.replace('T',' ')} · {record.payment_method||'账户待确认'}</small></div>
    <button disabled={busy} onClick={()=>setOpened(!opened)}>{opened?'收起':'核对这条'}</button>
    {opened&&<div className="import-supplement"><p>只补充这条有疑问的记录。原文件和已经同步的其他记录都会保留。</p>
      <label>金额<input inputMode="decimal" value={amount} onChange={e=>setAmount(e.target.value)} disabled={busy}/></label>
      <label>发生时间（北京时间）<input type="datetime-local" step="1" value={time} onChange={e=>setTime(e.target.value)} disabled={busy}/></label>
      <label>交易单号<input value={order} onChange={e=>setOrder(e.target.value)} maxLength={80} disabled={busy}/></label>
      <label>这笔是什么<select value={purpose} onChange={e=>setPurpose(e.target.value)} disabled={busy}><option value="">保持文件中的用途</option><option value="CASH_EXPENSE">日常支出</option><option value="INCOME">收入</option><option value="REFUND">退款</option><option value="INTERNAL_TRANSFER">自己账户之间的转账</option></select></label>
      <label>实际付款或收款账户<select value={account} onChange={e=>setAccount(e.target.value)} disabled={busy}><option value="">按文件自动匹配</option>{accounts.map(a=><option key={a.id} value={a.id}>{a.name} · {a.platform} · {a.currency}</option>)}</select></label>
      {purpose==='INTERNAL_TRANSFER'&&<label>转账另一端账户<select value={other} onChange={e=>setOther(e.target.value)} disabled={busy}><option value="">请选择账户</option>{accounts.filter(a=>String(a.id)!==account).map(a=><option key={a.id} value={a.id}>{a.name} · {a.currency}</option>)}</select></label>}
      <button disabled={busy||!amount||!time||!order} onClick={()=>void save()}>{busy?'正在提交…':'保存这条补充并继续'}</button>{error&&<p role="alert">{error}</p>}
    </div>}
  </div>
}

export function AutomaticImportDetail({itemId}:{itemId:number}){
  const resource=useRemoteResource(()=>automaticImports.detail(itemId),[itemId]);const platforms=useRemoteResource(automaticImports.platforms,[])
  const [day,setDay]=useState(''),[dateError,setDateError]=useState(''),[savingDate,setSavingDate]=useState(false)
  const [sourceOpen,setSourceOpen]=useState(false)
  const dateLock=useRef(false)
  const item=resource.data
  useEffect(()=>{if(!item||!isImportActive(item.state))return;const timer=window.setInterval(()=>void resource.refresh(),2000);return()=>window.clearInterval(timer)},[item?.state,resource.refresh])
  const dateNeeded=item?.issues.some(i=>i.code==='SNAPSHOT_DATE_REQUIRED'||i.code==='SNAPSHOT_DATE_CONFLICT')
  const accounts=platforms.data?.platforms.flatMap(p=>p.accounts)??[]
  const rowIssues=new Set(item?.issues.map(i=>i.locator))
  async function saveDate(){
    if(!item||dateLock.current)return;dateLock.current=true;setSavingDate(true);setDateError('')
    try{await automaticImports.submit({item_ids:[itemId],platform:item.platform??item.suggested_platform,account_id:item.account_id,effective_date:day,retry:true});await resource.refresh()}
    catch(e){setDateError(e instanceof ApiContractError?e.message:'暂未收到处理结果，请先刷新查看。')}
    finally{dateLock.current=false;setSavingDate(false)}
  }
  return <section className="automatic-import-detail"><ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/>{item&&<>
    <ImportOutcome item={item}/>
    {item.state==='WAITING_PLATFORM'&&<PlatformConfirmation key={itemId} itemIds={[itemId]} suggestedPlatform={item.suggested_platform} onDone={resource.refresh}/>}
    {item.issues.length>0&&<section className="import-issues"><h3>需要补充的信息</h3>{item.issues.map((issue,i)=><p key={i}>{issue.message}</p>)}</section>}
    {item.can_retry&&<>{dateNeeded&&<label>这份资产资料对应哪一天？<input type="date" value={day} onChange={e=>setDay(e.target.value)}/></label>}
      {dateNeeded?<><button disabled={!day||savingDate} onClick={()=>void saveDate()}>{savingDate?'正在提交…':'保存日期并继续'}</button>{dateError&&<p role="alert">{dateError}</p>}</>:
        <PlatformConfirmation itemIds={[itemId]} suggestedPlatform={item.platform??item.suggested_platform} savedAccountId={item.account_id} retry effectiveDate={item.effective_date??undefined} onDone={resource.refresh}/>}
    </>}
    {item.extraction?.snapshot&&<details open><summary>识别到的资产信息</summary><p>资料日期：{item.extraction.snapshot.date??'需要补充'}</p><dl>{Object.entries(item.extraction.snapshot.fields).map(([key,value])=><div key={key}><dt>{{total_asset:'总资产',cash:'可用余额',daily_pnl:'当日收益',cumulative_pnl:'累计收益'}[key]??key}</dt><dd>{value} 元</dd></div>)}</dl><p>{item.extraction.snapshot.positions.length} 项持仓；仅保存这份资料中识别到的内容。</p></details>}
    {!!item.extraction?.snapshot?.omitted_fields?.length&&<section aria-label="未采用的辅助数据"><h3>以下辅助数据暂未计入</h3><p>已识别清楚的金额照常保存。下列数据保留在原文件中，暂不用于计算：</p>{item.extraction.snapshot.omitted_fields.map((field,index)=><p key={index}>{{daily_pnl:'当日收益',cumulative_pnl:'累计收益',holding_pnl:'持有收益',return_pct:'收益率',quantity:'持有份额'}[field.field]??field.field}：{field.reason==='DIFFERENT_EFFECTIVE_DATE'?'对应另一天，未计入本日':'识别把握不足，暂未计入'}。</p>)}</section>}
    {item.extraction?.records.filter(r=>rowIssues.has(r.record_key)).map(record=><RowSupplement key={`${item.updated_at}-${record.record_key}`} record={record} accounts={accounts} item={item} onDone={resource.refresh}/>)}
    <p>{item.mime_type.startsWith('image/')||item.mime_type==='application/pdf'?<button aria-expanded={sourceOpen} onClick={()=>setSourceOpen(open=>!open)}>{sourceOpen?'收起原文件':'查看原文件'}</button>:<span className="muted-copy">原始表格已保存在 NAS，处理记录保留与原文件的对应关系。</span>}<button onClick={resource.refresh}>刷新处理结果</button></p>
    {sourceOpen&&<section className="import-source-preview" aria-label="原文件预览"><h3>原文件预览</h3>{item.mime_type.startsWith('image/')?<img src={automaticImports.sourceUrl(itemId)} alt="上传的原始图片"/>:<iframe title="上传的原始 PDF" src={automaticImports.sourceUrl(itemId)}/>}<button onClick={()=>setSourceOpen(false)}>收起原文件</button></section>}
  </>}</section>
}
