import { useEffect, useRef, useState } from 'react'
import { ChevronRight, Menu, MessageCircle, Plus, Search, Upload, X } from 'lucide-react'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { routes } from '../registry/routes'
import { ai as aiApi } from '../api/ai'
import { request } from '../api/client'

function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const navigate = useNavigate(); const input = useRef<HTMLInputElement>(null); const [q, setQ] = useState('')
  useEffect(() => { if (open) input.current?.focus() }, [open])
  if (!open) return null
  const shown = routes.filter((r) => r.path !== '/ai' && r.label.includes(q))
  return <div className="dialog-backdrop" onMouseDown={onClose}><section className="command-dialog" role="dialog" aria-modal="true" aria-label="快速导航" onMouseDown={(e) => e.stopPropagation()}><label><Search />快速前往<input ref={input} value={q} onChange={(e) => setQ(e.target.value)} placeholder="输入页面名称" /></label><div>{shown.map((route) => <button key={route.path} onClick={() => { navigate(route.path); onClose() }}><route.icon />{route.label}<ChevronRight /></button>)}</div><small>Esc 关闭 · Ctrl/⌘ K 打开</small></section></div>
}

function AiDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const close = useRef<HTMLButtonElement>(null)
  const [enabled, setEnabled] = useState(false)
  useEffect(() => { if (open) close.current?.focus() }, [open])
  useEffect(() => { let cancelled=false; if(open) aiApi.models().then(c=>{if(!cancelled)setEnabled(c.configured_models?.some(m=>m.enabled) ?? false)}).catch(()=>{if(!cancelled)setEnabled(false)});return ()=>{cancelled=true} },[open])
  if (!open) return null
  return <div className="drawer-backdrop" onMouseDown={onClose}><aside className="ai-drawer" role="dialog" aria-modal="true" aria-label="财富助手" onMouseDown={(e) => e.stopPropagation()}><button ref={close} className="icon-button drawer-close" onClick={onClose} aria-label="关闭财富助手"><X /></button><span className="eyebrow">受控能力 · S12 / S13</span><MessageCircle className="drawer-mark"/><h2>{enabled?'财富助手 · 已配置模型':'财富助手尚未启用'}</h2><p>模型配置不等于在线。调用前检查可达状态；所有输出只作分析，不会修改财务事实。</p><NavLink to="/settings/ai-models" onClick={onClose}>AI Models · 管理模型</NavLink><p><NavLink to="/ai/chat" onClick={onClose}>打开受控对话</NavLink></p><div className="gap-line">{enabled?'CONFIGURED_UNVERIFIED':'UNSUPPORTED_CAPABILITY'}</div></aside></div>
}

export function AppShell() {
  const location = useLocation(); const navigate = useNavigate(); const [mobileNav, setMobileNav] = useState(false); const [palette, setPalette] = useState(false); const [ai, setAi] = useState(false); const [add, setAdd] = useState(false)
  const [serviceVersion, setServiceVersion] = useState('版本读取中')
  useEffect(() => {
    let cancelled = false
    request<unknown>('/version').then((value) => {
      if (cancelled) return
      const version = value !== null && typeof value === 'object' && 'application_version' in value ? value.application_version : null
      setServiceVersion(typeof version === 'string' && /^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$/.test(version) ? version : '版本不可用')
    }).catch(() => { if (!cancelled) setServiceVersion('版本不可用') })
    return () => { cancelled = true }
  }, [])
  useEffect(() => { const handler = (event: KeyboardEvent) => { if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); setPalette(true) } if (event.key === 'Escape') { setPalette(false); setAi(false); setAdd(false) } }; window.addEventListener('keydown', handler); return () => window.removeEventListener('keydown', handler) }, [])
  useEffect(() => { setMobileNav(false) }, [location.pathname])
  return <div className="app-shell">
    <a className="skip-link" href="#main-content">跳到主要内容</a>
    <aside className={`sidebar ${mobileNav ? 'open' : ''}`} aria-label="主导航"><div className="brand"><span>PW</span><div><b>家庭财富</b><small>Personal Wealth OS</small></div></div><nav aria-label="七项主导航">{routes.filter((route) => route.nav).map((route) => <NavLink key={route.path} to={route.path} end={route.path === '/'}><route.icon /><span>{route.label}</span>{route.status === 'SHELL' && <i>待接入</i>}</NavLink>)}</nav><div className="secondary-nav" aria-label="快捷查看"><small>快捷查看</small><NavLink to="/accounts">账户</NavLink><NavLink to="/liabilities">负债</NavLink><NavLink to="/attention">待处理</NavLink><NavLink to="/inbox">财务收件箱</NavLink></div><button className="ai-entry" onClick={() => setAi(true)}><MessageCircle/><span>财富助手</span><small>模型与状态</small></button><footer aria-label="当前服务版本">服务 {serviceVersion}<br/><span>财务数据由服务提供</span></footer></aside>
    {mobileNav && <button className="nav-scrim" aria-label="关闭导航" onClick={() => setMobileNav(false)} />}
    <div className="main-frame"><header className="topbar"><button className="icon-button menu-button" onClick={() => setMobileNav(true)} aria-label="打开导航"><Menu /></button><div className="breadcrumbs"><NavLink to="/">家庭财富</NavLink><ChevronRight/><span>{routes.find((r) => location.pathname === r.path)?.label ?? '详情'}</span></div><div className="top-actions"><div className="add-wrap"><button className="primary-action" onClick={() => setAdd(!add)} aria-expanded={add}><Plus/>添加</button>{add && <div className="add-menu"><button onClick={() => { navigate('/ledger'); setAdd(false) }}>查看交易账本</button><button onClick={() => { navigate('/inbox'); setAdd(false) }}>导入文件</button><small>当前不在浏览器中创建财务事实</small></div>}</div><button className="reference-action" onClick={() => navigate('/inbox')}>导入资产 JSON</button><button className="reference-action" onClick={() => navigate('/inbox')}><Upload/>上传</button><button className="reference-action" onClick={() => navigate('/inbox/phone')}>手机传图 / 扫码</button><button className="reference-action" aria-label="搜索与快速导航" onClick={() => setPalette(true)}><Search/><span>搜索</span><kbd>⌘K</kbd></button><button className="reference-action" aria-label="打开 AI 管家" onClick={() => setAi(true)}><MessageCircle/>AI 管家</button></div></header><main id="main-content"><Outlet /></main></div>
    <CommandPalette open={palette} onClose={() => setPalette(false)} /><AiDrawer open={ai} onClose={() => setAi(false)} />
  </div>
}
