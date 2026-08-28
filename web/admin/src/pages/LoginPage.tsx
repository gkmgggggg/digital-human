import { useState, type FormEvent } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Fingerprint, LockKeyhole, ShieldCheck } from 'lucide-react'
import { api, setCsrfToken, type AdminUser } from '@/api'
import { Button } from '@/components/ui'

export function LoginPage() {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const queryClient = useQueryClient()
  const login = useMutation({
    mutationFn: () => api<AdminUser>('/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) }),
    onSuccess: (user) => { setCsrfToken(user.csrfToken); queryClient.setQueryData(['auth'], user) },
  })
  const submit = (event: FormEvent) => { event.preventDefault(); login.mutate() }

  return (
    <main className="login-page">
      <section className="login-story">
        <div className="story-grid" aria-hidden />
        <div className="story-brand"><span><Fingerprint /></span> DH / CONTROL PLANE</div>
        <div className="story-copy">
          <p className="eyebrow">PRIVATE · REALTIME · INTERRUPTIBLE</p>
          <h1>让每一次声音、<br />形象与回答都<span>可控。</span></h1>
          <p>数字人系统的私有管理面。资源、会话、延迟与发布记录，只在你的基础设施中流转。</p>
        </div>
        <div className="signal-map" aria-label="信号链路示意">
          <span>ASR<i /></span><b>→</b><span>LLM<i /></span><b>→</b><span>TTS<i /></span><b>→</b><span>RENDER<i /></span>
        </div>
      </section>
      <section className="login-panel">
        <form onSubmit={submit}>
          <div className="login-icon"><LockKeyhole /></div>
          <p className="eyebrow">ADMINISTRATOR ACCESS</p>
          <h2>进入管理控制台</h2>
          <p className="login-note">使用部署环境中配置的管理员凭据登录。</p>
          <label>管理员账号<input autoComplete="username" autoFocus value={username} onChange={(e) => setUsername(e.target.value)} placeholder="admin" /></label>
          <label>密码<input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="输入安全密码" /></label>
          {login.isError ? <div className="login-error" role="alert">{login.error.message}</div> : null}
          <Button type="submit" disabled={login.isPending || !username || !password}>{login.isPending ? '正在验证…' : '安全登录'}<ArrowRight /></Button>
          <div className="security-note"><ShieldCheck /><span><b>HttpOnly 安全会话</b><small>写操作同时受 CSRF 校验与审计保护</small></span></div>
        </form>
      </section>
    </main>
  )
}
