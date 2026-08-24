import { cn } from '@/lib/utils'
import type { SessionState } from '@dh/shared'

/**
 * 信号链 —— 本界面的核心。
 *
 * 把内部流水线（听 → 想 → 合成 → 说）直接暴露为 UI：
 * 既是状态指示，也是这套系统"延迟第一"工程哲学的可视化。
 * 光沿链条流动的方向即数据流向。
 */

interface Stage {
  key: string
  label: string
  code: string
  /** 该阶段属于输入通路还是输出通路 */
  rail: 'in' | 'out'
}

const STAGES: Stage[] = [
  { key: 'listening', label: '聆听', code: 'ASR', rail: 'in' },
  { key: 'thinking', label: '推理', code: 'LLM', rail: 'out' },
  { key: 'synth', label: '合成', code: 'TTS', rail: 'out' },
  { key: 'speaking', label: '发声', code: 'RND', rail: 'out' },
]

/** 会话状态 → 链条上被点亮的位置。合成与发声在体验上连续，故同亮。 */
function activeIndex(state: SessionState): number {
  switch (state) {
    case 'listening': return 0
    case 'thinking': return 1
    case 'speaking': return 3
    default: return -1
  }
}

export function SignalChain({ state, className }: { state: SessionState; className?: string }) {
  const active = activeIndex(state)

  return (
    <div className={cn('flex items-stretch', className)}>
      {STAGES.map((stage, i) => {
        const isActive = i === active || (state === 'speaking' && i === 2)
        const isPast = active >= 0 && i < active
        const tone = stage.rail === 'in' ? 'var(--color-in)' : 'var(--color-out)'

        return (
          <div key={stage.key} className="flex items-stretch">
            <div className="flex flex-col items-center gap-2 px-1">
              {/* 指示灯 */}
              <div className="relative grid h-4 w-4 place-items-center">
                {isActive && (
                  <span
                    className="absolute inset-0 rounded-full"
                    style={{
                      background: tone,
                      filter: 'blur(7px)',
                      animation: 'breathe 1.6s ease-in-out infinite',
                    }}
                  />
                )}
                <span
                  className="relative rounded-full transition-all duration-500"
                  style={{
                    width: isActive ? 8 : 5,
                    height: isActive ? 8 : 5,
                    background: isActive
                      ? tone
                      : isPast
                        ? `color-mix(in oklch, ${tone} 45%, var(--color-etch))`
                        : 'var(--color-etch)',
                  }}
                />
              </div>

              <span
                className="etched transition-colors duration-500"
                style={{
                  color: isActive ? tone : undefined,
                  fontSize: 10,
                  letterSpacing: '0.2em',
                }}
              >
                {stage.code}
              </span>
              <span
                className={cn(
                  'text-[11px] leading-none tracking-wide transition-colors duration-500',
                  isActive ? 'text-ink' : 'text-ink-faint',
                )}
              >
                {stage.label}
              </span>
            </div>

            {/* 连接段：活跃时有光流过，方向即数据流向 */}
            {i < STAGES.length - 1 && (
              <div className="relative mt-[7px] h-[2px] w-14 self-start overflow-hidden rounded-full bg-etch-soft">
                {isActive && (
                  <span
                    className="absolute inset-y-0 w-1/3"
                    style={{
                      background: `linear-gradient(90deg, transparent, ${tone}, transparent)`,
                      animation: 'flow 1.3s linear infinite',
                    }}
                  />
                )}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
