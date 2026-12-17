import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowRight, FileUp, Smartphone } from 'lucide-react'
import { s04 } from '../api/client'
import { automaticImports, importStateLabel, isImportActive } from '../api/automaticImports'
import { ResourceState, StatusBadge } from '../components/Status'
import { AutomaticImportDetail, PlatformConfirmation } from '../components/AutomaticImport'
import { PortfolioSourceReview } from '../components/PortfolioSourceReview'
import { RDTransferReview } from '../components/RDTransferReview'
import { useRemoteResource } from '../hooks/useRemoteResource'
import { ReceivePanel } from './ShellPages'

export function InboxPage(){
  const [cursor,setCursor]=useState(0),[selected,setSelected]=useState<number[]>([])
  const resource=useRemoteResource(()=>automaticImports.page(cursor),[cursor])
  const active=resource.data?.items.some(i=>isImportActive(i.state))
  useEffect(()=>{const refresh=()=>void resource.refresh();window.addEventListener('pwos-inbox-changed',refresh);return()=>window.removeEventListener('pwos-inbox-changed',refresh)},[resource.refresh])
  useEffect(()=>{if(!active)return;const timer=window.setInterval(()=>void resource.refresh(),2000);return()=>window.clearInterval(timer)},[active,resource.refresh])
  const choices=resource.data?.items.filter(i=>selected.includes(i.item_id)&&i.mime_type!=='application/json'&&(i.state==='WAITING_PLATFORM'||i.can_retry))??[]
  const suggestions=new Set(choices.map(i=>i.platform??i.suggested_platform))
  const needsRetry=choices.some(i=>i.can_retry)
  const dateRequired=choices.some(i=>i.issues.some(issue=>['SNAPSHOT_DATE_REQUIRED','SNAPSHOT_DATE_CONFLICT'].includes(issue.code)))
  return <div className="page"><header className="page-title split"><div><span className="eyebrow">上传 · 确认平台 · 自动同步</span><h1>财务收件箱</h1><p>PDF、照片和 Excel 在 NAS 本地识别。确认来源平台后，系统自动匹配账户、检查重复并同步，只有不清楚的内容需要补充。</p></div><Link className="primary-action" to="/inbox/phone"><Smartphone/>手机上传</Link></header>
    <ReceivePanel/><RDTransferReview/><ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/>
    <section className="inbox-list"><div className="section-heading"><h2>收到的文件</h2><button onClick={resource.refresh}>刷新收件箱</button></div>
      <p>以前上传或需要补充的文件也可以选择，同个平台的一批文件只需确认一次。同一天的资产资料可统一补日期。每批最多 20 个。</p>
      {resource.data?.items.map(item=><div key={item.item_id} className="import-list-row">
        {item.mime_type!=='application/json'&&(item.state==='WAITING_PLATFORM'||item.can_retry)&&<input aria-label={`选择 ${item.filename_safe}`} type="checkbox" checked={selected.includes(item.item_id)} disabled={!selected.includes(item.item_id)&&selected.length>=20} onChange={e=>setSelected(old=>e.target.checked?[...old,item.item_id]:old.filter(id=>id!==item.item_id))}/>}
        <Link to={`/inbox/items/${item.item_id}`} className="inbox-row"><FileUp/><div><b>{item.filename_safe}</b><small>{item.platform_label} · {new Date(item.received_at).toLocaleString()}{item.result?` · 新增 ${item.result.synced_count}，重复 ${item.result.duplicate_count}，需补充 ${item.result.review_count}`:''}</small></div><StatusBadge value={item.state} label={item.mime_type==='application/json'?'资产资料':importStateLabel[item.state]}/><ArrowRight/></Link>
      </div>)}{resource.data?.items.length===0&&<p className="empty-copy">尚未收到文件。</p>}
      {choices.length>0&&<PlatformConfirmation key={`${choices.map(i=>i.item_id).join(',')}-${[...suggestions].join(',')}-${needsRetry}-${dateRequired}`} itemIds={choices.map(i=>i.item_id)} suggestedPlatform={suggestions.size===1?[...suggestions][0]:''} retry={needsRetry} batchDate={needsRetry} dateRequired={dateRequired} onDone={()=>{setSelected([]);void resource.refresh()}}/>}
    </section>
    <nav aria-label="收件箱分页"><button disabled={cursor===0} onClick={()=>{setCursor(0);setSelected([])}}>首批文件</button><button disabled={resource.state!=='READY'||resource.data?.next_cursor==null} onClick={()=>{setCursor(resource.data?.next_cursor??0);setSelected([])}}>更多文件</button></nav>
  </div>
}

export function InboxItemPage(){
  const id=Number(useParams().itemId)
  const resource=useRemoteResource(()=>Number.isSafeInteger(id)&&id>0?s04.inboxItem(id):Promise.reject(Error('找不到该收件项')),[id])
  const item=resource.data?.item
  return <div className="page"><div className="detail-breadcrumb"><Link to="/inbox">财务收件箱</Link><span>/</span><span>文件处理结果</span></div><ResourceState state={resource.state} error={resource.error} onRetry={resource.refresh}/>{item&&<><section className="plain-detail"><h1>{item.filename_safe}</h1><p>原文件保存在 NAS，可随时查看。处理结果和需要补充的信息显示在下方。</p></section>{item.mime_type==='application/json'?<PortfolioSourceReview key={id} itemId={id}/>:<AutomaticImportDetail key={id} itemId={id}/>}</>}</div>
}
