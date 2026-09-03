import { useCallback, useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Download, Play, Square } from 'lucide-react'
import { AudioPlayer, SyncClock } from '@dh/shared/media'
import { api, type Page, type ResourceItem } from '@/api'
import { Button } from '@/components/ui'
import type { DebugEvent } from '@/sse'
import { MetricList } from './MetricList'
import { DebugEmpty, PanelCard, RunBadge, runPhase } from './PanelCard'
import { base64ToBytes, pcmToWavBlob } from './pcm'
import { useDebugRun } from './useDebugRun'

interface TtsState {
  meta: any
  counters: any
}

const INITIAL: TtsState = { meta: null, counters: null }

const SPECS = [
  { key: 'tts.first_chunk', label: '首包', hint: '决定开口快慢' },
  { key: 'tts.total', label: '总时长' },
]

function reduce(state: TtsState, event: DebugEvent): TtsState {
  switch (event.event) {
    case 'meta':
      return { ...state, meta: event.data }
    case 'counters':
      return { ...state, counters: event.data }
    default:
      return state
  }
}

export function TtsPanel() {
  const [text, setText] = useState('你好，我是数字人。')
  const [voiceId, setVoiceId] = useState('')
  const [downloadUrl, setDownloadUrl] = useState<string | null>(null)
  const audio = useRef<{ ctx: AudioContext; player: AudioPlayer } | null>(null)
  const chunks = useRef<Uint8Array[]>([])
  const rate = useRef(24000)

  const voices = useQuery({
    queryKey: ['debug-voices'],
    queryFn: () => api<Page<ResourceItem>>('/voices?pageSize=100'),
    select: (page) =>
      page.items.filter((item) => item.enabled && item.processingStatus === 'ready'),
  })

  const teardown = useCallback(() => {
    audio.current?.player.stopAll()
    void audio.current?.ctx.close()
    audio.current = null
  }, [])

  useEffect(() => () => teardown(), [teardown])
  useEffect(() => {
    if (!downloadUrl) return
    return () => URL.revokeObjectURL(downloadUrl)
  }, [downloadUrl])

  // 音频必须在这里入队而不是在 reducer 里：reducer 会被 React 重放，
  // 同一包排两次听起来就是重音。
  const onEvent = useCallback((event: DebugEvent) => {
    if (event.event === 'meta') {
      rate.current = event.data.params.sampleRate
      return
    }
    if (event.event !== 'tts.audio') return
    const bytes = base64ToBytes(event.data.b64)
    chunks.current.push(bytes)
    // 用的就是对话客户端那套播放器，听到的即用户听到的。
    audio.current?.player.enqueue(bytes, event.data.ptsUs)
  }, [])

  const { state, metrics, error, running, run, stop } = useDebugRun(reduce, INITIAL, onEvent)

  const submit = () => {
    teardown()
    setDownloadUrl(null)
    chunks.current = []
    // AudioContext 必须在用户手势内创建，否则会被自动播放策略挂起。
    const ctx = new AudioContext()
    void ctx.resume()
    const clock = new SyncClock(ctx)
    audio.current = { ctx, player: new AudioPlayer(ctx, clock, { sampleRate: 24000 }) }
    void run('/debug/tts', JSON.stringify({ text, voiceId }))
  }

  const buildDownload = () => {
    let total = 0
    for (const chunk of chunks.current) total += chunk.length
    const merged = new Uint8Array(new ArrayBuffer(total))
    let offset = 0
    for (const chunk of chunks.current) {
      merged.set(chunk, offset)
      offset += chunk.length
    }
    setDownloadUrl(URL.createObjectURL(pcmToWavBlob(merged, rate.current)))
  }

  const phase = runPhase(running, error, Boolean(state.counters))

  return (
    <div className="debug-grid">
      <PanelCard
        eyebrow="TTS PROBE"
        title="语音合成单测"
        caption="合成 24kHz PCM 并即时播放，用的是对话客户端同一套播放器与同步时钟。"
      >
        <div className="debug-form">
          <label>
            合成文本
            <textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} />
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
          <div className="debug-actions">
            <Button onClick={submit} disabled={running || !text.trim() || !voiceId}>
              <Play />
              合成并播放
            </Button>
            {running ? (
              <Button variant="secondary" onClick={stop}>
                <Square />
                停止
              </Button>
            ) : null}
            {!running && chunks.current.length > 0 && !downloadUrl ? (
              <Button variant="secondary" onClick={buildDownload}>
                <Download />
                生成 WAV
              </Button>
            ) : null}
            {downloadUrl ? (
              <a className="button button-secondary" href={downloadUrl} download="tts-probe.wav">
                <Download />
                下载 WAV
              </a>
            ) : null}
          </div>
          {error ? <div className="login-error">{error.message}</div> : null}
        </div>
      </PanelCard>

      <PanelCard eyebrow="RESULT" title="指标" aside={<RunBadge phase={phase} />}>
        <MetricList specs={SPECS} metrics={metrics} />
        {state.counters ? (
          <div className="settings-list debug-meta">
            <div>
              <span>音频时长</span>
              <code>{state.counters.audioMs} ms</code>
            </div>
            <div>
              <span>字节数</span>
              <code>{state.counters.bytes}</code>
            </div>
            <div>
              <span>实时率 RTF</span>
              <code>{state.counters.rtf ?? '—'}</code>
            </div>
          </div>
        ) : (
          <DebugEmpty
            label={running ? '正在合成，音频会边收边播' : '尚未合成'}
            hint="合成结束后可导出 WAV 复核音质"
          />
        )}
      </PanelCard>
    </div>
  )
}
