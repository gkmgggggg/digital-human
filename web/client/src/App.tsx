import { useRef, useState } from 'react'
import { AvatarStage } from '@/components/AvatarStage'
import { LatencyHUD } from '@/components/LatencyHUD'
import { MicButton } from '@/components/MicButton'
import { StateIndicator } from '@/components/StateIndicator'
import { Subtitle } from '@/components/Subtitle'
import { useConversation } from '@/hooks/useConversation'
import { useSession } from '@/store/session'

export default function App() {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const { start, stop, interrupt, sendText, stats } = useConversation(canvasRef)
  const { state, connected, partial, reply, error, micLevel } = useSession()
  const [draft, setDraft] = useState('')

  return (
    <div className="mx-auto flex h-full max-w-3xl flex-col gap-4 p-6">
      <header className="flex items-center justify-between">
        <h1 className="text-lg font-semibold tracking-tight">数字人实时对话</h1>
        <StateIndicator state={state} />
      </header>

      <div className="relative flex-1">
        <AvatarStage ref={canvasRef} state={state} className="h-full" />
        <LatencyHUD get={stats} />
      </div>

      {error && (
        <div className="rounded-lg bg-red-500/15 px-3 py-2 text-sm text-red-300">{error}</div>
      )}

      <div className="min-h-16">
        <Subtitle partial={partial} reply={reply} />
      </div>

      <div className="flex items-center gap-3">
        <MicButton
          active={connected}
          level={micLevel}
          onClick={() => void (connected ? stop() : start())}
        />
        <button
          onClick={interrupt}
          disabled={state !== 'speaking'}
          className="rounded-lg bg-white/10 px-4 py-2 text-sm disabled:opacity-30"
        >
          打断
        </button>
        <form
          className="flex flex-1 gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (!draft.trim()) return
            sendText(draft.trim())
            setDraft('')
          }}
        >
          <input
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="也可以直接打字…"
            className="flex-1 rounded-lg bg-white/5 px-3 py-2 text-sm outline-none placeholder:text-white/30 focus:bg-white/10"
          />
        </form>
      </div>
    </div>
  )
}
