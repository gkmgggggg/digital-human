import { cn } from '@/lib/utils'
import type { SessionState } from '@dh/shared'

/**
 * 字幕层 —— 叠在画面底部，影院/同传隐喻，不是聊天气泡。
 *
 * 上行是用户的实时识别（会被后续 partial 覆盖，故用未定稿的视觉：
 * 低对比 + 光标），下行只展示已经随音频主时钟实际播出的回复（逐字上屏）。
 * 叠加而非独立面板：画面是主体，字幕是画面的一部分。
 */
export function TranscriptBar({
  partial,
  reply,
  state,
}: {
  partial: string
  reply: string
  state: SessionState
}) {
  const empty = !partial && !reply
  const speaking = state === 'speaking'
  // 提示只在等待用户开口时出现；推理中已有扫描线表达系统在忙，再提示会误导
  const showHint = empty && state === 'listening'

  return (
    <div
      className={cn(
        'pointer-events-none absolute inset-x-0 bottom-0 px-6 pb-5 pt-16 transition-opacity duration-500',
        empty && state === 'idle' ? 'opacity-0' : 'opacity-100',
      )}
      style={{
        background: 'linear-gradient(180deg, transparent, oklch(0.10 0.01 252 / 0.92) 42%)',
      }}
    >
      <div className="mx-auto max-w-[46rem] space-y-2">
        {showHint && <p className="text-[13px] text-ink-faint">请开始说话…</p>}

        {partial && (
          <p className="flex items-start gap-2.5 text-[13px] leading-relaxed text-ink-dim">
            <span className="etched mt-[5px] shrink-0" style={{ color: 'var(--color-in)' }}>
              in
            </span>
            <span>
              {partial}
              <Caret tone="var(--color-in)" thin />
            </span>
          </p>
        )}

        {reply && (
          <p className="flex items-start gap-2.5 text-[15px] leading-relaxed text-ink">
            <span className="etched mt-[7px] shrink-0" style={{ color: 'var(--color-out)' }}>
              out
            </span>
            <span>
              {reply}
              {speaking && <Caret tone="var(--color-out)" />}
            </span>
          </p>
        )}
      </div>
    </div>
  )
}

function Caret({ tone, thin }: { tone: string; thin?: boolean }) {
  return (
    <span
      className={cn(
        'ml-1 inline-block translate-y-0.5 rounded-full',
        thin ? 'h-3.5 w-[2px]' : 'h-4 w-[3px]',
      )}
      style={{ background: tone, animation: 'breathe 0.9s ease-in-out infinite' }}
    />
  )
}
