import { Mic, MicOff } from 'lucide-react'
import { cn } from '@/lib/utils'

interface Props {
  active: boolean
  level: number
  onClick: () => void
}

export function MicButton({ active, level, onClick }: Props) {
  // rms 通常远小于 1，放大后再截断，视觉上才有反馈
  const scale = 1 + Math.min(level * 6, 0.6)
  return (
    <button
      onClick={onClick}
      className={cn(
        'relative grid h-16 w-16 place-items-center rounded-full transition-colors',
        active ? 'bg-emerald-500 text-white' : 'bg-white/10 text-white/70 hover:bg-white/20',
      )}
      aria-label={active ? '结束对话' : '开始对话'}
    >
      {active && (
        <span
          className="absolute inset-0 rounded-full bg-emerald-400/30 transition-transform duration-75"
          style={{ transform: `scale(${scale})` }}
        />
      )}
      <span className="relative">{active ? <Mic size={24} /> : <MicOff size={24} />}</span>
    </button>
  )
}
