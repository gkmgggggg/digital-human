import { forwardRef } from 'react'
import { cn } from '@/lib/utils'
import type { SessionState } from '@dh/shared'

interface Props {
  state: SessionState
  className?: string
}

/**
 * 数字人舞台。用 <canvas> 而非 <video> —— WebCodecs 解出的是 VideoFrame，
 * 需自行绘制。
 */
export const AvatarStage = forwardRef<HTMLCanvasElement, Props>(function AvatarStage(
  { state, className },
  ref,
) {
  return (
    <div className={cn('relative overflow-hidden rounded-2xl bg-black/40', className)}>
      <canvas
        ref={ref}
        className="h-full w-full object-contain"
        width={1280}
        height={720}
      />
      {state === 'idle' && (
        <div className="absolute inset-0 grid place-items-center text-sm text-white/40">
          未开始
        </div>
      )}
      {state === 'thinking' && (
        <div className="absolute bottom-4 left-1/2 -translate-x-1/2">
          <ThinkingDots />
        </div>
      )}
    </div>
  )
})

function ThinkingDots() {
  return (
    <div className="flex gap-1.5">
      {[0, 1, 2].map((i) => (
        <span
          key={i}
          className="h-2 w-2 animate-bounce rounded-full bg-white/60"
          style={{ animationDelay: `${i * 120}ms` }}
        />
      ))}
    </div>
  )
}
