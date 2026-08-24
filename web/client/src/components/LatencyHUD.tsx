import { useEffect, useState } from 'react'
import type { VideoRendererStats } from '@/media/VideoRenderer'

/** 开发用延迟浮层。生产环境不渲染。 */
export function LatencyHUD({ get }: { get: () => VideoRendererStats | undefined }) {
  const [stats, setStats] = useState<VideoRendererStats>()

  useEffect(() => {
    const id = setInterval(() => setStats({ ...(get() ?? emptyStats) }), 500)
    return () => clearInterval(id)
  }, [get])

  if (!import.meta.env.DEV || !stats) return null

  return (
    <div className="pointer-events-none absolute right-3 top-3 rounded-lg bg-black/60 px-3 py-2 font-mono text-[11px] leading-relaxed text-white/70">
      <div>解码 {stats.decoded}</div>
      <div>渲染 {stats.rendered}</div>
      <div className={stats.dropped > 0 ? 'text-amber-400' : undefined}>
        丢帧 {stats.dropped}
      </div>
      <div>队列 {stats.queueDepth}</div>
      <div>
        漂移 {stats.lastDriftMs === null ? '—' : `${stats.lastDriftMs.toFixed(0)}ms`}
      </div>
    </div>
  )
}

const emptyStats: VideoRendererStats = {
  decoded: 0, rendered: 0, dropped: 0, queueDepth: 0, lastDriftMs: null,
}
