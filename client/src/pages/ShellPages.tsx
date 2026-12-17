import { ReceivePanel } from '../components/ReceivePanel'
import { useEffect, useState } from 'react'
import { ArrowRight, FileUp, KeyRound, ShieldAlert, Smartphone } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'
import { s04 } from '../api/client'
import { ResourceState, StatusBadge, SuccessNote, ContractGap } from '../components/Status'
import { useCutoff } from '../context/CutoffContext'
import { useRemoteResource } from '../hooks/useRemoteResource'
import type { InboxItem, ReceiveSessionData, LiabilityItem } from '../api/types'
import { formatMoney } from '../utils/money'
import { displayLiabilityFact } from '../utils/liability'

export function AssetsPage() {
  return <div className="page"><header className="page-title"><span className="eyebrow">资产视角</span><h1>资产分类</h1><p>从财富全景进入各资产区域，所有数字仍来自服务器读模型。</p></header><div className="editorial-links"><Link to="/?node=cash">现金与活钱</Link><Link to="/?node=equities">权益投资</Link><Link to="/?node=bonds">稳健资产</Link><Link to="/?node=gold">黄金</Link><Link to="/accounts">账户明细 <ArrowRight/></Link><Link to="/liabilities">负债明细 <ArrowRight/></Link><Link to="/real-assets">实物资产</Link></div></div>
}

function LiabilityRow({ item }: { item: LiabilityItem }) {
  return <Link to={`/liabilities/${item.liability_id}`} className="liability-row"><div><b>{item.display_name}</b><small>{item.institution ?? 'UNKNOWN'} · {item.liability_type}</small></div><strong>{item.balance === null ? 'UNKNOWN' : formatMoney(item.balance)}</strong><StatusBadge value={item.quality}/><span className="liability-meta">{item.currency} · 截至 {item.as_of}</span><ArrowRight/></Link>
}

export function LiabilitiesPage() {
  const { economicAsOf } = useCutoff(); const resource = useRemoteResource(() => s04.liabilities(economicAsOf), [economicAsOf])
  return <div className="page"><header className="page-title"><span className="eyebrow">负债 · 只读读模型</span><h1>负债</h1><p>余额、质量与证据来自确定性负债服务；未知字段保持 UNKNOWN，不推测利率或还款计划。</p></header><ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/>{resource.data && <><div className="liability-summary"><span>合计负债</span><strong>{resource.data.total === null ? 'UNKNOWN' : formatMoney(resource.data.total)}</strong><StatusBadge value={resource.data.quality}/><small>截至 {resource.data.as_of}</small></div><div className="liability-list">{resource.data.items.map((item) => <LiabilityRow key={item.liability_id} item={item}/>)}</div>{resource.data.count === 0 && <p className="empty-copy">当前范围没有负债证据。</p>}</>}</div>
}

export function LiabilityDetailPage() {
  const { liabilityId } = useParams(); const { economicAsOf } = useCutoff(); const id = Number(liabilityId)
  const resource = useRemoteResource(() => Number.isInteger(id) ? s04.liability(id, economicAsOf) : Promise.reject(new Error('找不到该负债')), [id, economicAsOf])
  const item = resource.data
  return <div className="page"><div className="detail-breadcrumb"><Link to="/liabilities">负债</Link><span>/</span><span>详情</span></div><ResourceState state={resource.state} error={resource.error}/>{item && <><header className="page-title"><span className="eyebrow">负债 #{item.liability_id}</span><h1>{item.display_name}</h1><p>{item.institution ?? 'UNKNOWN'} · {item.liability_type}</p></header><section className="plain-detail liability-detail"><div className="detail-hero"><span className="eyebrow">当前余额</span><strong>{item.balance === null ? 'UNKNOWN' : formatMoney(item.balance)}</strong><StatusBadge value={item.balance_status}/></div><dl><div><dt>年利率</dt><dd>{displayLiabilityFact(item.apr, (value) => `${value}%`)} <StatusBadge value={item.apr_status}/></dd></div><div><dt>还款日</dt><dd>{displayLiabilityFact(item.due_date, (value) => value)} <StatusBadge value={item.due_date_status}/></dd></div><div><dt>最低还款</dt><dd>{displayLiabilityFact(item.minimum_payment, formatMoney)} <StatusBadge value={item.minimum_payment_status}/></dd></div><div><dt>归属 / 范围</dt><dd>{item.owner} / {item.scope}</dd></div><div><dt>截至</dt><dd>{item.as_of}</dd></div><div><dt>证据来源</dt><dd>{item.source_summary}</dd></div></dl><section className="subsection"><h2>还款历史</h2>{item.repayment_history.length ? item.repayment_history.map((row) => <div className="history-row" key={String(row.id)}><span>{String(row.as_of ?? '')}</span><b>{row.amount ? formatMoney(String(row.amount)) : 'UNKNOWN'}</b><StatusBadge value={String(row.status ?? 'RECORDED')}/></div>) : <p className="empty-copy">暂无正式还款记录。</p>}</section><Link className="text-link" to="/liabilities">← 返回负债列表</Link></section></>}</div>
}

export { ReceivePanel } from '../components/ReceivePanel'

export function InboxPage() {
  const resource = useRemoteResource(() => s04.inboxItems(), [])
  return <div className="page"><header className="page-title split"><div><span className="eyebrow">Financial Inbox · S05 intake</span><h1>财务收件箱</h1><p>收到的原始文件先保留在收件箱，等待后续阶段解析；不会在此处自动入账。</p><div className="gap-line">S07_PARSER_DISABLED · 解析、分类与自动入账仍按阶段关闭</div></div><Link className="primary-action" to="/inbox/phone"><Smartphone/>手机传图</Link></header><ReceivePanel/><ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/><section className="inbox-list"><div className="section-heading"><h2>最近收到</h2><StatusBadge value={resource.data ? `${resource.data.count} ITEMS` : 'LOADING'}/></div>{resource.data?.items?.map((item) => <Link key={item.item_id} to={`/inbox/items/${item.item_id}`} className="inbox-row"><FileUp/><div><b>{item.filename_safe}</b><small>{item.mime_type} · {item.size} bytes · {item.content_hash.slice(0, 12)}…</small></div><StatusBadge value={item.status}/><ArrowRight/></Link>)}{resource.data?.count === 0 && <p className="empty-copy">尚未收到文件。</p>}</section></div>
}

export function InboxItemPage() {
  const { itemId } = useParams(); const id = Number(itemId)
  const resource = useRemoteResource(() => Number.isInteger(id) ? s04.inboxItem(id) : Promise.reject(new Error('找不到该收件项')), [id])
  const item = resource.data?.item
  return <div className="page"><div className="detail-breadcrumb"><Link to="/inbox">财务收件箱</Link><span>/</span><span>收件项</span></div><ResourceState state={resource.state} error={resource.error}/>{item && <section className="plain-detail"><span className="eyebrow">Inbox item #{item.item_id}</span><h1>{item.filename_safe}</h1><p className="muted-copy">原始文件已安全保留，等待 S07 解析；不会在查看时创建交易。</p><dl><div><dt>状态</dt><dd><StatusBadge value={item.status}/></dd></div><div><dt>来源</dt><dd>{item.source_kind}</dd></div><div><dt>类型 / 大小</dt><dd>{item.mime_type} · {item.size} bytes</dd></div><div><dt>内容哈希</dt><dd className="mono">{item.content_hash}</dd></div><div><dt>收到时间</dt><dd>{item.received_at}</dd></div><div><dt>复核状态</dt><dd><StatusBadge value={item.review_state}/></dd></div></dl><Link className="text-link" to="/inbox">← 返回财务收件箱</Link></section>}</div>
}

export function PhoneReceivePage() { return <div className="page"><div className="detail-breadcrumb"><Link to="/inbox">财务收件箱</Link><span>/</span><span>手机传图</span></div><header className="page-title"><span className="eyebrow">扫码上传图片</span><h1>手机传图</h1><p>确认来源平台后，用手机扫描二维码上传 PDF、照片或 Excel。文件会在 NAS 本地识别并同步，结果在财务收件箱查看。</p></header><ReceivePanel heading="手机传图 / 扫码接收"/></div> }

export function FuturePage({ title, stage, detail }: { title: string; stage: string; detail: string }) { return <div className="page"><ContractGap title={title} detail={detail} stage={stage}/></div> }
