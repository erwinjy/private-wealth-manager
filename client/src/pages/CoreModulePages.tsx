import { useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'
import { modules, type PageData } from '../api/modules'
import { CutoffControls, useCutoff } from '../context/CutoffContext'
import { ResourceState, StatusBadge } from '../components/Status'
import { useRemoteResource } from '../hooks/useRemoteResource'
import { formatMoney } from '../utils/money'
import { PlanningDeclaration } from '../components/PlanningDeclaration'
import { FirstMemberDeclaration } from '../components/FirstMemberDeclaration'
import { ReportExport } from '../components/ReportExport'
import type { OperationKind } from '../api/planningCommands'

function moduleMoney(value: string | null | undefined, currency?: string): string {
  if (value == null || value === '' || !/^-?\d+(\.\d+)?$/.test(value)) return 'UNKNOWN'
  return formatMoney(value, currency?.trim() || '币种 UNKNOWN')
}

function ReadPage<T>({ title, description, load, renderItem, declaration }: { title: string; description: string; load: (e: string,k: string,c: number) => Promise<PageData<T>>; renderItem: (item: T) => ReactNode; declaration?: OperationKind }) {
  const { economicAsOf, knowledgeAsOf } = useCutoff()
  // Cursor resets with the full bitemporal identity; pages are never merged into totals.
  const identity = `${economicAsOf}|${knowledgeAsOf}`
  const [paging,setPaging] = useState({identity,history:[0]})
  const history = paging.identity===identity ? paging.history : [0]
  const cursor=history[history.length-1]
  const resource=useRemoteResource(async()=>{
    const page=await load(economicAsOf,knowledgeAsOf,cursor)
    if(!Array.isArray(page.items) || !('next_cursor' in page)) throw new Error('接口响应不完整，不能展示为正常数据。')
    return page
  },[economicAsOf,knowledgeAsOf,cursor])
  const current = resource.data && !['LOADING','REFRESHING','STALE','ERROR'].includes(resource.state)
  return <div className="page module-read-page"><header className="page-title split"><div><span className="eyebrow">正式服务 · 证据与时间边界保留</span><h1>{title}</h1><p>{description}</p></div><CutoffControls/></header><ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/>
    {declaration && <PlanningDeclaration kind={declaration} onCreated={resource.refresh}/>}
    {declaration==='member' && <FirstMemberDeclaration onCreated={resource.refresh}/>}
    {current && <><div className="module-read-list">{resource.data!.items.map(renderItem)}</div>{resource.data!.items.length===0 && <p className="empty-copy">当前时间与账户范围内没有可用记录；不生成示例数据。</p>}</>}
    <nav className="module-pagination" aria-label={`${title}分页`}><button disabled={history.length===1 || !current} onClick={()=>setPaging({identity,history:history.slice(0,-1)})}>上一页</button><span>第 {history.length} 页 · 每页最多 50 条</span><button disabled={!current || resource.data?.next_cursor==null || resource.data?.next_cursor===cursor} onClick={()=>{if(resource.data?.next_cursor!=null)setPaging({identity,history:[...history,resource.data.next_cursor]})}}>下一页</button></nav>
  </div>
}

export function GoalsPage() { return <ReadPage declaration="goal" title="目标规划" description="已声明目标与证据质量，不把目标金额当作现有资产；本页不修改账务事实。" load={modules.goals} renderItem={(item)=><article key={item.id}><h2>{item.title}</h2><StatusBadge value={item.evidence_quality}/><dl><div><dt>目标金额</dt><dd>{moduleMoney(item.target_amount,item.currency)}</dd></div><div><dt>目标日期</dt><dd>{item.target_date}</dd></div><div><dt>目标类型</dt><dd>{item.goal_type}</dd></div><div><dt>来源</dt><dd>{item.source_reference}</dd></div></dl></article>}/> }
export function BudgetsPage() { return <ReadPage declaration="budget" title="预算计划" description="预算是计划假设，不等于已经发生的收入和消费。" load={modules.budgets} renderItem={(item)=><article key={item.id}><h2>{item.category}</h2><StatusBadge value={item.evidence_quality}/><dl><div><dt>月度计划</dt><dd>{moduleMoney(item.monthly_amount,item.currency)}</dd></div><div><dt>计划方向</dt><dd>{item.flow_kind}</dd></div><div><dt>起止月份</dt><dd>{item.start_month} — {item.end_month}</dd></div><div><dt>来源</dt><dd>{item.source_reference}</dd></div></dl></article>}/> }
export function FamilyPage() { return <ReadPage declaration="member" title="家庭成员" description="仅显示服务已记录的成员和关系；不推断配偶、父母或账户所有权。" load={modules.members} renderItem={(item)=><article key={item.id}><h2>{item.display_name}</h2><StatusBadge value={item.evidence_quality}/><dl><div><dt>关系</dt><dd>{item.relation_type}</dd></div><div><dt>经济生效</dt><dd>{item.effective_at}</dd></div><div><dt>记录时间</dt><dd>{item.recorded_at}</dd></div><div><dt>来源</dt><dd>{item.source_reference}</dd></div></dl></article>}/> }
export function PositionsPage() { return <ReadPage title="投资持仓" description="逐项展示基金与投资持仓的市值、成本和损益。金额来自服务，不在前端合计、推测成本或重分类。" load={modules.positions} renderItem={(item)=><article key={item.position_id}><h2>{item.instrument_name}</h2><StatusBadge value={item.status}/><dl><div><dt>市值</dt><dd>{moduleMoney(item.market_value,item.currency)}</dd></div><div><dt>成本</dt><dd>{item.cost_basis===null?'UNKNOWN':moduleMoney(item.cost_basis,item.currency)}</dd></div><div><dt>已实现损益</dt><dd>{item.realized_pnl===null?'UNKNOWN':moduleMoney(item.realized_pnl,item.currency)}</dd></div><div><dt>未实现损益</dt><dd>{item.unrealized_pnl===null?'UNKNOWN':moduleMoney(item.unrealized_pnl,item.currency)}</dd></div><div><dt>截至</dt><dd>{item.as_of}</dd></div><div><dt>来源</dt><dd>{item.provenance.snapshot_source}</dd></div></dl></article>}/> }
export function RealAssetsPage() { return <ReadPage title="实物资产" description="房产、车辆与其他实物资产使用现有资产引擎证据，不虚构估值或负债关联。" load={modules.realAssets} renderItem={(item)=><article key={item.id}><h2><Link to={`/real-assets/${item.id}`}>{item.name}</Link></h2><StatusBadge value={item.data_quality}/><dl><div><dt>类型</dt><dd>{item.asset_type} · {item.asset_subtype}</dd></div><div><dt>市值</dt><dd>{moduleMoney(item.market_value,item.currency)}</dd></div><div><dt>购置成本</dt><dd>{item.purchase_cost===null?'UNKNOWN':moduleMoney(item.purchase_cost,item.currency)}</dd></div><div><dt>估值截至</dt><dd>{item.valuation_as_of ?? 'UNKNOWN'}</dd></div></dl></article>}/> }
export function RealAssetDetailPage() { const id=Number(useParams().assetId); return <ReadPage title="资产估值历史" description="保留每次估值的经济时间、记录时间及来源。" load={(e,k,c)=>Number.isSafeInteger(id)&&id>0?modules.valuations(id,e,k,c):Promise.reject(new Error('无效资产 ID'))} renderItem={(item)=><article key={item.id}><h2>{moduleMoney(item.market_value,item.currency)}</h2><StatusBadge value={item.valuation_status}/><dl><div><dt>估值日期</dt><dd>{item.valuation_as_of}</dd></div><div><dt>记录时间</dt><dd>{item.recorded_at}</dd></div><div><dt>证据</dt><dd>{item.evidence_status}</dd></div><div><dt>来源</dt><dd>{item.sources.join('、') || 'UNKNOWN'}</dd></div></dl></article>}/> }
export function PlanningPage() { return <div className="page"><header className="page-title"><h1>规划</h1><p>计划与财务事实分开：读取已确认的规划证据，不在浏览器推算目标完成率。</p></header><div className="editorial-links"><Link to="/planning/goals">目标规划</Link><Link to="/planning/budgets">预算计划</Link><Link to="/planning/cashflow">现金流计划</Link><Link to="/protection/insurance">保险与保障</Link></div></div> }
export function ReportsPage() {
  const {economicAsOf,knowledgeAsOf}=useCutoff();const resource=useRemoteResource(()=>modules.report(economicAsOf,knowledgeAsOf),[economicAsOf,knowledgeAsOf]);const report=resource.data
  return <div className="page module-read-page"><header className="page-title split"><div><h1>家庭财务报告</h1><p>财务真值与投资分析分别来自正式服务，缺失成本、估值与税务证据继续暴露。</p></div><CutoffControls/></header><ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/>{report && <><section className="plain-detail"><StatusBadge value={report.status ?? 'UNKNOWN'}/><dl><div><dt>净资产</dt><dd>{formatMoney(report.net_worth)}</dd></div><div><dt>质量</dt><dd>{report.quality ?? 'UNKNOWN'}</dd></div><div><dt>经济截至</dt><dd>{report.economic_as_of}</dd></div><div><dt>认知截至</dt><dd>{report.knowledge_as_of ?? '当前重述'}</dd></div><div><dt>TWR（原始比率）</dt><dd>{report.performance.twr ?? 'UNKNOWN'}</dd></div><div><dt>MWR（原始比率）</dt><dd>{report.performance.mwr ?? 'UNKNOWN'}</dd></div><div><dt>分析状态</dt><dd>{report.performance.status} · {report.performance.reason}</dd></div><div><dt>税务 / 基准证据</dt><dd>{report.tax_status} / {report.benchmark_status}</dd></div></dl>{report.contradictions.length>0 && <p role="alert">存在 {report.contradictions.length} 项对账矛盾，请进入待核对项目；本页不会自动平账。</p>}<Link className="text-link" to="/attention">查看待核对项目</Link></section><ReportExport economic={economicAsOf} knowledge={knowledgeAsOf}/></>}</div>
}
