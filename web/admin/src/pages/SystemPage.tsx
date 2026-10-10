import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Database, FileClock, KeyRound, Save, Settings2, ShieldCheck, Workflow } from 'lucide-react'
import { api, formatDate, type Page, type ResourceItem } from '@/api'
import { Button, Card, ErrorState, Loading, PageHeader, Select, Status, type SelectOption } from '@/components/ui'

interface SettingsData { runtime: Record<string, string | number | boolean>; retention: { sessionsDays: number; auditDays: number }; authConfigured: boolean }
interface Job { id: string; resourceId: string; kind: string; status: string; code: string | null; message: string; createdAt: string }
interface Audit { id: number; username: string; action: string; objectType: string; objectId: string | null; result: string; requestId: string; createdAt: string }
interface Defaults { avatarId: string; voiceId: string; kbId: string }

export default function SystemPage() {
  const [tab, setTab] = useState<'settings' | 'jobs' | 'audit'>('settings')
  return <>
    <PageHeader eyebrow="SYSTEM GOVERNANCE" title="系统与审计" description="读取安全运行参数、管理默认资源，并追踪每一次控制面变更。" />
    <div className="tabs"><button className={tab === 'settings' ? 'active' : ''} onClick={() => setTab('settings')}><Settings2 />运行设置</button><button className={tab === 'jobs' ? 'active' : ''} onClick={() => setTab('jobs')}><Workflow />处理任务</button><button className={tab === 'audit' ? 'active' : ''} onClick={() => setTab('audit')}><FileClock />审计日志</button></div>
    {tab === 'settings' ? <SettingsPanel /> : tab === 'jobs' ? <JobsPanel /> : <AuditPanel />}
  </>
}

function SettingsPanel() {
  const settings = useQuery({ queryKey: ['settings'], queryFn: () => api<SettingsData>('/settings') })
  const defaults = useQuery({ queryKey: ['defaults'], queryFn: () => api<Defaults>('/defaults') })
  const resources = useQuery({ queryKey: ['all-ready-resources'], queryFn: async () => { const [avatars, voices, knowledge] = await Promise.all([api<Page<ResourceItem>>('/avatars?pageSize=100'), api<Page<ResourceItem>>('/voices?pageSize=100'), api<Page<ResourceItem>>('/knowledge-bases?pageSize=100')]); return { avatars: avatars.items, voices: voices.items, knowledge: knowledge.items } } })
  const queryClient = useQueryClient()
  const [draft, setDraft] = useState<Defaults | null>(null)
  const save = useMutation({ mutationFn: (body: Defaults) => api('/defaults', { method: 'PUT', body: JSON.stringify(body) }), onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['defaults'] }); setDraft(null) } })
  if (settings.isPending || defaults.isPending || resources.isPending) return <Loading />
  if (settings.isError || defaults.isError || resources.isError) return <ErrorState error={settings.error ?? defaults.error ?? resources.error} />
  const value = draft ?? defaults.data
  return <div className="system-grid"><Card><div className="card-head"><div><p className="eyebrow">DEFAULT BINDINGS</p><h2>新会话默认资源</h2></div><Database /></div><p className="card-caption">只允许选择启用且已就绪的资源；修改不会影响进行中的会话。</p><div className="setting-form"><ResourceSelect label="默认形象" value={value.avatarId} items={resources.data.avatars} onChange={(avatarId) => setDraft({ ...value, avatarId })} /><ResourceSelect label="默认音色" value={value.voiceId} items={resources.data.voices} onChange={(voiceId) => setDraft({ ...value, voiceId })} /><ResourceSelect label="默认知识库" value={value.kbId} items={resources.data.knowledge} onChange={(kbId) => setDraft({ ...value, kbId })} /><Button disabled={!draft || save.isPending} onClick={() => draft && save.mutate(draft)}><Save />保存默认绑定</Button>{save.isError ? <div className="login-error">{save.error.message}</div> : null}</div></Card><Card><div className="card-head"><div><p className="eyebrow">READ-ONLY RUNTIME</p><h2>实时链路参数</h2></div><KeyRound /></div><div className="settings-list">{Object.entries(settings.data.runtime).map(([key, runtimeValue]) => <div key={key}><span>{humanSetting(key)}</span><code>{String(runtimeValue)}</code></div>)}</div><div className="retention-card"><ShieldCheck /><div><b>数据最小化策略</b><span>会话文本 {settings.data.retention.sessionsDays} 天 · 审计 {settings.data.retention.auditDays} 天 · 原始媒体不落库</span></div></div></Card></div>
}

function ResourceSelect({ label, value, items, onChange }: { label: string; value: string; items: ResourceItem[]; onChange: (value: string) => void }) {
  const readyItems = items.filter((item) => item.enabled && item.processingStatus === 'ready')
  const options: SelectOption<string>[] = readyItems.map((item) => ({
    value: item.id,
    label: item.name,
    description: item.id,
  }))
  if (value && !readyItems.some((item) => item.id === value)) {
    const current = items.find((item) => item.id === value)
    options.unshift({
      value,
      label: current?.name ?? value,
      description: `${value} · 当前绑定，暂不可选择`,
      disabled: true,
    })
  }
  return <label>{label}<Select
    label={label}
    value={value}
    options={options}
    onValueChange={onChange}
    disabled={readyItems.length === 0}
    placeholder={readyItems.length === 0 ? '暂无可用资源' : '请选择资源'}
  /></label>
}

function JobsPanel() {
  const jobs = useQuery({ queryKey: ['jobs'], queryFn: () => api<Page<Job>>('/jobs?pageSize=100') })
  if (jobs.isPending) return <Loading />
  if (jobs.isError) return <ErrorState error={jobs.error} />
  return <Card className="table-card"><div className="table-scroll"><table><thead><tr><th>任务</th><th>资源</th><th>类型</th><th>状态</th><th>原因</th><th>创建时间</th></tr></thead><tbody>{jobs.data.items.map((job) => <tr key={job.id}><td><code>{job.id}</code></td><td><code>{job.resourceId}</code></td><td>{job.kind}</td><td><Status value={job.status} /></td><td><span className="reason-cell">{job.code}<small>{job.message}</small></span></td><td>{formatDate(job.createdAt)}</td></tr>)}</tbody></table></div></Card>
}

function AuditPanel() {
  const audits = useQuery({ queryKey: ['audits'], queryFn: () => api<Page<Audit>>('/audit-logs?pageSize=100') })
  if (audits.isPending) return <Loading />
  if (audits.isError) return <ErrorState error={audits.error} />
  return <Card className="table-card"><div className="table-scroll"><table><thead><tr><th>时间</th><th>操作者</th><th>动作</th><th>对象</th><th>结果</th><th>请求 ID</th></tr></thead><tbody>{audits.data.items.map((entry) => <tr key={entry.id}><td>{formatDate(entry.createdAt)}</td><td>{entry.username}</td><td><code>{entry.action}</code></td><td>{entry.objectType} · {entry.objectId ?? '—'}</td><td><Status value={entry.result} /></td><td><code>{entry.requestId}</code></td></tr>)}</tbody></table></div></Card>
}

function humanSetting(value: string) { return ({ llmModel: 'LLM 模型', micSampleRate: '麦克风采样率', ttsSampleRate: 'TTS 采样率', maxReplyChars: '单轮软目标字符', replyHardLimitChars: '单轮硬截断字符', historyTurns: '上下文轮数', segmentFirstMinChars: '首句切分字数', segmentCommaMinChars: '逗号切分字数', segmentForceMaxChars: '强制切分字数', vadSilenceMs: 'VAD 静音阈值', bargeInThreshold: '打断概率阈值', bargeInMinMs: '打断持续时间' } as Record<string, string>)[value] ?? value }
