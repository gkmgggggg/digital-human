import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, MessageSquareQuote, Pencil, Plus, Send, Sparkles, Trash2 } from 'lucide-react'
import { api, formatDate, type Page } from '@/api'
import { Button, Card, ConfirmDialog, Modal, PageHeader, Pager, QueryState, Status } from '@/components/ui'

interface Persona {
  id: string
  version: number
  name: string
  systemPrompt: string
  welcomeMessage: string
  published: boolean
  createdAt: string
  publishedAt: string | null
}

interface PersonaPage extends Page<Persona> {
  published: Persona | null
}

const PAGE_SIZE = 6

export default function PersonasPage() {
  const [page, setPage] = useState(1)
  const [showCreate, setShowCreate] = useState(false)
  const [editItem, setEditItem] = useState<Persona | null>(null)
  const [deleteItem, setDeleteItem] = useState<Persona | null>(null)
  const queryClient = useQueryClient()
  const personas = useQuery({
    queryKey: ['personas', page],
    queryFn: () => api<PersonaPage>(`/personas?page=${page}&pageSize=${PAGE_SIZE}`),
  })
  const publish = useMutation({
    mutationFn: (id: string) => api(`/personas/${id}/publish`, { method: 'POST' }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['personas'] }),
  })
  const remove = useMutation({
    mutationFn: (id: string) => api(`/personas/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      if (personas.data?.items.length === 1 && page > 1) setPage((current) => current - 1)
      void queryClient.invalidateQueries({ queryKey: ['personas'] })
      setDeleteItem(null)
    },
  })

  return <>
    <PageHeader
      eyebrow="PERSONA RELEASES"
      title="人设与话术"
      description="维护提示词与欢迎语草稿，发布后作为不可变版本供新会话自动快照。"
      action={<Button onClick={() => setShowCreate(true)}><Plus />创建新版本</Button>}
    />
    {personas.data?.published ? <PublishedPersona persona={personas.data.published} /> : null}
    <QueryState
      query={personas}
      empty={{ title: '还没有人设版本', description: '创建首个草稿，完善提示词与欢迎语后再发布。' }}
    >
      {(data) => <>
        <div className="persona-grid">
          {data.items.map((item) => <PersonaCard
            key={item.id}
            item={item}
            isPublishing={publish.isPending && publish.variables === item.id}
            onPublish={() => publish.mutate(item.id)}
            onEdit={() => setEditItem(item)}
            onDelete={() => setDeleteItem(item)}
          />)}
        </div>
        <Pager page={data.page} pageSize={data.pageSize} total={data.total} unit="个版本" onChange={setPage} />
      </>}
    </QueryState>
    {showCreate ? <PersonaDialog onClose={() => setShowCreate(false)} /> : null}
    {editItem ? <PersonaDialog item={editItem} onClose={() => setEditItem(null)} /> : null}
    {deleteItem ? <ConfirmDialog
      eyebrow={`DELETE PERSONA / V${deleteItem.version}`}
      title={`删除“${deleteItem.name}”？`}
      description="删除后该草稿版本将从版本记录中永久移除，此操作无法撤销。"
      icon={<Trash2 aria-hidden />}
      confirmLabel="确认删除"
      pendingLabel="删除中…"
      blocker={deleteItem.published ? '当前发布版本不能删除，请先发布其他版本。' : undefined}
      error={remove.error}
      isPending={remove.isPending}
      onClose={() => setDeleteItem(null)}
      onConfirm={() => remove.mutate(deleteItem.id)}
    /> : null}
  </>
}

function PublishedPersona({ persona }: { persona: Persona }) {
  return <Card className="published-persona">
    <div className="persona-seal"><Check /></div>
    <div><p className="eyebrow">CURRENTLY PUBLISHED · V{persona.version}</p><h2>{persona.name}</h2><p>{persona.welcomeMessage || '未设置欢迎语'}</p></div>
    <Status value="published" />
  </Card>
}

function PersonaCard({ item, isPublishing, onPublish, onEdit, onDelete }: {
  item: Persona
  isPublishing: boolean
  onPublish: () => void
  onEdit: () => void
  onDelete: () => void
}) {
  return <Card className={`persona-card ${item.published ? 'is-published' : ''}`}>
    <div className="persona-version">V{String(item.version).padStart(2, '0')}</div>
    <div>
      <div className="persona-heading"><h3>{item.name}</h3>{item.published ? <Status value="published" /> : null}</div>
      <p className="prompt-preview">{item.systemPrompt}</p>
      <div className="welcome-preview"><MessageSquareQuote /><span><small>欢迎语</small>{item.welcomeMessage || '未设置'}</span></div>
      <div className="persona-foot"><small>{formatDate(item.createdAt)}</small>{item.published
        ? <span className="published-note"><Sparkles />新会话正在使用</span>
        : <Button variant="secondary" onClick={onPublish} disabled={isPublishing}><Send />{isPublishing ? '发布中…' : '发布此版本'}</Button>}
      </div>
      <div className="persona-actions">
        <Button variant="ghost" onClick={onEdit}><Pencil />{item.published ? '基于此版本编辑' : '编辑'}</Button>
        <Button className="icon-danger" variant="ghost" onClick={onDelete} aria-label={`删除${item.name}`}><Trash2 />删除</Button>
      </div>
    </div>
  </Card>
}

function PersonaDialog({ item, onClose }: { item?: Persona; onClose: () => void }) {
  const queryClient = useQueryClient()
  const forksPublishedVersion = item?.published === true
  const mutation = useMutation({
    mutationFn: (body: object) => api(item && !forksPublishedVersion ? `/personas/${item.id}` : '/personas', {
      method: item && !forksPublishedVersion ? 'PATCH' : 'POST',
      body: JSON.stringify(body),
    }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['personas'] })
      onClose()
    },
  })
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    mutation.mutate({
      name: data.get('name'),
      systemPrompt: data.get('systemPrompt'),
      welcomeMessage: data.get('welcomeMessage'),
    })
  }
  return <Modal
    className="dialog-wide"
    eyebrow={item ? `EDIT PERSONA / V${item.version}` : 'PERSONA DRAFT'}
    title={forksPublishedVersion ? '基于已发布版本创建草稿' : item ? '编辑人设草稿' : '创建人设版本'}
    closeLabel={item ? '关闭编辑窗口' : '关闭创建窗口'}
    onClose={onClose}
    onSubmit={submit}
  >
    <label>版本名称<input name="name" required maxLength={160} defaultValue={item?.name} placeholder="例如：展厅接待 · 稳定版" /></label>
    <label>系统提示词<textarea name="systemPrompt" className="prompt-editor" required maxLength={12000} defaultValue={item?.systemPrompt} placeholder="定义身份、语气、边界与回答规则…" /></label>
    <label>欢迎语<textarea name="welcomeMessage" maxLength={500} defaultValue={item?.welcomeMessage} placeholder="媒体就绪后自动播报" /></label>
    {mutation.isError ? <div className="login-error" role="alert">{mutation.error.message}</div> : null}
    <div className="dialog-actions">
      <Button type="button" variant="secondary" onClick={onClose}>取消</Button>
      <Button type="submit" disabled={mutation.isPending}>{mutation.isPending ? '保存中…' : forksPublishedVersion ? '另存为新版本' : item ? '保存修改' : '保存草稿'}</Button>
    </div>
  </Modal>
}
