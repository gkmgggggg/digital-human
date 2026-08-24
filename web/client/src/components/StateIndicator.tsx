import { cn } from '@/lib/utils'
import type { SessionState } from '@dh/shared'

const LABEL: Record<SessionState, string> = {
  idle: '待机',
  listening: '聆听中',
  thinking: '思考中',
  speaking: '回答中',
}

const TONE: Record<SessionState, string> = {
  idle: 'bg-white/10 text-white/50',
  listening: 'bg-emerald-500/15 text-emerald-300',
  thinking: 'bg-amber-500/15 text-amber-300',
  speaking: 'bg-sky-500/15 text-sky-300',
}

export function StateIndicator({ state }: { state: SessionState }) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-2 rounded-full px-3 py-1 text-xs font-medium',
        TONE[state],
      )}
    >
      <span className="relative flex h-1.5 w-1.5">
        {state !== 'idle' && (
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-current opacity-60" />
        )}
        <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-current" />
      </span>
      {LABEL[state]}
    </span>
  )
}
