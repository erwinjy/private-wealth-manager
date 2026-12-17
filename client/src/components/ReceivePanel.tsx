import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { FileUp, KeyRound, ShieldAlert, Smartphone } from 'lucide-react'
import { ApiContractError, s04 } from '../api/client'
import { automaticImports } from '../api/automaticImports'
import type { InboxItem, ReceiveSessionData } from '../api/types'
import { useRemoteResource } from '../hooks/useRemoteResource'
import { SuccessNote, StatusBadge } from './Status'

export function ReceivePanel({heading='上传文件 / 手机扫码'}:{heading?:string}) {
  const [platform,setPlatform]=useState(''),[accountId,setAccountId]=useState('')
  const [connection,setConnection]=useState<'home_wifi'|'tailscale'>('home_wifi')
  const accounts=useRemoteResource(automaticImports.platforms,[])
  const [session,setSession]=useState<ReceiveSessionData|null>(null),[items,setItems]=useState<InboxItem[]>([])
  const [busy,setBusy]=useState(false),[error,setError]=useState<string|null>(null)
  const lock=useRef(false),lastReceived=useRef(0)
  const selectedPlatform=accounts.data?.platforms.find(p=>p.code===platform)
  const selected=selectedPlatform?.accounts.length===1?selectedPlatform.accounts[0]:selectedPlatform?.accounts.find(a=>String(a.id)===accountId)
  async function start(){
    if(lock.current||!selected)return
    lock.current=true;setBusy(true);setError(null)
    try {setSession(await automaticImports.receive(platform,connection,selectedPlatform?.accounts.length===1?undefined:selected.id));lastReceived.current=0}
    catch(e){setError((e as Error).message)}finally{setBusy(false);lock.current=false}
  }
  async function upload(file:File){
    if(!session?.token||session.status!=='ACTIVE')return
    if(file.size===0||file.size>30*1024*1024){setError('请选择非空文件，大小最多 30 MB。');return}
    try {
      const content=await new Promise<string>((resolve,reject)=>{const reader=new FileReader();reader.onerror=()=>reject(Error('文件读取失败'));reader.onload=()=>resolve(String(reader.result).split(',')[1]??'');reader.readAsDataURL(file)})
      const result=await s04.uploadInboxFile(session.session_id,session.token,{filename:file.name,mime_type:file.type||'application/octet-stream',content_base64:content})
      setItems(current=>[result.item,...current.filter(i=>i.item_id!==result.item.item_id)])
      setSession(current=>current?{...current,received_count:current.received_count+1}:current)
      window.dispatchEvent(new Event('pwos-inbox-changed'))
    }catch(e){setError((e as Error).message)}
  }
  async function uploadFiles(files:File[]){
    if(lock.current)return
    lock.current=true;setBusy(true);setError(null)
    try{for(const file of files)await upload(file)}
    finally{setBusy(false);lock.current=false}
  }
  async function revoke(){
    if(lock.current||!session?.token)return
    lock.current=true;setBusy(true);setError(null)
    try{const state=await s04.revokeReceiveSession(session.session_id,session.token);setSession(current=>current?{...current,...state,token:current.token}:current)}
    catch(e){setError((e as Error).message)}finally{setBusy(false);lock.current=false}
  }
  useEffect(()=>{
    if(!session?.token||session.status!=='ACTIVE')return
    let mounted=true
    async function refresh(){
      try{const state=await s04.receiveSession(session!.session_id,session!.token??undefined);if(mounted){
        if(state.received_count>lastReceived.current){lastReceived.current=state.received_count;window.dispatchEvent(new Event('pwos-inbox-changed'))}
        setSession(current=>current&&current.session_id===session!.session_id&&current.status==='ACTIVE'?{...current,...state,token:current.token,qr_image_data_url:current.qr_image_data_url,receive_url:current.receive_url}:current)
      }}
      catch(e){if(mounted){
        const terminal=e instanceof ApiContractError&&e.code==='CONFLICT'&&e.status===409&&['EXPIRED','REVOKED','COMPLETED'].includes(String(e.details.status))
        if(terminal){setSession(current=>current&&current.session_id===session!.session_id&&current.status==='ACTIVE'?{...current,status:e.details.status as ReceiveSessionData['status'],qr_image_data_url:null,receive_url:null}:current);setError(null)}
        else setError((e as Error).message)
      }}
    }
    const timer=window.setInterval(()=>void refresh(),2000)
    return ()=>{mounted=false;window.clearInterval(timer)}
  },[session?.session_id,session?.status,session?.token])
  const canSelect=!session||session.status!=='ACTIVE'
  return <section className="receive-panel" aria-labelledby="receive-panel-title">
    <div className="section-heading"><h2 id="receive-panel-title">{heading}</h2><Smartphone/></div>
    <p>选择文件来自哪个平台，再从电脑上传或用手机扫码。确认平台后，新上传的 PDF、照片和 Excel 会自动识别并同步。</p>
    {canSelect&&<><label>手机连接方式<select value={connection} disabled={busy} onChange={e=>setConnection(e.target.value as 'home_wifi'|'tailscale')}><option value="home_wifi">家里 Wi-Fi（无需 Tailscale）</option><option value="tailscale">手机流量 / 外出（需要 Tailscale）</option></select></label><label>文件来自哪个平台<select value={platform} disabled={busy||accounts.state!=='READY'} onChange={e=>{setPlatform(e.target.value);setAccountId('')}}><option value="">请选择平台</option>{accounts.data?.platforms.filter(p=>p.accounts.length>0).map(p=><option key={p.code} value={p.code}>{p.label}</option>)}</select></label>
      {selectedPlatform&&selectedPlatform.accounts.length>1&&<label>文件所属账户<select value={accountId} disabled={busy} onChange={e=>setAccountId(e.target.value)}><option value="">这个平台有多个账户，请选择</option>{selectedPlatform.accounts.map(a=><option key={a.id} value={a.id}>{a.name} · {a.currency}</option>)}</select></label>}
      {accounts.error&&<p role="alert">无法读取平台，请稍后重试。<button onClick={accounts.refresh}>重试平台列表</button></p>}
      {accounts.state==='READY'&&!accounts.data?.platforms.some(p=>p.accounts.length)&&<p>还没有账户。请先<Link to="/family">添加家庭成员</Link>，再到<Link to="/accounts">账户页面添加平台账户</Link>。</p>}
      </>}
    {!session?<button className="primary-action" onClick={()=>void start()} disabled={busy||!selected}><KeyRound/>确认平台并开始上传</button>:<div className="session-card">
      {session.status!=='ACTIVE'?<div className="receive-config" role="status"><ShieldAlert/><b>{session.status==='REVOKED'?'会话已撤销':session.status==='EXPIRED'?'二维码已过期':'会话不可用'}</b><span>请点击“刷新二维码”，然后用手机重新扫码。</span><code>{session.status}</code></div>:session.phone_reachable&&session.qr_image_data_url?<figure className="session-qr"><img src={session.qr_image_data_url} alt="手机接收会话二维码"/><figcaption>接收地址：<span className="receive-host">{session.host_summary}</span></figcaption><p>手机须能连接此地址，并信任 NAS 的安全证书。扫码后选择文件；收到数量会自动更新。</p></figure>:<div className="receive-config" role="status"><ShieldAlert/><b>尚未生成二维码</b><span>接收地址尚未就绪，请在“运维与更新”检查 NAS 服务。</span><code>{session.configuration_status}</code></div>}
      <dl><div><dt>来源平台</dt><dd>{selectedPlatform?.label||'已确认平台'} · {selected?.name||'已匹配账户'}</dd></div><div><dt>到期</dt><dd>{new Date(session.expires_at).toLocaleString()}</dd></div><div><dt>状态</dt><dd><StatusBadge value={session.status} label={session.status==='ACTIVE'?'接收中':session.status==='EXPIRED'?'已过期':session.status==='REVOKED'?'已撤销':undefined}/></dd></div><div><dt>收到</dt><dd>{session.received_count} 个文件</dd></div></dl>
      <div className="receive-actions"><button onClick={()=>void revoke()} disabled={busy||session.status!=='ACTIVE'}>停止接收</button>{session.status!=='ACTIVE'&&<button onClick={()=>void start()} disabled={busy||!selected}>刷新二维码</button>}</div>
      <label className="file-drop"><FileUp/><span>从这台电脑选择文件上传（可多选）</span><input type="file" multiple accept="image/png,image/jpeg,image/webp,application/pdf,application/json,text/csv,.xlsx,.xls" onChange={e=>{const files=Array.from(e.target.files??[]);e.currentTarget.value='';void uploadFiles(files)}} disabled={busy||session.status!=='ACTIVE'}/></label>
      <small className="muted-copy">单个文件最大 30 MB。二维码有时限，请在到期前上传；离开此页面后可重新生成。</small><Link to="/inbox">查看收到的文件</Link>
    </div>}
    {error&&<div className="state-panel error" role="alert"><ShieldAlert/>{error}</div>}
    {items.map(item=><SuccessNote key={item.item_id}>已接收 {item.filename_safe}，请在下方查看识别与同步结果。</SuccessNote>)}
  </section>
}
