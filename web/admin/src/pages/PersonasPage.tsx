import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, MessageSquareQuote, Plus, Send, Sparkles } from 'lucide-react'
import { api, formatDate } from '@/api'
import { Button, Card, ErrorState, Loading, Modal, PageHeader, Status } from '@/components/ui'

interface Persona { id: string; version: number; name: string; systemPrompt: string; welcomeMessage: string; published: boolean; createdAt: string; publishedAt: string | null }

export default function PersonasPage() {
  const [showCreate, setShowCreate] = useState(false)
  const queryClient = useQueryClient()
  const personas = useQuery({ queryKey: ['personas'], queryFn: () => api<{ items: Persona[] }>('/personas') })
  const publish = useMutation({ mutationFn: (id: string) => api(`/personas/${id}/publish`, { method: 'POST' }), onSuccess: () => queryClient.invalidateQueries({ queryKey: ['personas'] }) })
  if (personas.isPending) return <Loading />
  if (personas.isError) return <ErrorState error={personas.error} />
  const current = personas.data.items.find((item) => item.published)
  return <>
    <PageHeader eyebrow="PERSONA RELEASES" title="人设与话术" description="以不可变版本发布提示词与欢迎语，新会话会自动快照当前发布版本。" action={<Button onClick={() => setShowCreate(true)}><Plus />创建新版本</Button>} />
    {current ? <Card className="published-persona"><div className="persona-seal"><Check /></div><div><p className="eyebrow">CURRENTLY PUBLISHED · V{current.version}</p><h2>{current.name}</h2><p>{current.welcomeMessage || '未设置欢迎语'}</p></div><Status value="published" /></Card> : null}
    <div className="persona-grid">{personas.data.items.map((item) => <Card className={`persona-card ${item.published ? 'is-published' : ''}`} key={item.id}><div className="persona-version">V{String(item.version).padStart(2, '0')}</div><div><div className="persona-heading"><h3>{item.name}</h3>{item.published ? <Status value="published" /> : null}</div><p className="prompt-preview">{item.systemPrompt}</p><div className="welcome-preview"><MessageSquareQuote /><span><small>欢迎语</small>{item.welcomeMessage || '未设置'}</span></div><div className="persona-foot"><small>{formatDate(item.createdAt)}</small>{!item.published ? <Button variant="secondary" onClick={() => publish.mutate(item.id)}><Send />发布此版本</Button> : <span className="published-note"><Sparkles />新会话正在使用</span>}</div></div></Card>)}</div>
    {showCreate ? <CreatePersona onClose={() => setShowCreate(false)} /> : null}
  </>
}

function CreatePersona({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const create = useMutation({ mutationFn: (body: object) => api('/personas', { method: 'POST', body: JSON.stringify(body) }), onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['personas'] }); onClose() } })
  const submit = (event: FormEvent<HTMLFormElement>) => { event.preventDefault(); const data = new FormData(event.currentTarget); create.mutate({ name: data.get('name'), systemPrompt: data.get('systemPrompt'), welcomeMessage: data.get('welcomeMessage') }) }
  return <Modal className="dialog-wide" eyebrow="PERSONA DRAFT" title="创建人设版本" closeLabel="关闭创建窗口" onClose={onClose} onSubmit={submit}><label>版本名称<input name="name" required maxLength={160} placeholder="例如：展厅接待 · 稳定版" /></label><label>系统提示词<textarea name="systemPrompt" className="prompt-editor" required maxLength={12000} placeholder="定义身份、语气、边界与回答规则…" /></label><label>欢迎语<textarea name="welcomeMessage" maxLength={500} placeholder="媒体就绪后自动播报" /></label>{create.isError ? <div className="login-error" role="alert">{create.error.message}</div> : null}<div className="dialog-actions"><Button type="button" variant="secondary" onClick={onClose}>取消</Button><Button type="submit">保存草稿</Button></div></Modal>
}
