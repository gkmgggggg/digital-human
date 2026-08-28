import { useDeferredValue, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { AlertCircle, ChevronRight, Clock, MessageCircle, Search, X } from 'lucide-react'
import { api, formatDate, type Conversation, type Page } from '@/api'
import { Button, Card, EmptyState, ErrorState, Loading, PageHeader, Status } from '@/components/ui'

interface Detail extends Conversation { turns: { id: number; utteranceId: string | null; role: string; text: string; interrupted: boolean; createdAt: string }[]; events: { id: number; utteranceId: string | null; event: string; value: string | null; occurredAt: string }[] }

export default function SessionsPage() {
  const [search, setSearch] = useState('')
  const deferredSearch = useDeferredValue(search)
  const [state, setState] = useState('')
  const [errorsOnly, setErrorsOnly] = useState(false)
  const [startedAfter, setStartedAfter] = useState('')
  const [startedBefore, setStartedBefore] = useState('')
  const [selected, setSelected] = useState('')
  const sessions = useQuery({ queryKey: ['sessions', deferredSearch, state, errorsOnly, startedAfter, startedBefore], queryFn: () => { const params = new URLSearchParams({ search: deferredSearch, state, errorsOnly: String(errorsOnly) }); if (startedAfter) params.set('startedAfter', new Date(startedAfter).toISOString()); if (startedBefore) params.set('startedBefore', new Date(startedBefore).toISOString()); return api<Page<Conversation>>(`/sessions?${params}`) }, refetchInterval: 15_000 })
  const detail = useQuery({ queryKey: ['session', selected], queryFn: () => api<Detail>(`/sessions/${selected}`), enabled: Boolean(selected) })
  return <>
    <PageHeader eyebrow="CONVERSATION LEDGER" title="会话记录" description="查询对话文本、打断、错误与 app 时钟域阶段事件；原始音视频从不落库。" />
    <Card className="toolbar session-toolbar"><label className="search-box"><Search /><input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="搜索会话 ID" /></label><select value={state} onChange={(e) => setState(e.target.value)}><option value="">全部状态</option><option value="listening">聆听</option><option value="thinking">思考</option><option value="speaking">播报</option><option value="ended">已结束</option><option value="abandoned">异常结束</option></select><label className="date-filter"><span>起</span><input type="datetime-local" value={startedAfter} onChange={(e) => setStartedAfter(e.target.value)} /></label><label className="date-filter"><span>止</span><input type="datetime-local" value={startedBefore} onChange={(e) => setStartedBefore(e.target.value)} /></label><label className="checkbox"><input type="checkbox" checked={errorsOnly} onChange={(e) => setErrorsOnly(e.target.checked)} />只看错误</label></Card>
    <Card className="table-card">{sessions.isPending ? <Loading /> : sessions.isError ? <ErrorState error={sessions.error} /> : sessions.data.items.length === 0 ? <EmptyState title="没有匹配的会话" description="调整筛选条件，或完成一次新对话。" /> : <div className="table-scroll"><table><thead><tr><th>会话</th><th>状态</th><th>资源快照</th><th>开始时间</th><th>错误</th><th /></tr></thead><tbody>{sessions.data.items.map((item) => <tr key={item.id} onClick={() => setSelected(item.id)}><td><code>{item.id}</code></td><td><Status value={item.state} /></td><td><span className="resource-stack">{item.avatarId}<small>{item.voiceId} · {item.kbId}</small></span></td><td>{formatDate(item.startedAt)}</td><td>{item.errorCount ? <span className="error-count"><AlertCircle />{item.errorCount}</span> : '—'}</td><td><ChevronRight /></td></tr>)}</tbody></table></div>}</Card>
    {selected ? <aside className="detail-drawer"><div className="drawer-head"><div><p className="eyebrow">SESSION DETAIL</p><h2>{selected}</h2></div><button onClick={() => setSelected('')} aria-label="关闭"><X /></button></div>{detail.isPending ? <Loading /> : detail.isError ? <ErrorState error={detail.error} /> : <div className="drawer-content"><div className="detail-meta"><Status value={detail.data.state} /><span><Clock />{formatDate(detail.data.startedAt)}</span><span><MessageCircle />{detail.data.turns.length} 条文本</span></div><h3>对话文本</h3><div className="transcript">{detail.data.turns.map((turn) => <div key={turn.id} className={turn.role}><span>{turn.role === 'user' ? '用户' : '数字人'}</span><p>{turn.text}</p>{turn.interrupted ? <small>在播放中被打断</small> : null}</div>)}</div><h3>阶段事件</h3><div className="timeline">{detail.data.events.map((event) => <div key={event.id}><i /><span><b>{eventName(event.event)}</b><small>{formatDate(event.occurredAt)}{event.value ? ` · ${event.value}` : ''}</small></span></div>)}</div></div>}</aside> : null}
  </>
}

function eventName(value: string) { return ({ input_final: '输入确认', llm_first_delta: 'LLM 首 token', tts_first_pcm: 'TTS 首音频', speaking_started: '开始发声', playback_finished: '播放确认', interrupted: '打断', error: '错误' } as Record<string, string>)[value] ?? value }
