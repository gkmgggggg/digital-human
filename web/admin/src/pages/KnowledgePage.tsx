import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BookOpenText, FileText, FileUp, Plus, Trash2 } from 'lucide-react'
import { api, formatBytes, formatDate, type Page, type ResourceItem } from '@/api'
import { Button, Card, ConfirmDialog, Modal, PageHeader, QueryState, Status } from '@/components/ui'

export default function KnowledgePage() {
  const queryClient = useQueryClient()
  const [selected, setSelected] = useState('')
  const [showCreate, setShowCreate] = useState(false)
  const [removeTarget, setRemoveTarget] = useState<ResourceItem | null>(null)
  const libraries = useQuery({ queryKey: ['resources', 'knowledge'], queryFn: () => api<Page<ResourceItem>>('/knowledge-bases?pageSize=100') })
  const activeId = selected || libraries.data?.items[0]?.id || ''
  const documents = useQuery({ queryKey: ['documents', activeId], queryFn: () => api<{ items: ResourceItem[] }>(`/knowledge-bases/${activeId}/documents`), enabled: Boolean(activeId) })
  const upload = useMutation({ mutationFn: (body: FormData) => api(`/knowledge-bases/${activeId}/documents`, { method: 'POST', body }), onSuccess: () => queryClient.invalidateQueries({ queryKey: ['documents', activeId] }) })
  const remove = useMutation({ mutationFn: (id: string) => api(`/knowledge-bases/${activeId}/documents/${id}`, { method: 'DELETE' }), onSuccess: () => { setRemoveTarget(null); void queryClient.invalidateQueries({ queryKey: ['documents', activeId] }) } })

  return <>
    <PageHeader eyebrow="KNOWLEDGE WORKBENCH" title="知识库" description="组织业务文档并追踪索引准备状态；当前 RAG 处理器尚未接入。" action={<Button onClick={() => setShowCreate(true)}><Plus />新建知识库</Button>} />
    <QueryState query={libraries} empty={{ title: '还没有知识库', description: '先创建知识库，再导入经过授权的业务文档。' }}>{(data) => <div className="knowledge-layout">
      <Card className="library-list"><p className="eyebrow">LIBRARIES / {data.total}</p>{data.items.map((item) => <button key={item.id} className={item.id === activeId ? 'active' : ''} onClick={() => setSelected(item.id)}><BookOpenText /><span><b>{item.name}</b><small>{item.id}</small></span><Status value={item.processingStatus} /></button>)}</Card>
      <Card className="document-panel"><div className="card-head"><div><p className="eyebrow">DOCUMENT INDEX</p><h2>{data.items.find((item) => item.id === activeId)?.name}</h2></div><label className="button button-primary upload-button"><FileUp />导入文档<input type="file" accept=".pdf,.docx,.txt,.md" onChange={(event) => { const file = event.target.files?.[0]; if (!file) return; const body = new FormData(); body.append('file', file); upload.mutate(body); event.target.value = '' }} /></label></div>
        <div className="processor-warning">索引处理器未配置。文档会被安全保存，但不会进入问答召回。</div>
        {upload.isError ? <div className="login-error">{upload.error.message}</div> : null}
        <QueryState query={documents} empty={{ title: '暂无文档', description: '支持 PDF、DOCX、TXT 和 Markdown，单文件上限 100 MB。' }}>{(docs) => <div className="data-list">{docs.items.map((item) => <div key={item.id}><FileText /><div><strong>{item.name}</strong><small>{formatBytes(item.fileSize)} · {formatDate(item.createdAt)}</small></div><Status value={item.processingStatus} /><Button variant="ghost" aria-label={`删除${item.name}`} onClick={() => setRemoveTarget(item)}><Trash2 /></Button></div>)}</div>}</QueryState>
      </Card>
    </div>}</QueryState>
    {showCreate ? <CreateLibrary onClose={() => setShowCreate(false)} /> : null}
    {removeTarget ? <ConfirmDialog
      eyebrow="DELETE DOCUMENT"
      title={`删除“${removeTarget.name}”？`}
      description="删除后该文档立即从知识库移除，原始文件按系统保留策略清理。"
      icon={<Trash2 aria-hidden />}
      confirmLabel="确认删除"
      pendingLabel="删除中…"
      error={remove.error}
      isPending={remove.isPending}
      onClose={() => setRemoveTarget(null)}
      onConfirm={() => remove.mutate(removeTarget.id)}
    /> : null}
  </>
}

function CreateLibrary({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const create = useMutation({ mutationFn: (body: object) => api('/knowledge-bases', { method: 'POST', body: JSON.stringify(body) }), onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['resources', 'knowledge'] }); onClose() } })
  const submit = (event: FormEvent<HTMLFormElement>) => { event.preventDefault(); const data = new FormData(event.currentTarget); create.mutate({ name: data.get('name'), description: data.get('description') }) }
  return <Modal eyebrow="NEW KNOWLEDGE BASE" title="创建知识库" closeLabel="关闭创建窗口" onClose={onClose} onSubmit={submit}><label>名称<input name="name" required /></label><label>用途说明<textarea name="description" /></label>{create.isError ? <div className="login-error" role="alert">{create.error.message}</div> : null}<div className="dialog-actions"><Button type="button" variant="secondary" onClick={onClose}>取消</Button><Button type="submit">创建</Button></div></Modal>
}
