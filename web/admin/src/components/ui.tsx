import { useEffect, useId, type ButtonHTMLAttributes, type FormEvent, type HTMLAttributes, type ReactNode } from 'react'
import { AlertCircle, AudioLines, CheckCircle2, ChevronLeft, ChevronRight, Image as ImageIcon, LoaderCircle, Search, X } from 'lucide-react'

export { Select } from './Select'
export type { SelectOption } from './Select'
export { DateTimePicker } from './DateTimePicker'
export { Checkbox } from './Checkbox'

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

export function Pager({ page, pageSize, total, unit = '条', onChange }: { page: number; pageSize: number; total: number; unit?: string; onChange: (next: number) => void }) {
  const pageCount = Math.max(1, Math.ceil(total / pageSize))
  const first = total === 0 ? 0 : (page - 1) * pageSize + 1
  const last = Math.min(page * pageSize, total)
  if (total <= pageSize) return null
  return (
    <nav className="pager" aria-label="分页">
      <span className="pager-note">第 {first}–{last} {unit} · 共 {total} {unit}</span>
      <div className="pager-actions">
        <Button variant="ghost" onClick={() => onChange(page - 1)} disabled={page <= 1} aria-label="上一页"><ChevronLeft />上一页</Button>
        <span className="pager-page" aria-live="polite"><b>{page}</b><i>/</i>{pageCount}</span>
        <Button variant="ghost" onClick={() => onChange(page + 1)} disabled={page >= pageCount} aria-label="下一页">下一页<ChevronRight /></Button>
      </div>
      <span className="pager-note pager-size">每页 {pageSize} {unit}</span>
    </nav>
  )
}

export function SearchBox({ value, label, placeholder, onChange }: { value: string; label?: string; placeholder: string; onChange: (next: string) => void }) {
  return (
    <label className="search-box">
      <Search aria-hidden />
      <input value={value} aria-label={label ?? placeholder} placeholder={placeholder} onChange={(event) => onChange(event.target.value)} />
    </label>
  )
}

interface QueryLike<T> {
  isPending: boolean
  isError: boolean
  error: unknown
  data: T | undefined
}

/** Renders the shared loading / error / empty / data ladder around a react-query result. */
export function QueryState<T extends { items: unknown[] }>({ query, empty, children }: { query: QueryLike<T>; empty: { title: string; description: string }; children: (data: T) => ReactNode }) {
  if (query.isError) return <ErrorState error={query.error} />
  if (query.isPending || query.data === undefined) return <Loading />
  if (query.data.items.length === 0) return <EmptyState title={empty.title} description={empty.description} />
  return <>{children(query.data)}</>
}

export function useEscapeKey(onEscape: () => void) {
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.defaultPrevented) onEscape()
    }
    document.addEventListener('keydown', handleKeyDown)
    return () => document.removeEventListener('keydown', handleKeyDown)
  }, [onEscape])
}

/**
 * Modal surface shared by every admin dialog: overlay dismissal, Escape handling and
 * the labelled `dialog` semantics. Pass `onSubmit` to render the panel as a form.
 */
export function Modal({
  title,
  eyebrow,
  description,
  icon,
  layout = 'heading',
  role = 'dialog',
  className = '',
  closeLabel = '关闭弹窗',
  onClose,
  onSubmit,
  children,
}: {
  title: string
  eyebrow?: string
  description?: string
  icon?: ReactNode
  layout?: 'heading' | 'plain'
  role?: 'dialog' | 'alertdialog'
  className?: string
  closeLabel?: string
  onClose: () => void
  onSubmit?: (event: FormEvent<HTMLFormElement>) => void
  children?: ReactNode
}) {
  const titleId = useId()
  const descriptionId = useId()
  useEscapeKey(onClose)
  const panelProps = {
    className: `dialog ${className}`,
    role,
    'aria-modal': true as const,
    'aria-labelledby': titleId,
    'aria-describedby': description ? descriptionId : undefined,
  }
  const body = <>
    {icon ? <div className="danger-mark">{icon}</div> : null}
    {layout === 'heading'
      ? <div className="dialog-heading">
        <div>{eyebrow ? <p className="eyebrow">{eyebrow}</p> : null}<h2 id={titleId}>{title}</h2></div>
        <button className="dialog-close" type="button" onClick={onClose} aria-label={closeLabel}><X /></button>
      </div>
      : <>{eyebrow ? <p className="eyebrow">{eyebrow}</p> : null}<h2 id={titleId}>{title}</h2></>}
    {description ? <p id={descriptionId}>{description}</p> : null}
    {children}
  </>
  return (
    <div className="dialog-layer" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}>
      {onSubmit
        ? <form {...panelProps} onSubmit={onSubmit}>{body}</form>
        : <section {...panelProps}>{body}</section>}
    </div>
  )
}

export function ConfirmDialog({
  title,
  description,
  eyebrow,
  confirmLabel = '确认',
  pendingLabel = '处理中…',
  icon = <AlertCircle aria-hidden />,
  blocker,
  error,
  isPending = false,
  onClose,
  onConfirm,
}: {
  title: string
  description: string
  eyebrow?: string
  confirmLabel?: string
  pendingLabel?: string
  icon?: ReactNode
  blocker?: string
  error?: unknown
  isPending?: boolean
  onClose: () => void
  onConfirm: () => void
}) {
  const message = error instanceof Error ? error.message : null
  return (
    <Modal
      className="confirm-dialog"
      role="alertdialog"
      layout="plain"
      icon={icon}
      eyebrow={eyebrow}
      title={title}
      description={description}
      onClose={onClose}
    >
      {blocker ? <div className="processor-warning">{blocker}</div> : null}
      {message ? <div className="login-error" role="alert">{message}</div> : null}
      <div className="dialog-actions">
        <Button type="button" variant="secondary" onClick={onClose}>取消</Button>
        <Button type="button" variant="danger" onClick={onConfirm} disabled={isPending || Boolean(blocker)}>
          {isPending ? pendingLabel : confirmLabel}
        </Button>
      </div>
    </Modal>
  )
}

/** Plays back an asset by MIME type, falling back to a static note when the browser cannot render it. */
export function MediaPreview({ src, mimeType, alt, fallback }: { src: string | null; mimeType: string | null; alt: string; fallback?: ReactNode }) {
  if (src && mimeType?.startsWith('video/')) return <video src={src} controls playsInline preload="metadata">当前浏览器无法播放该视频。</video>
  if (src && mimeType?.startsWith('image/')) return <img src={src} alt={alt} />
  if (src && mimeType?.startsWith('audio/')) return <div className="audio-player"><AudioLines aria-hidden /><audio src={src} controls preload="metadata" /></div>
  return <>{fallback ?? <div className="asset-unavailable"><ImageIcon aria-hidden />该素材无法在浏览器中预览</div>}</>
}

export function Notice({ children }: { children: ReactNode }) {
  return <div className="notice"><CheckCircle2 aria-hidden />{children}</div>
}
