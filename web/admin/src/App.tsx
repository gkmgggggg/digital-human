import { lazy, Suspense } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, setCsrfToken, type AdminUser } from '@/api'
import { Layout } from '@/components/Layout'
import { Loading } from '@/components/ui'
import { LoginPage } from '@/pages/LoginPage'

const DashboardPage = lazy(() => import('@/pages/DashboardPage'))
const ResourcesPage = lazy(() => import('@/pages/ResourcesPage'))
const KnowledgePage = lazy(() => import('@/pages/KnowledgePage'))
const PersonasPage = lazy(() => import('@/pages/PersonasPage'))
const SessionsPage = lazy(() => import('@/pages/SessionsPage'))
const SystemPage = lazy(() => import('@/pages/SystemPage'))
const DebugPage = lazy(() => import('@/pages/DebugPage'))

export default function App() {
  const location = useLocation()
  const auth = useQuery({
    queryKey: ['auth'],
    queryFn: async () => { const user = await api<AdminUser>('/auth/session'); setCsrfToken(user.csrfToken); return user },
    retry: false,
  })

  if (auth.isPending) return <div className="center-screen"><Loading label="正在验证安全会话" /></div>
  if (auth.isError && location.pathname !== '/login') return <Navigate to="/login" replace />

  return (
    <Suspense fallback={<div className="center-screen"><Loading /></div>}>
      <Routes>
        <Route path="/login" element={auth.data ? <Navigate to="/" replace /> : <LoginPage />} />
        {auth.data ? (
          <Route element={<Layout username={auth.data.username} />}>
            <Route index element={<DashboardPage />} />
            <Route path="avatars" element={<ResourcesPage kind="avatar" />} />
            <Route path="voices" element={<ResourcesPage kind="voice" />} />
            <Route path="knowledge" element={<KnowledgePage />} />
            <Route path="personas" element={<PersonasPage />} />
            <Route path="sessions" element={<SessionsPage />} />
            <Route path="system" element={<SystemPage />} />
            <Route path="debug" element={<DebugPage />} />
          </Route>
        ) : null}
        <Route path="*" element={<Navigate to={auth.data ? '/' : '/login'} replace />} />
      </Routes>
    </Suspense>
  )
}
