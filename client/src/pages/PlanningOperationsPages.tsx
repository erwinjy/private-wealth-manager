import { useState } from 'react'
import { modules } from '../api/modules'
import { useCutoff, CutoffControls } from '../context/CutoffContext'
import { useRemoteResource } from '../hooks/useRemoteResource'
import { ResourceState, StatusBadge } from '../components/Status'
import { PlanningDeclaration } from '../components/PlanningDeclaration'
import { formatMoney } from '../utils/money'

const money=(value:string|null,currency:string)=>value===null?'UNKNOWN':formatMoney(value,currency)
export function InsurancePage(){
  const {economicAsOf,knowledgeAsOf}=useCutoff()
  const [paging,setPaging]=useState({identity:'',cursor:0})
  const identity=`${economicAsOf}|${knowledgeAsOf}`,cursor=paging.identity===identity?paging.cursor:0
  const resource=useRemoteResource(()=>modules.insurance(economicAsOf,knowledgeAsOf,cursor),[economicAsOf,knowledgeAsOf,cursor])
  const ready=resource.data&&!['LOADING','REFRESHING','STALE','ERROR'].includes(resource.state)
  return <div className="page module-read-page"><header className="page-title split"><div><h1>保险与保障</h1><p>保额不是现有资产。保单与保费假设不直接生成消费或账务事实。</p></div><CutoffControls/></header>
    <ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/><PlanningDeclaration kind="insurance" onCreated={resource.refresh}/>
    {ready&&<div className="module-read-list">{resource.data!.items.map(item=><article key={item.id}><h2>{item.provider} · {item.protection_type}</h2><StatusBadge value={item.evidence_quality}/><dl><div><dt>保障金额</dt><dd>{money(item.coverage_amount,item.currency)}</dd></div><div><dt>年度保费</dt><dd>{money(item.annual_premium,item.currency)}</dd></div><div><dt>保障期间</dt><dd>{item.coverage_start} — {item.coverage_end??'UNKNOWN'}</dd></div><div><dt>来源</dt><dd>{item.source_reference}</dd></div></dl></article>)}{resource.data!.items.length===0&&<p>当前截止范围内没有正式保单证据。</p>}</div>}
    <nav className="module-pagination" aria-label="保险分页"><button disabled={cursor===0||!ready} onClick={()=>setPaging({identity,cursor:0})}>返回首批</button><span>每批最多 50 条</span><button disabled={!ready||resource.data?.next_cursor==null} onClick={()=>{if(resource.data?.next_cursor!=null)setPaging({identity,cursor:resource.data.next_cursor})}}>下一批</button></nav>
  </div>
}
export function CashflowPage(){
  const {economicAsOf,knowledgeAsOf}=useCutoff()
  const [month,setMonth]=useState(''),[currency,setCurrency]=useState('')
  const [query,setQuery]=useState<{month:string;currency:string}|null>(null)
  const resource=useRemoteResource(async()=>{
    if(!query)return null
    const data=await modules.forecast(economicAsOf,knowledgeAsOf,query.month,query.currency)
    if(data.is_financial_truth!==false||data.truth_mode!=='FORWARD_ASSUMPTION_FORECAST')throw new Error('预测契约不正确，禁止显示为财务事实。')
    return data
  },[economicAsOf,knowledgeAsOf,query])
  const data=resource.data
  return <div className="page module-read-page"><header className="page-title split"><div><h1>现金流计划</h1><p>基于已有预算假设的服务端预测，不等于真实余额，不在客户端合计金额。</p></div><CutoffControls/></header>
    <form className="declaration-editor" onSubmit={e=>{e.preventDefault();setQuery({month,currency})}}><label>预测月份<input type="month" required value={month} onChange={e=>setMonth(e.target.value)}/></label><label>预测币种<input required minLength={3} maxLength={3} value={currency} onChange={e=>setCurrency(e.target.value.toUpperCase())}/></label><button type="submit">查看服务预测</button></form>
    {query&&<ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/>}
    {data&&!['LOADING','REFRESHING','STALE','ERROR'].includes(resource.state)&&<section className="plain-detail"><StatusBadge value={data.status}/><p>FORWARD_ASSUMPTION_FORECAST · 非 Financial Truth</p><dl><div><dt>预测收入</dt><dd>{money(data.income,data.currency)}</dd></div><div><dt>预测支出</dt><dd>{money(data.expense,data.currency)}</dd></div><div><dt>预测净流量</dt><dd>{money(data.net_cash_flow,data.currency)}</dd></div><div><dt>证据不足原因</dt><dd>{data.reason??'NONE'}</dd></div></dl>{data.sources.map(s=><p key={s.budget_id}>预算证据 {s.budget_id} · {s.quality} · {s.source_reference}</p>)}</section>}
  </div>
}
