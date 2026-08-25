import { cn } from '@/lib/utils'

/**
 * 声波环 —— 同心圆随输入电平呼吸。
 *
 * 不做成普通圆按钮：这是整个界面唯一的输入口，
 * 它的视觉重量应当与舞台相称。
 */
export function VoiceControl({
  active,
  level,
  onClick,
  labels,
}: {
  active: boolean
  level: number
  onClick: () => void
  labels?: { inactive: string; active: string }
}) {
  // rms 通常在 0~0.3，需放大后截断才有可见反馈
  const amp = Math.min(level * 5.5, 1)

  return (
    <button
      onClick={onClick}
      aria-label={active ? (labels?.active ?? '结束对话') : (labels?.inactive ?? '开始对话')}
      className="group relative grid h-24 w-24 shrink-0 place-items-center rounded-full outline-none"
    >
      {/* 电平环：实时缩放 */}
      {active && (
        <span
          className="absolute inset-0 rounded-full border transition-transform duration-75 ease-out"
          style={{
            borderColor: 'var(--color-in)',
            opacity: 0.25 + amp * 0.5,
            transform: `scale(${1 + amp * 0.28})`,
          }}
        />
      )}

      {/* 静态外环：脉冲扩散 */}
      {active && (
        <span
          className="absolute inset-0 rounded-full border"
          style={{
            borderColor: 'var(--color-in-deep)',
            animation: 'ringOut 2.4s var(--ease-instrument) infinite',
          }}
        />
      )}

      {/* 主体 */}
      <span
        className={cn(
          'relative grid h-[68px] w-[68px] place-items-center rounded-full transition-all duration-500',
          active ? 'bg-in/12' : 'bg-panel group-hover:bg-panel-hi',
        )}
        style={{
          border: `1px solid ${active ? 'var(--color-in)' : 'var(--color-etch)'}`,
          boxShadow: active
            ? `0 0 ${12 + amp * 20}px oklch(0.8 0.15 160 / ${0.15 + amp * 0.3})`
            : 'inset 0 1px 0 oklch(1 0 0 / 0.04)',
        }}
      >
        <MicGlyph active={active} amp={amp} />
      </span>

      <span
        className="etched absolute -bottom-5 left-1/2 -translate-x-1/2 whitespace-nowrap transition-colors"
        style={{ color: active ? 'var(--color-in)' : undefined }}
      >
        {active ? (labels?.active ?? 'live') : (labels?.inactive ?? 'start')}
      </span>
    </button>
  )
}

/** 自绘话筒：三根竖条随电平起伏，比图标库的静态话筒更有信息量。 */
function MicGlyph({ active, amp }: { active: boolean; amp: number }) {
  const bars = [0.5, 1, 0.7]
  return (
    <svg width="26" height="26" viewBox="0 0 20 20" fill="none" aria-hidden>
      {bars.map((base, i) => {
        const h = active ? 4 + base * (3 + amp * 9) : 4 + base * 3
        return (
          <rect
            key={i}
            x={4.5 + i * 5.5}
            y={10 - h / 2}
            width="2.2"
            height={h}
            rx="1"
            fill={active ? 'var(--color-in)' : 'var(--color-ink-dim)'}
            style={{ transition: 'all 90ms linear' }}
          />
        )
      })}
    </svg>
  )
}
