import { useQuery } from '@tanstack/react-query'
import { Activity, AlertTriangle, Box, Clock3, Radio, Route, UsersRound } from 'lucide-react'
import { api } from '@/api'
import { Card, ErrorState, Loading, PageHeader, Status } from '@/components/ui'

interface Overview { activeSessions: number; sessions24h: number; errors24h: number; blockedJobs: number; resources: Record<string, number>; latency: { stage: string; p50Ms: number; p95Ms: number; samples: number }[] }
interface ServiceList { items: { name: string; status: string; latencyMs: number; detail: string | null }[] }

export default function DashboardPage() {
  const overview = useQuery({ queryKey: ['overview'], queryFn: () => api<Overview>('/overview'), refetchInterval: 15_000 })
  const services = useQuery({ queryKey: ['services'], queryFn: () => api<ServiceList>('/services'), refetchInterval: 30_000 })
  if (overview.isPending) return <Loading />
  if (overview.isError) return <ErrorState error={overview.error} />
  const data = overview.data
  return <>
    <PageHeader eyebrow="CONTROL ROOM / 01" title="运行总览" description="在一个视图中读取实时链路健康度、会话活动与资源准备状态。" />
    <div className="metric-grid">
      <Metric icon={<Radio />} label="当前会话" value={data.activeSessions} note="实时连接" tone="teal" />
      <Metric icon={<UsersRound />} label="近 24 小时" value={data.sessions24h} note="创建会话" />
      <Metric icon={<AlertTriangle />} label="链路错误" value={data.errors24h} note="近 24 小时" tone={data.errors24h ? 'red' : 'neutral'} />
      <Metric icon={<Box />} label="阻塞任务" value={data.blockedJobs} note="等待处理器" tone={data.blockedJobs ? 'amber' : 'neutral'} />
    </div>
    <div className="dashboard-grid">
      <Card className="service-card">
        <div className="card-head"><div><p className="eyebrow">SERVICE FABRIC</p><h2>推理服务矩阵</h2></div><Activity /></div>
        {services.isPending ? <Loading label="探测服务" /> : services.isError ? <ErrorState error={services.error} /> : <div className="service-list">{services.data.items.map((item) => <div key={item.name}><div><strong>{item.name}</strong><small>{item.detail ?? '服务响应正常'}</small></div><span className="latency-number">{item.latencyMs}ms</span><Status value={item.status} /></div>)}</div>}
      </Card>
      <Card className="resource-orbit">
        <div className="card-head"><div><p className="eyebrow">RESOURCE INVENTORY</p><h2>资源仓概况</h2></div><Route /></div>
        <div className="orbit-visual"><div className="orbit-center"><b>{Object.values(data.resources).reduce((sum, value) => sum + value, 0)}</b><span>总资源</span></div><div className="orbit-ring one"/><div className="orbit-ring two"/></div>
        <div className="resource-legend"><span><i className="avatar-tone"/>形象 <b>{data.resources.avatar ?? 0}</b></span><span><i className="voice-tone"/>音色 <b>{data.resources.voice ?? 0}</b></span><span><i className="kb-tone"/>知识库 <b>{data.resources.knowledge ?? 0}</b></span></div>
      </Card>
      <Card className="latency-card">
        <div className="card-head"><div><p className="eyebrow">SERVER TIMELINE</p><h2>服务端阶段耗时</h2></div><Clock3 /></div>
        <p className="card-caption">基于 app 单调时钟，自输入确认起算；仅统计有效打点，不等同于浏览器端到端延迟。</p>
        {data.latency.length ? <div className="latency-bars">{data.latency.map((item) => <div key={item.stage}><span>{stageName(item.stage)}</span><div><i style={{ width: `${Math.min(100, item.p95Ms / 20)}%` }}/></div><b>{item.p50Ms}<small> / {item.p95Ms} ms</small></b></div>)}</div> : <div className="compact-empty">等待首批完整会话样本</div>}
      </Card>
    </div>
  </>
}

function Metric({ icon, label, value, note, tone = 'neutral' }: { icon: React.ReactNode; label: string; value: number; note: string; tone?: string }) { return <Card className={`metric metric-${tone}`}><div className="metric-icon">{icon}</div><span>{label}</span><strong>{String(value).padStart(2, '0')}</strong><small>{note}</small></Card> }
function stageName(value: string) { return ({ llm_first_delta: 'LLM 首字', tts_first_pcm: 'TTS 首音频', speaking_started: '合成启动', playback_finished: '播放确认' } as Record<string, string>)[value] ?? value }
