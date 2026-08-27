import { useRef, useState } from 'react'
import type { SessionState } from '@dh/shared'
import { AvatarStage } from '@/components/AvatarStage'
import { SignalChain } from '@/components/SignalChain'
import { SoundControl } from '@/components/SoundControl'
import { Telemetry } from '@/components/Telemetry'
import { TranscriptBar } from '@/components/TranscriptBar'
import { VoiceControl } from '@/components/VoiceControl'
import { useConversation } from '@/hooks/useConversation'
import { useSession } from '@/store/session'

export default function App() {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const [volume, setVolume] = useState(1)
  const lastAudibleVolume = useRef(1)
  const { start, stop, interrupt, sendText, stats } = useConversation(canvasRef, volume)
  const { state, connected, partial, reply, error, micLevel } = useSession()
  const [draft, setDraft] = useState('')
  const [shutter, setShutter] = useState(0)

  const handleInterrupt = () => {
    interrupt()
    setShutter((n) => n + 1) // 触发一次闸门动画
  }

  const handleVolumeChange = (nextVolume: number) => {
    setVolume(nextVolume)
    if (nextVolume > 0) lastAudibleVolume.current = nextVolume
  }

  const handleToggleMute = () => {
    setVolume((currentVolume) => {
      if (currentVolume > 0) {
        lastAudibleVolume.current = currentVolume
        return 0
      }
      return lastAudibleVolume.current
    })
  }

  return (
    <div className="relative z-10 flex h-full flex-col">
      <Header state={state} />

      <main className="grid min-h-0 flex-1 grid-rows-[1fr_auto] gap-5 px-8 pb-5 pt-1 lg:grid-cols-[1fr_216px] lg:grid-rows-1">
        {/* 主区：舞台占满，字幕叠在画面底部 */}
        <div className="flex min-h-0 flex-col">
          <div className="anim-boot relative min-h-0 flex-1" style={{ animationDelay: '80ms' }}>
            <AvatarStage ref={canvasRef} state={state} className="h-full">
              <TranscriptBar partial={partial} reply={reply} state={state} />
            </AvatarStage>
            {/* 打断闸门：一次性快速关闭效果 */}
            {shutter > 0 && (
              <span
                key={shutter}
                aria-hidden
                className="pointer-events-none absolute inset-0 origin-top rounded-sm"
                style={{
                  background:
                    'linear-gradient(180deg, oklch(0.79 0.155 68 / 0.22), transparent 70%)',
                  animation: 'shutter 420ms var(--ease-instrument) forwards',
                }}
              />
            )}
          </div>
        </div>

        {/* 仪表侧列 */}
        <aside className="anim-boot flex flex-col gap-4" style={{ animationDelay: '240ms' }}>
          <Telemetry get={stats} />
          <div className="hidden lg:block">
            <Legend />
          </div>
          {error && <Fault message={error} />}
          <div className="flex-1" />
        </aside>
      </main>

      <Console
        connected={connected}
        micLevel={micLevel}
        canInterrupt={state === 'speaking' || state === 'thinking'}
        draft={draft}
        onDraft={setDraft}
        onToggle={() => void (connected ? stop() : start())}
        onInterrupt={handleInterrupt}
        volume={volume}
        onVolumeChange={handleVolumeChange}
        onToggleMute={handleToggleMute}
        onSubmit={() => {
          const t = draft.trim()
          if (!t) return
          sendText(t)
          setDraft('')
        }}
      />
    </div>
  )
}

function Header({ state }: { state: SessionState }) {
  return (
    <header className="anim-boot px-8 pb-6 pt-7">
      <div className="flex items-baseline justify-between">
        <div className="flex items-baseline gap-3.5">
          <h1
            className="text-[22px] leading-none"
            style={{
              fontFamily: 'var(--font-display)',
              fontWeight: 620,
              fontVariationSettings: "'wdth' 108, 'opsz' 24",
              letterSpacing: '-0.015em',
            }}
          >
            数字人实时对话
          </h1>
          <span className="etched">realtime avatar</span>
        </div>
        <span className="etched">v0.1.0</span>
      </div>

      {/* 信号链独占一带：它是本界面的核心，不该挤在角落 */}
      <div
        className="mt-5 flex items-center gap-6 rounded-sm border border-etch-soft px-6 py-3"
        style={{
          background:
            'linear-gradient(90deg, oklch(1 0 0 / 0.022), transparent 60%), var(--color-panel)',
        }}
      >
        <span className="etched shrink-0">pipeline</span>
        <div className="h-6 w-px bg-etch-soft" />
        <SignalChain state={state} />
      </div>
    </header>
  )
}

function Console({
  connected,
  micLevel,
  canInterrupt,
  draft,
  onDraft,
  onToggle,
  onInterrupt,
  volume,
  onVolumeChange,
  onToggleMute,
  onSubmit,
}: {
  connected: boolean
  micLevel: number
  canInterrupt: boolean
  draft: string
  onDraft: (v: string) => void
  onToggle: () => void
  onInterrupt: () => void
  volume: number
  onVolumeChange: (volume: number) => void
  onToggleMute: () => void
  onSubmit: () => void
}) {
  return (
    <footer
      className="anim-boot border-t border-etch-soft px-8 pb-8 pt-5"
      style={{
        animationDelay: '320ms',
        background: 'linear-gradient(180deg, transparent, oklch(0 0 0 / 0.25))',
      }}
    >
      <div className="grid grid-cols-[96px_auto_minmax(0,1fr)] items-center gap-x-5 gap-y-5 lg:grid-cols-[96px_auto_190px_minmax(0,1fr)]">
        <VoiceControl active={connected} level={micLevel} onClick={onToggle} />

        <button
          onClick={onInterrupt}
          disabled={!canInterrupt}
          className="group relative h-10 shrink-0 rounded-sm border px-5 text-xs tracking-wide transition-all duration-300 disabled:cursor-not-allowed disabled:opacity-45"
          style={{
            borderColor: canInterrupt ? 'var(--color-out-deep)' : 'var(--color-etch)',
            color: canInterrupt ? 'var(--color-out)' : 'var(--color-ink-faint)',
            background: canInterrupt ? 'oklch(0.79 0.155 68 / 0.06)' : 'transparent',
          }}
        >
          打断
        </button>

        <SoundControl
          volume={volume}
          onChange={onVolumeChange}
          onToggleMute={onToggleMute}
        />

        <form
          className="relative col-span-3 min-w-0 lg:col-span-1"
          onSubmit={(e) => {
            e.preventDefault()
            onSubmit()
          }}
        >
          <span className="etched pointer-events-none absolute -top-2 left-3 bg-chassis px-1.5">
            text input
          </span>
          <input
            value={draft}
            onChange={(e) => onDraft(e.target.value)}
            placeholder="也可以直接打字…"
            className="h-11 w-full rounded-sm border border-etch-soft bg-panel px-4 text-sm outline-none transition-colors placeholder:text-ink-faint focus:border-etch focus:bg-panel-hi"
          />
        </form>
      </div>
    </footer>
  )
}

function Fault({ message }: { message: string }) {
  return (
    <div
      className="rounded-sm border px-3.5 py-3"
      style={{
        borderColor: 'color-mix(in oklch, var(--color-fault) 45%, transparent)',
        background: 'color-mix(in oklch, var(--color-fault) 10%, transparent)',
      }}
    >
      <span className="etched" style={{ color: 'var(--color-fault)' }}>
        fault
      </span>
      <p className="mt-1.5 text-xs leading-relaxed" style={{ color: 'var(--color-fault)' }}>
        {message}
      </p>
    </div>
  )
}

/** 图例：两个强调色的语义是严格的，明示出来 */
function Legend() {
  return (
    <div className="panel space-y-2.5 rounded-sm px-4 py-3.5">
      <span className="etched">signal legend</span>
      <LegendRow tone="var(--color-in)" label="输入通路" note="麦克风 · 识别" />
      <LegendRow tone="var(--color-out)" label="输出通路" note="推理 · 合成 · 发声" />
    </div>
  )
}

function LegendRow({ tone, label, note }: { tone: string; label: string; note: string }) {
  return (
    <div className="flex items-center gap-2.5">
      <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: tone }} />
      <div className="min-w-0">
        <div className="text-[11px] leading-tight text-ink-dim">{label}</div>
        <div className="etched leading-tight">{note}</div>
      </div>
    </div>
  )
}
