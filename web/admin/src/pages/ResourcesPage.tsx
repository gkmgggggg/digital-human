import { useDeferredValue, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AudioLines, Bot, ExternalLink, FileUp, MoreHorizontal, Search, ShieldCheck } from 'lucide-react'
import { api, formatBytes, formatDate, type Page, type ResourceItem } from '@/api'
import { Button, Card, EmptyState, ErrorState, Loading, PageHeader, Status } from '@/components/ui'

export default function ResourcesPage({ kind }: { kind: 'avatar' | 'voice' }) {
  const isVoice = kind === 'voice'
  const endpoint = isVoice ? '/voices' : '/avatars'
  const [search, setSearch] = useState('')
  const deferredSearch = useDeferredValue(search)
  const [showUpload, setShowUpload] = useState(false)
  const queryClient = useQueryClient()
  const resources = useQuery({ queryKey: ['resources', kind, deferredSearch], queryFn: () => api<Page<ResourceItem>>(`${endpoint}?search=${encodeURIComponent(deferredSearch)}`) })
  const toggle = useMutation({ mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) => api(`${endpoint}/${id}`, { method: 'PATCH', body: JSON.stringify({ enabled }) }), onSuccess: () => queryClient.invalidateQueries({ queryKey: ['resources', kind] }) })
  return <>
    <PageHeader eyebrow={`RESOURCE STUDIO / ${isVoice ? 'VOICE' : 'AVATAR'}`} title={isVoice ? '声音与音色' : '数字人形象'} description={isVoice ? '管理授权参考音频、音色状态与实时会话默认声音。' : '管理形象源素材、版本、预览与渲染可用状态。'} action={<Button onClick={() => setShowUpload(true)}><FileUp />上传{isVoice ? '音色' : '形象'}</Button>} />
    <Card className="toolbar"><label className="search-box"><Search /><input value={search} onChange={(e) => setSearch(e.target.value)} placeholder={`搜索${isVoice ? '音色' : '形象'}名称或 ID`} /></label><div className="toolbar-note"><ShieldCheck />上传内容仅保存在私有资产目录</div></Card>
    {resources.isPending ? <Loading /> : resources.isError ? <ErrorState error={resources.error} /> : resources.data.items.length === 0 ? <EmptyState title={`还没有${isVoice ? '音色' : '形象'}资源`} description="上传首个资源后，可在这里查看处理状态和版本。" /> : <div className="resource-grid">{resources.data.items.map((item) => <Card className="resource-card" key={item.id}>
      <div className={`resource-preview ${isVoice ? 'voice-preview' : ''}`}>{item.previewUrl && item.mimeType?.startsWith('image/') ? <img src={item.previewUrl} alt="" /> : isVoice ? <AudioLines /> : <Bot />}<span className="version">V{item.version}</span></div>
      <div className="resource-body"><div className="resource-title"><div><h3>{item.name}</h3><code>{item.id}</code></div><button aria-label="更多操作"><MoreHorizontal /></button></div><p>{item.description || '暂无资源说明'}</p><div className="resource-meta"><Status value={item.processingStatus} /><span>{formatBytes(item.fileSize)}</span><span>{formatDate(item.createdAt)}</span></div>{item.processingCode ? <div className="blocked-note">处理器未配置，资源不会进入推理链路。</div> : null}<div className="resource-actions">{item.previewUrl ? <a className="button button-secondary" href={item.previewUrl} target="_blank" rel="noreferrer"><ExternalLink />预览</a> : <span />}<Button variant="ghost" onClick={() => toggle.mutate({ id: item.id, enabled: !item.enabled })}>{item.enabled ? '停用' : '启用'}</Button></div></div>
    </Card>)}</div>}
    {showUpload ? <UploadDialog kind={kind} endpoint={endpoint} onClose={() => setShowUpload(false)} /> : null}
  </>
}

function UploadDialog({ kind, endpoint, onClose }: { kind: 'avatar' | 'voice'; endpoint: string; onClose: () => void }) {
  const queryClient = useQueryClient()
  const upload = useMutation({ mutationFn: (body: FormData) => api(endpoint, { method: 'POST', body }), onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['resources', kind] }); onClose() } })
  const submit = (event: FormEvent<HTMLFormElement>) => { event.preventDefault(); upload.mutate(new FormData(event.currentTarget)) }
  return <div className="dialog-layer" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}><form className="dialog" onSubmit={submit}><p className="eyebrow">NEW {kind.toUpperCase()}</p><h2>上传{kind === 'voice' ? '授权音色' : '数字人形象'}</h2><label>资源名称<input name="name" required maxLength={160} /></label><label>说明<textarea name="description" maxLength={2000} /></label>{kind === 'voice' ? <label>参考文本<textarea name="referenceText" required maxLength={2000} /></label> : null}<label className="file-field"><FileUp /><span>选择{kind === 'voice' ? ' WAV / FLAC / MP3 / M4A' : ' MP4 / WEBM / 图片'} 文件</span><input name="file" type="file" required accept={kind === 'voice' ? '.wav,.flac,.mp3,.m4a' : '.mp4,.webm,.mov,.png,.jpg,.jpeg'} /></label>{kind === 'voice' ? <label className="checkbox"><input name="authorized" type="checkbox" value="true" required />我确认已取得该声音的合法授权</label> : null}{upload.isError ? <div className="login-error">{upload.error.message}</div> : null}<div className="dialog-actions"><Button type="button" variant="secondary" onClick={onClose}>取消</Button><Button type="submit" disabled={upload.isPending}>{upload.isPending ? '安全上传中…' : '上传并创建'}</Button></div></form></div>
}
