import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter } from 'react-router-dom'
import App from './App'
import './index.css'

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 15_000, retry: 1, refetchOnWindowFocus: false } },
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      {/* 根路由保留尾部斜杠，与 Vite 的 /admin/ base 一致，避免总览刷新报错。 */}
      <BrowserRouter basename="/admin/">
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
)
