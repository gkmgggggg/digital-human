import { useCallback, useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Play, Square } from 'lucide-react'
import {
  AudioPlayer,
  SyncClock,
  VideoRenderer,
  type VideoRendererStats,
} from '@dh/shared/media'
import { api, type Page, type ResourceItem } from '@/api'
import { Button, Card, Notice, Status } from '@/components/ui'
import type { DebugEvent } from '@/sse'
import { MetricList } from './MetricList'
import { DebugEmpty, PanelCard, RunBadge, runPhase } from './PanelCard'
import { base64ToBytes } from './pcm'
import { useDebugRun } from './useDebugRun'

interface RenderState {
  meta: any
  counters: any
}

const INITIAL: RenderState = { meta: null, counters: null }

const SPECS = [
  { key: 'render.session_ready', label: '建流握手' },
  { key: 'tts.first_chunk', label: 'TTS 首包' },
  { key: 'render.first_config', label: '解码器配置' },
  { key: 'render.first_video', label: '首帧画面', hint: '端到端关键指标' },
  { key: 'render.first_audio', label: '首个音频帧' },
  { key: 'render.speech_ended', label: '渲染结束' },
  { key: 'render.total', label: '总时长' },
]

function reduce(state: RenderState, event: DebugEvent): RenderState {
  switch (event.event) {
    case 'meta':
      return { ...state, meta: event.data }
    case 'counters':
      return { ...state, counters: event.data }
    default:
      return state
  }
}

export function RenderPanel() {
  const [avatarId, setAvatarId] = useState('')
  const [source, setSource] = useState<'tts' | 'silence'>('tts')
  const [text, setText] = useState('你好，我是数字人。')
  const [voiceId, setVoiceId] = useState('')
  const [silenceSeconds, setSilenceSeconds] = useState('3')
  const [stats, setStats] = useState<VideoRendererStats | null>(null)
  const [decodeError, setDecodeError] = useState<string | null>(null)

  const canvas = useRef<HTMLCanvasElement | null>(null)
  const media = useRef<{
    ctx: AudioContext
    clock: SyncClock
    player: AudioPlayer
    renderer: VideoRenderer
  } | null>(null)
  const statsTimer = useRef<number | null>(null)

  const avatars = useQuery({
    queryKey: ['debug-avatars'],
    queryFn: () => api<Page<ResourceItem>>('/avatars?pageSize=100'),
    select: (page) =>
      page.items.filter((item) => item.enabled && item.processingStatus === 'ready'),
  })
  const voices = useQuery({
    queryKey: ['debug-voices'],
    queryFn: () => api<Page<ResourceItem>>('/voices?pageSize=100'),
    select: (page) =>
      page.items.filter((item) => item.enabled && item.processingStatus === 'ready'),
  })

  const teardown = useCallback(() => {
    if (statsTimer.current !== null) {
      window.clearInterval(statsTimer.current)
      statsTimer.current = null
    }
    const current = media.current
    media.current = null
    if (!current) return
    current.player.stopAll()
    current.renderer.close()
    current.clock.resetAll()
    void current.ctx.close()
  }, [])

  useEffect(() => () => teardown(), [teardown])

  // 帧必须在这里消费而不是在 reducer 里：reducer 会被 React 重放，
  // 重复入队会造成重音，重复喂解码器还会打乱帧序。
  const onEvent = useCallback((event: DebugEvent) => {
    if (event.event !== 'render.frame') return
    const current = media.current
    if (!current) return
    const bytes = base64ToBytes(event.data.b64)
    if (event.data.kind === 'audio') {
      // 首块会建立音频锚点，视频同步全靠它，不能跳过。
      current.player.enqueue(bytes, event.data.ptsUs)
    } else if (event.data.kind === 'config') {
      current.renderer.configure(bytes)
    } else {
      // 关键帧门禁在 VideoRenderer 内部，这里不需要自己判。
      current.renderer.decode(bytes, event.data.ptsUs, event.data.kind === 'key')
    }
  }, [])

  const { state, metrics, error, running, run, stop } = useDebugRun(reduce, INITIAL, onEvent)

  const submit = () => {
    if (!canvas.current) return
    teardown()
    setDecodeError(null)
    setStats(null)
    // 全部在用户手势内创建：AudioContext 否则会被自动播放策略挂起。
    const ctx = new AudioContext()
    void ctx.resume()
    const clock = new SyncClock(ctx)
    const player = new AudioPlayer(ctx, clock, { sampleRate: 24000 })
    const renderer = new VideoRenderer(canvas.current, clock, (err) =>
      setDecodeError(err.message),
    )
    media.current = { ctx, clock, player, renderer }
    statsTimer.current = window.setInterval(() => setStats({ ...renderer.stats }), 500)

    const body: Record<string, unknown> = { avatarId, source }
    if (source === 'tts') {
      body.text = text
      body.voiceId = voiceId
    } else {
      body.silenceSeconds = Number(silenceSeconds)
    }
    void run('/debug/render', JSON.stringify(body))
  }

  const halt = () => {
    stop()
    teardown()
  }

  if (!VideoRenderer.isSupported) {
    return (
      <Card className="debug-panel">
        <Notice>
          当前浏览器不支持 WebCodecs，无法播放渲染画面。请使用 Chrome / Edge 94 及以上版本。
        </Notice>
      </Card>
    )
  }

  const ready = avatarId && (source === 'silence' || (text.trim() && voiceId))

  const phase = runPhase(running, error ?? decodeError, Boolean(stats))

  return (
    <div className="debug-grid">
      <PanelCard
        eyebrow="RENDER PROBE"
        title="数字人渲染单测"
        caption="TTS 驱动测端到端首帧延迟；静音驱动只喂零音频，把渲染器从 TTS 依赖里隔离出来做纯 GPU 探针。"
      >
        <div className="debug-form">
          <label>
            形象
            <select value={avatarId} onChange={(e) => setAvatarId(e.target.value)}>
              <option value="">请选择形象</option>
              {(avatars.data ?? []).map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name} · {item.renderBackend ?? 'musetalk'}
                </option>
              ))}
            </select>
          </label>
          <label>
            驱动方式
            <select value={source} onChange={(e) => setSource(e.target.value as 'tts' | 'silence')}>
              <option value="tts">TTS 驱动（端到端）</option>
              <option value="silence">静音驱动（纯渲染）</option>
            </select>
          </label>
          {source === 'tts' ? (
            <>
              <label>
                驱动文本
                <textarea rows={2} value={text} onChange={(e) => setText(e.target.value)} />
              </label>
              <label>
                音色
                <select value={voiceId} onChange={(e) => setVoiceId(e.target.value)}>
                  <option value="">请选择音色</option>
                  {(voices.data ?? []).map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name} · {item.id}
                    </option>
                  ))}
                </select>
              </label>
            </>
          ) : (
            <label>
              静音时长（秒）
              <input
                type="number"
                min={0.5}
                max={15}
                step={0.5}
                value={silenceSeconds}
                onChange={(e) => setSilenceSeconds(e.target.value)}
              />
            </label>
          )}
          <div className="debug-actions">
            <Button onClick={submit} disabled={running || !ready}>
              <Play />
              开始渲染
            </Button>
            {running ? (
              <Button variant="secondary" onClick={halt}>
                <Square />
                停止
              </Button>
            ) : null}
          </div>
          {error ? <div className="login-error">{error.message}</div> : null}
          {decodeError ? <div className="login-error">解码失败：{decodeError}</div> : null}
        </div>
      </PanelCard>

      <PanelCard
        eyebrow="PLAYBACK"
        title="画面与指标"
        aside={
          <div className="debug-badges">
            {state.meta ? <Status value={state.meta.params.renderBackend} /> : null}
            <RunBadge phase={phase} />
          </div>
        }
      >
        <div className={`debug-stage${stats ? '' : ' is-idle'}`}>
          <canvas ref={canvas} />
        </div>
        {state.meta && state.meta.params.liveSessions > 0 ? (
          <p className="debug-warning">
            当前有 {state.meta.params.liveSessions} 个真实会话在运行，首帧延迟会被 GPU 争抢影响。
          </p>
        ) : null}
        <MetricList specs={SPECS} metrics={metrics} />
        {stats ? (
          <div className="settings-list debug-meta">
            <div>
              <span>已解码 / 已渲染 / 已丢弃</span>
              <code>
                {stats.decoded} / {stats.rendered} / {stats.dropped}
              </code>
            </div>
            <div>
              <span>队列深度</span>
              <code>{stats.queueDepth}</code>
            </div>
            <div>
              <span>音画漂移</span>
              <code>{stats.lastDriftMs === null ? '—' : `${stats.lastDriftMs.toFixed(1)} ms`}</code>
            </div>
          </div>
        ) : (
          <DebugEmpty label="尚未渲染" hint="开始后这里显示解码、队列深度与音画漂移" />
        )}
        {state.counters ? (
          <p className="debug-summary">
            关键帧 {state.counters.keyFrames} · 非关键帧 {state.counters.deltaFrames} · 音频帧{' '}
            {state.counters.audioFrames} · 实测 {state.counters.measuredFps ?? '—'} fps
            {state.counters.truncated ? ' · 已达时长上限截断' : ''}
          </p>
        ) : null}
      </PanelCard>
    </div>
  )
}
