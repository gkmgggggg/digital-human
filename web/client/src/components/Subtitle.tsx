interface Props {
  partial: string
  reply: string
}

export function Subtitle({ partial, reply }: Props) {
  if (!partial && !reply) return null
  return (
    <div className="space-y-2 text-sm">
      {partial && (
        <p className="text-white/50">
          <span className="mr-2 text-xs text-white/30">你</span>
          {partial}
        </p>
      )}
      {reply && (
        <p className="leading-relaxed text-white/90">
          <span className="mr-2 text-xs text-white/30">数字人</span>
          {reply}
        </p>
      )}
    </div>
  )
}
