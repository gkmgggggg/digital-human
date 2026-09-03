import { useCallback, useEffect, useRef, useState } from 'react'
import { Mic, Square, Upload } from 'lucide-react'
import { AudioCapture } from '@dh/shared/media'
import { Button } from '@/components/ui'
import type { DebugEvent } from '@/sse'
import { MetricList } from './MetricList'
import { DebugEmpty, PanelCard, RunBadge, runPhase } from './PanelCard'
import { concatFrames, fileToPcm16k } from './pcm'
import { useDebugRun } from './useDebugRun'

interface AsrEvent {
  type: string
  text: string
  atMs: number
}

interface AsrState {
  meta: any
  events: AsrEvent[]
  counters: any
}

const INITIAL: AsrState = { meta: null, events: [], counters: null }

const SPECS = [
  { key: 'asr.first_event', label: '首个事件' },
  { key: 'asr.vad_start', label: 'VAD 起点', hint: '判定说话开始' },
  { key: 'asr.first_partial', label: '首个中间结果' },
  { key: 'asr.first_final', label: '首个最终结果' },
  { key: 'asr.total', label: '总时长' },
]

function reduce(state: AsrState, event: DebugEvent): AsrState {
  switch (event.event) {
    case 'meta':
      return { ...state, meta: event.data }
    case 'asr.event':
      return { ...state, events: [...state.events, event.data] }
    case 'counters':
      return { ...state, counters: event.data }
    default:
      return state
  }
}

export function AsrPanel() {
  const [realtime, setRealtime] = useState(true)
  const [prepError, setPrepError] = useState<string | null>(null)
  const [recording, setRecording] = useState(false)
  const [level, setLevel] = useState(0)
  const capture = useRef<AudioCapture | null>(null)
  const recorded = useRef<Int16Array[]>([])
  const { state, metrics, error, running, run, stop } = useDebugRun(reduce, INITIAL)

  // 组件卸载时若还在录音，麦克风轨要停掉，否则浏览器会一直显示录音中。
  useEffect(() => () => void capture.current?.stop(), [])

  const submit = useCallback(
    (pcm: Int16Array) => {
      const form = new FormData()
      // 两条输入路径在这里汇合：产物都是 16kHz 单声道 s16le。
      form.append(
        'file',
        new Blob([pcm.buffer as ArrayBuffer], { type: 'application/octet-stream' }),
        'probe.pcm',
      )
      form.append('sampleRate', '16000')
      form.append('frameMs', '20')
      form.append('realtime', String(realtime))
      void run('/debug/asr', form)
    },
    [realtime, run],
  )

  const onFile = async (file: File | undefined) => {
    if (!file) return
    setPrepError(null)
    try {
      submit(await fileToPcm16k(file))
    } catch (err) {
      setPrepError((err as Error).message)
    }
  }

  const toggleRecording = async () => {
    if (recording) {
      await capture.current?.stop()
      capture.current = null
      setRecording(false)
      setLevel(0)
      const pcm = concatFrames(recorded.current)
      recorded.current = []
      if (pcm.length === 0) setPrepError('没有录到音频。')
      else submit(pcm)
      return
    }
    setPrepError(null)
    recorded.current = []
    // 复用生产采集器：回声消除与降采样策略与线上完全一致。
    const instance = new AudioCapture({
      targetSampleRate: 16000,
      frameMs: 20,
      // onFrame 收到的是转移过来的缓冲，必须留副本。
      onFrame: (pcm) => recorded.current.push(pcm.slice()),
      onLevel: setLevel,
    })
    try {
      await instance.start()
      capture.current = instance
      setRecording(true)
    } catch (err) {
      setPrepError((err as Error).message)
    }
  }

  const phase = runPhase(running, error, state.events.length > 0)

  return (
    <div className="debug-grid">
      <PanelCard
        eyebrow="ASR PROBE"
        title="语音识别单测"
        caption="上传音频或直接录音，按 20ms 分帧推送给识别服务，观察 VAD 端点与中间结果。"
      >
        <div className="debug-form">
          <label className="file-field">
            <span>
              <Upload />
              选择音频文件
            </span>
            <small>支持 wav / mp3 / m4a / ogg，会统一转成 16kHz 单声道</small>
            <input
              type="file"
              accept="audio/*"
              disabled={running || recording}
              onChange={(e) => void onFile(e.target.files?.[0])}
            />
          </label>

          <div className="debug-actions">
            <Button
              variant={recording ? 'danger' : 'secondary'}
              onClick={() => void toggleRecording()}
              disabled={running || !AudioCapture.isSupported}
            >
              <Mic />
              {recording ? '停止录音并识别' : '录音'}
            </Button>
            {running ? (
              <Button variant="secondary" onClick={stop}>
                <Square />
                停止
              </Button>
            ) : null}
          </div>
          {recording ? (
            <div className="debug-level">
              <i style={{ width: `${Math.min(100, level * 300)}%` }} />
            </div>
          ) : null}
          {!AudioCapture.isSupported ? (
            <p className="debug-hint">当前环境不支持麦克风采集：需通过 https 或 localhost 访问。</p>
          ) : null}

          <label className="checkbox-field">
            <input
              type="checkbox"
              checked={realtime}
              disabled={running}
              onChange={(e) => setRealtime(e.target.checked)}
            />
            <span>
              按真实节奏推送
              <small>关闭后只测吞吐，延迟指标不可与线上比较</small>
            </span>
          </label>

          {prepError ? <div className="login-error">{prepError}</div> : null}
          {error ? <div className="login-error">{error.message}</div> : null}
        </div>
      </PanelCard>

      <PanelCard eyebrow="RESULT" title="识别时间线" aside={<RunBadge phase={phase} />}>
        <MetricList specs={SPECS} metrics={metrics} />
        {state.events.length === 0 ? (
          <DebugEmpty
            label={running ? '正在等待识别事件' : '尚无识别事件'}
            hint="中间结果与最终结果会按到达顺序追加在这里"
          />
        ) : (
          <div className="debug-timeline">
            {state.events.map((event, index) => (
              <div key={index} className={event.type === 'final' ? 'is-final' : ''}>
                <span
                  className={`status status-${event.type === 'final' ? 'success' : 'neutral'}`}
                >
                  <span />
                  {event.type === 'final' ? '最终' : '中间'}
                </span>
                <b>{event.text || event.type}</b>
                <small>{event.atMs.toFixed(0)} ms</small>
              </div>
            ))}
          </div>
        )}
        {state.counters ? (
          <p className="debug-summary">
            最终文本：{state.counters.finalText || '（空）'} · 音频 {state.counters.audioDurationMs}{' '}
            ms · RTF {state.counters.rtf ?? '—'}
          </p>
        ) : null}
      </PanelCard>
    </div>
  )
}
