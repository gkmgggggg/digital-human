import { useDeferredValue, useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { AlertCircle, ChevronRight, Clock, MessageCircle, X } from 'lucide-react'
import {
  api, formatDate, type Conversation, type ConversationDetail,
  type ConversationTurnRecord, type Page, type RoundLatency,
} from '@/api'
import { Card, ErrorState, Loading, PageHeader, QueryState, SearchBox, Status } from '@/components/ui'

const STAGE_NAMES: Record<string, string> = {
  asr_final: 'ASR 确认等待', llm_first_delta: 'LLM 首字等待',
  first_segment_ready: '首句等待', tts_request_started: '合成启动等待',
  tts_first_pcm: 'TTS 首块等待', render_first_audio: '渲染首音频等待',
  render_first_video: '渲染首帧等待',
}
const ROUND_STATUS: Record<RoundLatency['status'], string> = {
  in_progress: '进行中', completed: '已完成', interrupted: '已打断', error: '错误', ended: '已结束',
}
const INPUT_NAMES: Record<RoundLatency['inputType'], string> = {
  voice: '语音输入', text: '文本输入', welcome: '欢迎语', unknown: '来源未采集',
}
const BASELINE_NAMES: Record<string, string> = {
  vad_end: '语音结束确认', input_received: '有效文本收到', welcome_started: '欢迎语启动',
}

export default function SessionsPage() {
  const [search, setSearch] = useState('')
  const deferredSearch = useDeferredValue(search)
  const [state, setState] = useState('')
  const [errorsOnly, setErrorsOnly] = useState(false)
  const [startedAfter, setStartedAfter] = useState('')
  const [startedBefore, setStartedBefore] = useState('')
  const [selected, setSelected] = useState('')
  const trigger = useRef<HTMLButtonElement | null>(null)
  const sessions = useQuery({
    queryKey: ['sessions', deferredSearch, state, errorsOnly, startedAfter, startedBefore],
    queryFn: () => {
      const params = new URLSearchParams({ search: deferredSearch, state, errorsOnly: String(errorsOnly) })
      if (startedAfter) params.set('startedAfter', new Date(startedAfter).toISOString())
      if (startedBefore) params.set('startedBefore', new Date(startedBefore).toISOString())
      return api<Page<Conversation>>(`/sessions?${params}`)
    },
    refetchInterval: 15_000,
  })
  return <>
    <PageHeader eyebrow="CONVERSATION LEDGER" title="会话记录" description="逐轮查看对话文本、首输出延迟、打断与错误；原始音视频从不落库。" />
    <Card className="toolbar session-toolbar">
      <SearchBox value={search} placeholder="搜索会话 ID" onChange={setSearch} />
      <select aria-label="会话状态" value={state} onChange={(e) => setState(e.target.value)}>
        <option value="">全部状态</option><option value="listening">聆听</option>
        <option value="thinking">思考</option><option value="speaking">播报</option>
        <option value="ended">已结束</option><option value="abandoned">异常结束</option>
      </select>
      <label className="date-filter"><span>起</span><input type="datetime-local" value={startedAfter} onChange={(e) => setStartedAfter(e.target.value)} /></label>
      <label className="date-filter"><span>止</span><input type="datetime-local" value={startedBefore} onChange={(e) => setStartedBefore(e.target.value)} /></label>
      <label className="checkbox"><input type="checkbox" checked={errorsOnly} onChange={(e) => setErrorsOnly(e.target.checked)} />只看错误</label>
    </Card>
    <Card className="table-card"><QueryState query={sessions} empty={{ title: '没有匹配的会话', description: '调整筛选条件，或完成一次新对话。' }}>{(data) => <div className="table-scroll">
      <table><thead><tr><th>会话</th><th>状态</th><th>资源快照</th><th>开始时间</th><th>错误</th><th /></tr></thead>
        <tbody>{data.items.map((item) => <tr key={item.id} onClick={(event) => { trigger.current = event.currentTarget.querySelector('button'); setSelected(item.id) }}>
          <td><button className="session-open" aria-label={`查看会话 ${item.id}`}><code>{item.id}</code></button></td>
          <td><Status value={item.state} /></td>
          <td><span className="resource-stack">{item.avatarId}<small>{item.voiceId} · {item.kbId}</small></span></td>
          <td>{formatDate(item.startedAt)}</td><td>{item.errorCount ? <span className="error-count"><AlertCircle />{item.errorCount}</span> : '—'}</td>
          <td><ChevronRight /></td>
        </tr>)}</tbody>
      </table>
    </div>}</QueryState></Card>
    {selected ? <SessionDetail key={selected} sessionId={selected} onClose={() => { setSelected(''); trigger.current?.focus() }} /> : null}
  </>
}

function SessionDetail({ sessionId, onClose }: { sessionId: string; onClose: () => void }) {
  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.defaultPrevented) onClose()
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [onClose])
  const detail = useQuery({
    queryKey: ['session', sessionId],
    queryFn: () => api<ConversationDetail>(`/sessions/${sessionId}`),
    refetchInterval: (query) => {
      const data = query.state.data
      return data && (data.endedAt || ['ended', 'abandoned'].includes(data.state)) ? false : 5_000
    },
  })
  return <aside className="detail-drawer" aria-label="会话详情">
    <div className="drawer-head"><div><p className="eyebrow">SESSION DETAIL</p><h2>{sessionId}</h2></div>
      <button autoFocus onClick={onClose} aria-label="关闭会话详情"><X /></button>
    </div>
    {detail.isPending ? <Loading /> : detail.isError ? <ErrorState error={detail.error} /> : <SessionContent detail={detail.data} />}
  </aside>
}

export function SessionContent({ detail }: { detail: ConversationDetail }) {
  const turnsById = new Map(detail.turns.map((turn) => [turn.id, turn]))
  const groupedIds = new Set(detail.rounds.flatMap((round) => round.turnIds))
  const ungrouped = detail.turns.filter((turn) => !groupedIds.has(turn.id))
  return <div className="drawer-content">
    <div className="detail-meta"><Status value={detail.state} /><span><Clock />{formatDate(detail.startedAt)}</span><span><MessageCircle />{detail.turns.length} 条文本</span></div>
    <h3>逐轮对话与延迟</h3>
    <p className="latency-caption">服务端观测的首输出等待，不代表浏览器实际播放。各阶段可能重叠，耗时不可相加。</p>
    <div className="conversation-rounds">
      {detail.rounds.map((round, index) => <section className="conversation-round" key={round.utteranceId} aria-label={`第 ${index + 1} 轮对话`}>
        <div className="round-heading"><h4>第 {index + 1} 轮 <small>{INPUT_NAMES[round.inputType]}</small></h4><span className={`round-state ${round.status}`}>{ROUND_STATUS[round.status]}</span></div>
        <div className="transcript">{round.turnIds.map((id) => {
          const turn = turnsById.get(id)
          return turn ? <Transcript key={id} turn={turn} /> : null
        })}</div>
        {!round.turnIds.length ? <p className="latency-caption">等待本轮对话文本</p> : null}
        <p className="round-baseline">{round.baseline ? `累计起点：${BASELINE_NAMES[round.baseline.event] ?? round.baseline.event}` : round.inputType === 'unknown' ? '累计起点未采集（旧记录不回填）' : '累计起点未采集'}</p>
        <table className="round-latency" aria-label={`第 ${index + 1} 轮延迟（毫秒）`}>
          <thead><tr><th scope="col">阶段</th><th scope="col">分段耗时</th><th scope="col">累计耗时</th></tr></thead>
          <tbody>{round.metrics.map((metric) => <tr key={metric.stage} className={metric.stage === 'asr_final' ? 'input-stage' : 'output-stage'}>
            <th scope="row">{STAGE_NAMES[metric.stage] ?? metric.stage}</th>
            <td>{metricValue(metric.durationMs, metric.state)}</td>
            <td>{metricValue(metric.cumulativeMs, round.baseline || metric.state === 'not_applicable' ? metric.state : 'not_collected')}</td>
          </tr>)}</tbody>
        </table>
      </section>)}
    </div>
    {ungrouped.length ? <><h3>未关联轮次的历史文本</h3><div className="transcript">{ungrouped.map((turn) => <Transcript key={turn.id} turn={turn} />)}</div><p className="latency-caption">未采集轮次关联或计时数据</p></> : null}
    {!detail.rounds.length && !detail.turns.length ? <p className="latency-caption">暂无对话记录</p> : null}
    <h3>阶段事件</h3>
    <div className="timeline">{detail.events.map((event) => <div key={event.id}><i /><span><b>{eventName(event.event)}</b><small>{formatDate(event.occurredAt)}{event.value ? ` · ${event.value}` : ''}</small></span></div>)}</div>
  </div>
}

function Transcript({ turn }: { turn: ConversationTurnRecord }) {
  return <div className={turn.role}><span>{turn.role === 'user' ? '用户' : '数字人'}</span><p>{turn.text}</p>{turn.interrupted ? <small>本轮回复被打断</small> : null}</div>
}

function metricValue(value: number | null, state: RoundLatency['metrics'][number]['state']) {
  if (value !== null) return <span className="latency-value">{value}<small> ms</small></span>
  return <span className="latency-unavailable">{state === 'not_applicable' ? '不适用' : state === 'pending' ? '等待中' : '未采集'}</span>
}

function eventName(value: string) {
  return ({
    input_received: '有效文本收到', input_final: '输入确认', vad_end: '语音结束确认',
    asr_final: 'ASR 最终文本', welcome_started: '欢迎语启动', llm_request_started: 'LLM 请求开始',
    llm_first_delta: 'LLM 首字', first_segment_ready: '首句就绪', tts_request_started: 'TTS 请求开始',
    tts_first_pcm: 'TTS 首音频', speaking_started: '合成启动', render_first_audio: '渲染首音频',
    render_first_video: '渲染首帧', playback_finished: '播放确认', reply_empty: '空回复结束',
    interrupted: '打断', error: '错误',
  } as Record<string, string>)[value] ?? value
}
