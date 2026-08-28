import type { ButtonHTMLAttributes, HTMLAttributes, ReactNode } from 'react'
import { AlertCircle, CheckCircle2, LoaderCircle } from 'lucide-react'

export function PageHeader({ eyebrow, title, description, action }: { eyebrow: string; title: string; description: string; action?: ReactNode }) {
  return (
    <header className="page-header">
      <div>
        <p className="eyebrow">{eyebrow}</p>
        <h1>{title}</h1>
        <p className="page-description">{description}</p>
      </div>
      {action ? <div className="page-action">{action}</div> : null}
    </header>
  )
}

export function Card({ className = '', ...props }: HTMLAttributes<HTMLDivElement>) {
  return <section className={`card ${className}`} {...props} />
}

export function Button({ variant = 'primary', className = '', ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: 'primary' | 'secondary' | 'danger' | 'ghost' }) {
  return <button className={`button button-${variant} ${className}`} {...props} />
}

export function Status({ value }: { value: string }) {
  const normalized = value.toLowerCase()
  const tone = ['ready', 'healthy', 'enabled', 'published', 'listening'].includes(normalized)
    ? 'success'
    : ['blocked', 'processing', 'degraded', 'thinking', 'speaking'].includes(normalized)
      ? 'warning'
      : ['offline', 'failed', 'error', 'abandoned'].includes(normalized)
        ? 'danger'
        : 'neutral'
  const labels: Record<string, string> = { ready: '已就绪', blocked: '待接入', healthy: '正常', degraded: '降级', offline: '离线', processing: '处理中', failed: '失败', published: '已发布', active: '进行中', ended: '已结束', abandoned: '异常结束', listening: '聆听', thinking: '思考', speaking: '播报' }
  return <span className={`status status-${tone}`}><span />{labels[normalized] ?? value}</span>
}

export function EmptyState({ title, description }: { title: string; description: string }) {
  return <div className="empty-state"><div className="empty-mark">◇</div><h3>{title}</h3><p>{description}</p></div>
}

export function Loading({ label = '正在读取数据' }: { label?: string }) {
  return <div className="loading"><LoaderCircle aria-hidden /><span>{label}</span></div>
}

export function ErrorState({ error }: { error: unknown }) {
  const message = error instanceof Error ? error.message : '请求失败'
  return <div className="error-state" role="alert"><AlertCircle aria-hidden /><div><strong>无法载入数据</strong><p>{message}</p></div></div>
}

export function Confirm({ children, message, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { message: string }) {
  return <Button {...props} onClick={(event) => { if (!window.confirm(message)) { event.preventDefault(); return } ; props.onClick?.(event) }}>{children}</Button>
}

export function Notice({ children }: { children: ReactNode }) {
  return <div className="notice"><CheckCircle2 aria-hidden />{children}</div>
}
