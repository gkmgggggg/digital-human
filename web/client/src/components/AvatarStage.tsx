import { forwardRef } from 'react'
import type * as React from 'react'
import { cn } from '@/lib/utils'
import type { SessionState } from '@dh/shared'

/**
 * 数字人舞台 —— 取景器隐喻。
 *
 * 原生模式用 <canvas> 绘制 WebCodecs VideoFrame；LiveTalking 模式用 <video>
 * 承载 WebRTC 音视频轨道。
 * 四角取景标记随状态张合，思考态有扫描线掠过。
 */
export const AvatarStage = forwardRef<
  HTMLCanvasElement,
  {
    state: SessionState
    provider?: 'native' | 'livetalk'
    videoRef?: React.Ref<HTMLVideoElement>
    className?: string
    children?: React.ReactNode
  }
>(function AvatarStage({ state, provider = 'native', videoRef, className, children }, ref) {
  const live = state !== 'idle'
  const tone =
    state === 'listening' ? 'var(--color-in)' : live ? 'var(--color-out)' : 'var(--color-etch)'

  return (
    <div className={cn('relative isolate', className)}>
      {/* 画面容器 */}
      <div className="panel relative h-full w-full overflow-hidden rounded-sm">
        {provider === 'livetalk' ? (
          <video
            ref={videoRef}
            autoPlay
            playsInline
            onClick={(event) => void event.currentTarget.play()}
            className="h-full w-full bg-black object-contain"
          />
        ) : (
          <canvas
            ref={ref}
            width={1280}
            height={720}
            className="h-full w-full object-contain"
          />
        )}

        {/* 取景辅助线：三分线 + 中心标记。取景器不该是空屏。 */}
        <Reticle dim={live} />

        {/* 待机遮罩 */}
        {state === 'idle' && (
          <div className="absolute inset-0 grid place-items-center">
            <div className="flex flex-col items-center gap-3">
              <span
                className="h-10 w-px"
                style={{
                  background: 'linear-gradient(180deg, transparent, var(--color-etch))',
                }}
              />
              <span className="etched">standby</span>
              <span className="text-[13px] text-ink-dim">
                {provider === 'livetalk' ? '连接 LiveTalking 开始' : '按下麦克风开始'}
              </span>
            </div>
          </div>
        )}

        {/* 推理中：扫描线 */}
        {state === 'thinking' && (
          <div
            className="pointer-events-none absolute inset-x-0 top-0 h-16"
            style={{
              background:
                'linear-gradient(180deg, transparent, oklch(0.79 0.155 68 / 0.10), transparent)',
              animation: 'scanline 1.9s var(--ease-instrument) infinite',
            }}
          />
        )}

        {children}

        {/* 屏幕曲率：内阴影 + 顶部高光 */}
        <div
          className="pointer-events-none absolute inset-0"
          style={{
            boxShadow:
              'inset 0 0 90px oklch(0 0 0 / 0.55), inset 0 1px 0 oklch(1 0 0 / 0.05)',
          }}
        />
      </div>

      {/* 四角取景标记 */}
      {(['tl', 'tr', 'bl', 'br'] as const).map((corner) => (
        <Corner key={corner} at={corner} tone={tone} open={live} />
      ))}

      {/* 顶栏刻印 */}
      <div className="absolute -top-5 left-0 flex items-center gap-2">
        <span className="etched">stage</span>
        <span className="h-px w-6 bg-etch" />
        <span className="etched tabular">
          {provider === 'livetalk' ? 'webrtc · livetalking' : '1280×720'}
        </span>
      </div>
    </div>
  )
})

/** 三分线与中心十字。活跃时淡出，避免干扰画面。 */
function Reticle({ dim }: { dim: boolean }) {
  return (
    <svg
      aria-hidden
      className="pointer-events-none absolute inset-0 h-full w-full transition-opacity duration-700"
      style={{ opacity: dim ? 0.045 : 0.5 }}
      preserveAspectRatio="none"
      viewBox="0 0 120 68"
    >
      <g stroke="var(--color-etch)" strokeWidth="0.28">
        <line x1="40" y1="0" x2="40" y2="68" strokeDasharray="0.8 2.4" />
        <line x1="80" y1="0" x2="80" y2="68" strokeDasharray="0.8 2.4" />
        <line x1="0" y1="22.7" x2="120" y2="22.7" strokeDasharray="0.8 2.4" />
        <line x1="0" y1="45.3" x2="120" y2="45.3" strokeDasharray="0.8 2.4" />
      </g>
      <g stroke="var(--color-etch)" strokeWidth="0.55">
        <line x1="57" y1="34" x2="63" y2="34" />
        <line x1="60" y1="31" x2="60" y2="37" />
      </g>
    </svg>
  )
}

function Corner({
  at,
  tone,
  open,
}: {
  at: 'tl' | 'tr' | 'bl' | 'br'
  tone: string
  open: boolean
}) {
  const pos = {
    tl: 'left-0 top-0 border-l-2 border-t-2',
    tr: 'right-0 top-0 border-r-2 border-t-2',
    bl: 'left-0 bottom-0 border-b-2 border-l-2',
    br: 'right-0 bottom-0 border-b-2 border-r-2',
  }[at]

  const shift = {
    tl: open ? '-6px, -6px' : '0, 0',
    tr: open ? '6px, -6px' : '0, 0',
    bl: open ? '-6px, 6px' : '0, 0',
    br: open ? '6px, 6px' : '0, 0',
  }[at]

  return (
    <span
      aria-hidden
      className={cn('pointer-events-none absolute h-4 w-4 transition-all duration-700', pos)}
      style={{
        borderColor: tone,
        transform: `translate(${shift})`,
        transitionTimingFunction: 'var(--ease-instrument)',
        opacity: open ? 0.9 : 0.35,
      }}
    />
  )
}
