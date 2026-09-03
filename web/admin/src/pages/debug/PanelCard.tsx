import type { ReactNode } from 'react'
import { Card } from '@/components/ui'

/** 四个自测面板共用的卡片骨架：eyebrow + 标题 + 右上状态 + 说明。 */
export function PanelCard({
  eyebrow,
  title,
  caption,
  aside,
  children,
}: {
  eyebrow: string
  title: string
  caption?: ReactNode
  aside?: ReactNode
  children: ReactNode
}) {
  return (
    <Card className="debug-panel">
      <div className="card-head">
        <div>
          <p className="eyebrow">{eyebrow}</p>
          <h2>{title}</h2>
        </div>
        {aside}
      </div>
      {caption ? <p className="card-caption">{caption}</p> : null}
      {children}
    </Card>
  )
}

export type RunPhase = 'idle' | 'running' | 'done' | 'failed'

const PHASES: Record<RunPhase, { tone: string; label: string }> = {
  idle: { tone: 'neutral', label: '待运行' },
  running: { tone: 'warning', label: '运行中' },
  done: { tone: 'success', label: '已完成' },
  failed: { tone: 'danger', label: '失败' },
}

/**
 * 由运行控制的三个信号推出展示相位。
 * @param hasResult 是否已经收到过任何结果，用于区分“跑完了”和“还没跑”。
 */
export function runPhase(running: boolean, error: unknown, hasResult: boolean): RunPhase {
  if (running) return 'running'
  if (error) return 'failed'
  return hasResult ? 'done' : 'idle'
}

export function RunBadge({ phase }: { phase: RunPhase }) {
  const { tone, label } = PHASES[phase]
  return (
    <span className={`status status-${tone} run-badge${phase === 'running' ? ' is-running' : ''}`}>
      <span />
      {label}
    </span>
  )
}

/** 结果区尚无数据时的占位，避免空卡片只剩一行灰字。 */
export function DebugEmpty({ label, hint }: { label: string; hint?: string }) {
  return (
    <div className="debug-empty">
      <i aria-hidden>◇</i>
      <span>{label}</span>
      {hint ? <small>{hint}</small> : null}
    </div>
  )
}
