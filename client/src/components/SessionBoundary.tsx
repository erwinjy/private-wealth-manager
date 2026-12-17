import { useEffect, useState, useSyncExternalStore } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { authState, enrollPassword, login, logout, passwordLogin, resumeSession, subscribeAuth } from '../api/auth'
import { parseAuthorizationFile } from '../api/authorizationFile'

export function SessionBoundary({ children }: { children: ReactNode }) {
  const state = useSyncExternalStore(subscribeAuth, authState, authState)
  const [device, setDevice] = useState('')
  const [credential, setCredential] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [mode, setMode] = useState<'password' | 'device' | 'enroll'>('password')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [repeatPassword, setRepeatPassword] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  useEffect(() => { if (state === 'unknown') void resumeSession() }, [state])
  async function submit(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError('')
    const submitted = credential, submittedPassword = password
    const matches = password === repeatPassword
    setCredential(''); setPassword(''); setRepeatPassword('')
    try {
      if (mode === 'password') await passwordLogin(username, submittedPassword)
      else if (mode === 'device') await login(device, submitted)
      else {
        if (!matches || !confirmed) throw new Error('请确认两次密码一致，并确认绑定原有账户。')
        await enrollPassword(username, submittedPassword, device, submitted)
      }
    }
    catch (caught) { setError(caught instanceof Error ? caught.message : '登录失败。') }
    finally { setBusy(false) }
  }
  if (state === 'required') return <main className="auth-page"><section className="auth-panel" aria-labelledby="auth-title">
    <span className="eyebrow">Personal Wealth OS · 安全访问</span><h1 id="auth-title">登录家庭财富</h1>
    <p>{mode === 'password' ? '网页版和电脑客户端共用同一用户名和密码。' : mode === 'enroll' ? '用现有授权证明身份，为原账户设置密码；不会新建财务账户或移动数据。' : '高级恢复入口：使用此实例签发的设备授权，不是 NAS、SSH 或 Windows 密码。'}</p>
    <div className="auth-mode" aria-label="登录方式">
      <button type="button" disabled={busy} aria-pressed={mode === 'password'} onClick={() => { setMode('password'); setError(''); setCredential(''); setPassword('') }}>用户名登录</button>
      <button type="button" disabled={busy} aria-pressed={mode === 'enroll'} onClick={() => { setMode('enroll'); setError(''); setPassword('') }}>首次设置密码</button>
      <button type="button" disabled={busy} aria-pressed={mode === 'device'} onClick={() => { setMode('device'); setError(''); setPassword('') }}>使用设备授权</button>
    </div>
    {mode !== 'password' && <><label className="authorization-file">选择本地授权文件<input type="file" accept=".json,application/json" disabled={busy} onChange={async event => {
      const file = event.target.files?.[0]; event.target.value = ''; setError(''); setCredential(''); setDevice('')
      if (!file) return
      if (file.size > 8192) { setError('授权文件超过安全大小限制。'); return }
      setBusy(true)
      try { const parsed = parseAuthorizationFile(await file.text()); setDevice(parsed.device); setCredential(parsed.credential) }
      catch (caught) { setError(caught instanceof Error ? caught.message : '无法读取授权文件。') }
      finally { setBusy(false) }
    }}/></label><p className="auth-note">文件仅在本机读取，选择后不会自动登录；点击确认按钮才发送认证请求。不保存文件副本。</p></>}
    <form onSubmit={submit}>
      {mode !== 'device' && <><label htmlFor="login-username">用户名</label><input id="login-username" autoComplete="username" placeholder="例如 Erwin" required minLength={3} maxLength={64} value={username} onChange={e => setUsername(e.target.value)} disabled={busy}/>
      <label htmlFor="login-password">密码</label><input id="login-password" type="password" autoComplete={mode === 'enroll' ? 'new-password' : 'current-password'} required minLength={15} maxLength={128} value={password} onChange={e => setPassword(e.target.value)} disabled={busy}/></>}
      {mode === 'enroll' && <><label htmlFor="password-repeat">再次输入密码</label><input id="password-repeat" type="password" autoComplete="new-password" required minLength={15} maxLength={128} value={repeatPassword} onChange={e => setRepeatPassword(e.target.value)} disabled={busy}/>
      <p className="auth-note">使用至少 15 个字符的独立密码或密码短语，不要复用 NAS/SSH 密码。</p></>}
      {mode !== 'password' && <><label htmlFor="device-id">设备 ID</label><input id="device-id" autoComplete="off" required minLength={8} maxLength={128} value={device} onChange={e => setDevice(e.target.value)} disabled={busy}/>
      <label htmlFor="device-credential">授权凭据</label><input id="device-credential" type="password" autoComplete="off" required minLength={32} maxLength={256} value={credential} onChange={e => setCredential(e.target.value)} disabled={busy}/></>}
      {mode === 'enroll' && <label className="auth-confirm"><input type="checkbox" required checked={confirmed} onChange={e => setConfirmed(e.target.checked)} disabled={busy}/>我确认将用户名和密码绑定到现有授权所属账户。</label>}
      {error && <p className="auth-error" role="alert">{error}</p>}<button type="submit" disabled={busy}>{busy ? '正在验证…' : mode === 'enroll' ? '确认设置并登录' : '安全登录'}</button>
    </form><p className="auth-note">密码及会话令牌不写入应用的本地持久存储。刷新会恢复仍有效的会话；会话过期后需重新登录。</p>
  </section></main>
  return <><div>{children}</div>{state === 'authenticated' && <div className="session-control"><button disabled={busy} onClick={async () => {
    setBusy(true); setError(''); try { await logout() } catch { setError('退出未获服务端确认，请重试。') } finally { setBusy(false) }
  }}>退出登录</button>{error && <span role="alert">{error}</span>}</div>}</>
}
