import { useEffect, useState } from 'react'
import { cn } from '@/lib/utils'
import type { VideoRendererStats } from '@/media/VideoRenderer'

/**
 * 遥测面板。
 *
 * 项目的工程原则是"延迟第一"，这些数字不该藏在 devtools 里 ——
 * 让它常驻界面，劣化时第一时间被看见。
 */
export function Telemetry({
  get,
  className,
}: {
  get: () => VideoRendererStats | undefined
  className?: string
}) {
  const [s, setS] = useState<VideoRendererStats>(EMPTY)

  useEffect(() => {
    const id = setInterval(() => setS({ ...(get() ?? EMPTY) }), 400)
    return () => clearInterval(id)
  }, [get])

  const drift = s.lastDriftMs
  const driftState = drift === null ? 'idle' : Math.abs(drift) > 80 ? 'bad' : 'ok'

  return (
    <div className={cn('panel rounded-sm px-4 py-3', className)}>
      <div className="mb-3 flex items-center justify-between">
        <span className="etched">telemetry</span>
        <span
          className="h-1.5 w-1.5 rounded-full"
          style={{
            background: driftState === 'bad' ? 'var(--color-fault)' : 'var(--color-etch)',
          }}
        />
      </div>

      <dl className="flex flex-wrap gap-x-6 gap-y-2 lg:block lg:space-y-2">
        <Row label="decoded" value={s.decoded} />
        <Row label="rendered" value={s.rendered} />
        <Row
          label="dropped"
          value={s.dropped}
          tone={s.dropped > 0 ? 'var(--color-out)' : undefined}
        />
        <Row label="queue" value={s.queueDepth} />
        <Row
          label="drift"
          value={drift === null ? '—' : `${drift > 0 ? '+' : ''}${drift.toFixed(0)}`}
          unit={drift === null ? '' : 'ms'}
          tone={driftState === 'bad' ? 'var(--color-fault)' : undefined}
        />
      </dl>

      {/* 漂移条：中点为完美同步，两侧为超前/落后 */}
      <div className="relative mt-3 h-1 overflow-hidden rounded-full bg-etch-soft">
        <span className="absolute left-1/2 top-0 h-full w-px bg-etch" />
        {drift !== null && (
          <span
            className="absolute top-0 h-full w-1 rounded-full transition-all duration-300"
            style={{
              left: `${clamp(50 + drift / 4, 2, 98)}%`,
              background: driftState === 'bad' ? 'var(--color-fault)' : 'var(--color-out)',
            }}
          />
        )}
      </div>
    </div>
  )
}

function Row({
  label,
  value,
  unit,
  tone,
}: {
  label: string
  value: number | string
  unit?: string
  tone?: string
}) {
  return (
    <div className="flex items-baseline gap-2 lg:justify-between lg:gap-4">
      <dt className="etched">{label}</dt>
      <dd className="tabular text-xs" style={{ color: tone ?? 'var(--color-ink)' }}>
        {value}
        {unit && <span className="ml-0.5 text-ink-faint">{unit}</span>}
      </dd>
    </div>
  )
}

function clamp(v: number, lo: number, hi: number) {
  return Math.min(hi, Math.max(lo, v))
}

const EMPTY: VideoRendererStats = {
  decoded: 0,
  rendered: 0,
  dropped: 0,
  queueDepth: 0,
  lastDriftMs: null,
}
