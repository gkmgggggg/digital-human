import { useState } from 'react'
import { NavLink, Outlet, useNavigate } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AudioLines, BookOpenText, Bot, Boxes, ChevronLeft, ChevronRight, CircleGauge, FlaskConical, LogOut, Menu, MessageSquareText, Settings2, UsersRound, X } from 'lucide-react'
import { api } from '@/api'

const nav = [
  { to: '/', label: '运行总览', note: 'Overview', icon: CircleGauge },
  { to: '/avatars', label: '数字人形象', note: 'Avatars', icon: Bot },
  { to: '/voices', label: '声音与音色', note: 'Voices', icon: AudioLines },
  { to: '/knowledge', label: '知识库', note: 'Knowledge', icon: BookOpenText },
  { to: '/personas', label: '人设与话术', note: 'Personas', icon: MessageSquareText },
  { to: '/sessions', label: '会话记录', note: 'Sessions', icon: UsersRound },
  { to: '/debug', label: '服务自测', note: 'Self-Test', icon: FlaskConical },
  { to: '/system', label: '系统与审计', note: 'System', icon: Settings2 },
]

export function Layout({ username }: { username: string }) {
  const [collapsed, setCollapsed] = useState(false)
  const [mobileOpen, setMobileOpen] = useState(false)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const logout = useMutation({ mutationFn: () => api('/auth/logout', { method: 'POST' }), onSuccess: () => { queryClient.clear(); navigate('/login') } })

  return (
    <div className={`app-shell ${collapsed ? 'sidebar-collapsed' : ''}`}>
      <button className="mobile-menu" onClick={() => setMobileOpen(true)} aria-label="打开导航"><Menu /></button>
      {mobileOpen ? <button className="nav-backdrop" onClick={() => setMobileOpen(false)} aria-label="关闭导航" /> : null}
      <aside className={`sidebar ${mobileOpen ? 'mobile-open' : ''}`}>
        <div className="brand-lockup">
          <div className="brand-symbol"><Boxes /></div>
          <div className="brand-copy"><strong>DH Console</strong><span>PRIVATE CONTROL PLANE</span></div>
          <button className="mobile-close" onClick={() => setMobileOpen(false)} aria-label="关闭导航"><X /></button>
        </div>
        <nav aria-label="主导航">
          {nav.map(({ to, label, note, icon: Icon }) => (
            <NavLink key={to} to={to} end={to === '/'} onClick={() => setMobileOpen(false)} title={collapsed ? label : undefined}>
              <Icon aria-hidden />
              <span><b>{label}</b><small>{note}</small></span>
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-foot">
          <div className="environment"><i /><span><b>PRIVATE NODE</b><small>本地私有化部署</small></span></div>
          <button className="collapse-button" onClick={() => setCollapsed((value) => !value)} aria-label={collapsed ? '展开导航' : '收起导航'}>{collapsed ? <ChevronRight /> : <ChevronLeft />}</button>
        </div>
      </aside>
      <div className="main-column">
        <header className="topbar">
          <div><span className="pulse-dot" />控制面在线 <em>数据不出网</em></div>
          <div className="account"><span className="avatar-initial">{username.slice(0, 1).toUpperCase()}</span><span>{username}</span><button onClick={() => logout.mutate()} aria-label="退出登录" title="退出登录"><LogOut /></button></div>
        </header>
        <main className="content"><Outlet /></main>
      </div>
    </div>
  )
}
