import { useDeferredValue, useEffect, useState, type ChangeEvent, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AudioLines,
  Bot,
  CheckCircle2,
  Eye,
  FileUp,
  Image as ImageIcon,
  PauseCircle,
  PlayCircle,
  Search,
  ShieldCheck,
  Trash2,
  UploadCloud,
  Video,
  X,
} from 'lucide-react'
import { api, formatBytes, formatDate, type Page, type ResourceItem } from '@/api'
import { Button, Card, EmptyState, ErrorState, Loading, PageHeader, Status } from '@/components/ui'

type ResourceKind = 'avatar' | 'voice'

export default function ResourcesPage({ kind }: { kind: ResourceKind }) {
  const isVoice = kind === 'voice'
  const endpoint = isVoice ? '/voices' : '/avatars'
  const [search, setSearch] = useState('')
  const deferredSearch = useDeferredValue(search)
  const [showUpload, setShowUpload] = useState(false)
  const [previewItem, setPreviewItem] = useState<ResourceItem | null>(null)
  const [deleteItem, setDeleteItem] = useState<ResourceItem | null>(null)
  const queryClient = useQueryClient()
  const resources = useQuery({
    queryKey: ['resources', kind, deferredSearch],
    queryFn: () => api<Page<ResourceItem>>(`${endpoint}?search=${encodeURIComponent(deferredSearch)}`),
    refetchInterval: (query) => query.state.data?.items.some((item) => item.processingStatus === 'processing') ? 2_000 : false,
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['resources', kind] })
  const toggle = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) =>
      api<ResourceItem>(`${endpoint}/${id}`, {
        method: 'PATCH',
        body: JSON.stringify({ enabled }),
      }),
    onSuccess: refresh,
  })
  const remove = useMutation({
    mutationFn: (id: string) => api<{ ok: boolean }>(`${endpoint}/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      setDeleteItem(null)
      void refresh()
    },
  })
  const operationError = toggle.error ?? remove.error

  return <>
    <PageHeader
      eyebrow={`RESOURCE STUDIO / ${isVoice ? 'VOICE' : 'AVATAR'}`}
      title={isVoice ? '声音与音色' : '数字人形象'}
      description={isVoice
        ? '管理授权参考音频、音色状态与实时会话默认声音。'
        : '上传并创建形象，在投入渲染前完成素材预览、版本确认与状态管理。'}
      action={<Button onClick={() => setShowUpload(true)}><FileUp />创建{isVoice ? '音色' : '形象'}</Button>}
    />
    <Card className="toolbar">
      <label className="search-box">
        <Search aria-hidden />
        <input value={search} onChange={(event) => setSearch(event.target.value)} placeholder={`搜索${isVoice ? '音色' : '形象'}名称或 ID`} />
      </label>
      <div className="toolbar-note"><ShieldCheck />上传内容仅保存在私有资产目录</div>
    </Card>
    {operationError ? <div className="operation-error" role="alert">{operationError.message}</div> : null}
    {resources.isPending
      ? <Loading />
      : resources.isError
        ? <ErrorState error={resources.error} />
        : resources.data.items.length === 0
          ? <EmptyState title={`还没有${isVoice ? '音色' : '形象'}资源`} description="创建首个资源后，可在这里预览素材并管理启停状态。" />
          : <div className="resource-grid">
            {resources.data.items.map((item) => (
              <ResourceCard
                key={item.id}
                item={item}
                kind={kind}
                isToggling={toggle.isPending && toggle.variables?.id === item.id}
                onPreview={() => setPreviewItem(item)}
                onToggle={() => toggle.mutate({ id: item.id, enabled: !item.enabled })}
                onDelete={() => setDeleteItem(item)}
              />
            ))}
          </div>}
    {showUpload ? <UploadDialog kind={kind} endpoint={endpoint} onClose={() => setShowUpload(false)} /> : null}
    {previewItem ? <PreviewDialog item={previewItem} onClose={() => setPreviewItem(null)} /> : null}
    {deleteItem ? (
      <DeleteDialog
        item={deleteItem}
        isDeleting={remove.isPending}
        error={remove.error}
        onClose={() => setDeleteItem(null)}
        onConfirm={() => remove.mutate(deleteItem.id)}
      />
    ) : null}
  </>
}

function ResourceCard({
  item,
  kind,
  isToggling,
  onPreview,
  onToggle,
  onDelete,
}: {
  item: ResourceItem
  kind: ResourceKind
  isToggling: boolean
  onPreview: () => void
  onToggle: () => void
  onDelete: () => void
}) {
  const isVoice = kind === 'voice'
  const canPreview = Boolean(item.previewUrl)
  return <Card className={`resource-card ${item.enabled ? '' : 'is-disabled'}`}>
    <button className={`resource-preview ${isVoice ? 'voice-preview' : ''}`} type="button" onClick={onPreview} disabled={!canPreview} aria-label={`预览${item.name}`}>
      {item.previewUrl && item.mimeType?.startsWith('image/')
        ? <img src={item.previewUrl} alt={`${item.name}素材缩略图`} />
        : isVoice ? <AudioLines aria-hidden /> : item.mimeType?.startsWith('video/') ? <Video aria-hidden /> : <Bot aria-hidden />}
      {canPreview ? <span className="preview-affordance"><Eye aria-hidden />预览</span> : null}
      <span className="version">V{item.version}</span>
      <span className={`enabled-badge ${item.enabled ? 'enabled' : 'disabled'}`}>
        {item.enabled ? '已启用' : '已停用'}
      </span>
    </button>
    <div className="resource-body">
      <div className="resource-title"><div><h3>{item.name}</h3><code>{item.id}</code></div></div>
      <p>{item.description || '暂无资源说明'}</p>
      <div className="resource-meta"><Status value={item.processingStatus} /><span>{formatBytes(item.fileSize)}</span><span>{formatDate(item.createdAt)}</span></div>
      {!isVoice && item.renderBackend ? <div className="backend-note">渲染后端 · <b>{item.renderBackend === 'flashhead' ? 'SoulX-FlashHead Lite' : 'MuseTalk'}</b></div> : null}
      {item.processingStatus === 'processing'
        ? <div className="processing-note">正在生成形象特征与基础帧，完成后将自动变为可用。</div>
        : item.processingStatus === 'failed'
          ? <div className="failed-note">预处理失败，请检查任务详情或重新上传符合要求的素材。</div>
          : item.processingCode
            ? <div className="blocked-note">处理器未配置，资源不会进入推理链路。</div>
            : null}
      <div className="resource-actions">
        <Button variant="secondary" onClick={onPreview} disabled={!canPreview}><Eye />预览</Button>
        <div>
          <Button variant="ghost" onClick={onToggle} disabled={isToggling}>
            {item.enabled ? <PauseCircle /> : <PlayCircle />}{isToggling ? '更新中…' : item.enabled ? '停用' : '启用'}
          </Button>
          <Button className="icon-danger" variant="ghost" onClick={onDelete} aria-label={`删除${item.name}`}><Trash2 /></Button>
        </div>
      </div>
    </div>
  </Card>
}

function PreviewDialog({ item, onClose }: { item: ResourceItem; onClose: () => void }) {
  useEscapeKey(onClose)
  return <div className="dialog-layer" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}>
    <section className="dialog preview-dialog" role="dialog" aria-modal="true" aria-labelledby="preview-title">
      <div className="dialog-heading">
        <div><p className="eyebrow">ASSET PREVIEW / V{item.version}</p><h2 id="preview-title">{item.name}</h2></div>
        <button className="dialog-close" type="button" onClick={onClose} aria-label="关闭预览"><X /></button>
      </div>
      <div className="asset-viewer">
        {item.previewUrl && item.mimeType?.startsWith('video/')
          ? <video src={item.previewUrl} controls playsInline preload="metadata">当前浏览器无法播放该视频。</video>
          : item.previewUrl && item.mimeType?.startsWith('image/')
            ? <img src={item.previewUrl} alt={`${item.name}完整预览`} />
            : item.previewUrl && item.mimeType?.startsWith('audio/')
              ? <div className="audio-player"><AudioLines aria-hidden /><audio src={item.previewUrl} controls preload="metadata" /></div>
              : <div className="asset-unavailable"><ImageIcon aria-hidden />该素材无法在浏览器中预览</div>}
      </div>
      <div className="preview-meta">
        <span><b>文件</b>{item.fileName ?? '—'}</span>
        <span><b>类型</b>{item.mimeType ?? '—'}</span>
        <span><b>大小</b>{formatBytes(item.fileSize)}</span>
        <span><b>状态</b>{item.enabled ? '已启用' : '已停用'}</span>
        {item.renderBackend ? <span><b>渲染后端</b>{item.renderBackend === 'flashhead' ? 'SoulX-FlashHead Lite' : 'MuseTalk'}</span> : null}
      </div>
    </section>
  </div>
}

function DeleteDialog({
  item,
  isDeleting,
  error,
  onClose,
  onConfirm,
}: {
  item: ResourceItem
  isDeleting: boolean
  error: Error | null
  onClose: () => void
  onConfirm: () => void
}) {
  useEscapeKey(onClose)
  return <div className="dialog-layer" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}>
    <section className="dialog confirm-dialog" role="alertdialog" aria-modal="true" aria-labelledby="delete-title" aria-describedby="delete-description">
      <div className="danger-mark"><Trash2 aria-hidden /></div>
      <p className="eyebrow">DELETE AVATAR</p>
      <h2 id="delete-title">删除“{item.name}”？</h2>
      <p id="delete-description">删除后将立即从形象列表和预览入口隐藏。原始文件会按系统保留策略清理。</p>
      {item.external ? <div className="processor-warning">内置兼容资源不能删除。</div> : null}
      {error ? <div className="login-error" role="alert">{error.message}</div> : null}
      <div className="dialog-actions">
        <Button type="button" variant="secondary" onClick={onClose}>取消</Button>
        <Button type="button" variant="danger" onClick={onConfirm} disabled={isDeleting || item.external}>
          {isDeleting ? '删除中…' : '确认删除'}
        </Button>
      </div>
    </section>
  </div>
}

function UploadDialog({ kind, endpoint, onClose }: { kind: ResourceKind; endpoint: string; onClose: () => void }) {
  const queryClient = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [localPreviewUrl, setLocalPreviewUrl] = useState('')
  const [renderBackend, setRenderBackend] = useState<'musetalk' | 'flashhead'>('musetalk')
  const upload = useMutation({
    mutationFn: (body: FormData) => api<ResourceItem>(endpoint, { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['resources', kind] })
      onClose()
    },
  })
  useEscapeKey(onClose)
  useEffect(() => {
    if (!file) {
      setLocalPreviewUrl('')
      return
    }
    const url = URL.createObjectURL(file)
    setLocalPreviewUrl(url)
    return () => URL.revokeObjectURL(url)
  }, [file])
  const onFileChange = (event: ChangeEvent<HTMLInputElement>) => setFile(event.target.files?.[0] ?? null)
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    upload.mutate(new FormData(event.currentTarget))
  }
  const isVoice = kind === 'voice'

  return <div className="dialog-layer" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}>
    <form className="dialog upload-dialog" onSubmit={submit} aria-labelledby="upload-title">
      <div className="dialog-heading">
        <div><p className="eyebrow">CREATE {kind.toUpperCase()}</p><h2 id="upload-title">创建{isVoice ? '授权音色' : '数字人形象'}</h2></div>
        <button className="dialog-close" type="button" onClick={onClose} aria-label="关闭创建窗口"><X /></button>
      </div>
      <label>资源名称<input name="name" required maxLength={160} placeholder={isVoice ? '例如：沉稳男声' : '例如：展厅讲解员'} /></label>
      <label>说明<textarea name="description" maxLength={2000} placeholder="记录素材用途、授权范围或拍摄版本" /></label>
      {!isVoice ? <label>渲染后端<select name="renderBackend" value={renderBackend} onChange={(event) => { setRenderBackend(event.target.value as 'musetalk' | 'flashhead'); setFile(null) }}>
        <option value="musetalk">MuseTalk（视频模板，稳定）</option>
        <option value="flashhead">SoulX-FlashHead Lite（参考图，实验）</option>
      </select></label> : null}
      {isVoice ? <label>参考文本<textarea name="referenceText" required maxLength={2000} /></label> : null}
      <label className={`file-field ${file ? 'has-file' : ''}`}>
        {file ? <CheckCircle2 aria-hidden /> : <UploadCloud aria-hidden />}
        <span>{file ? file.name : `选择${isVoice ? ' WAV / FLAC / MP3 / M4A' : ' MP4 / WEBM / MOV / PNG / JPG'} 文件`}</span>
        {file ? <small>{formatBytes(file.size)} · 点击可重新选择</small> : <small>文件将安全上传至私有资产目录</small>}
        <input name="file" type="file" required onChange={onFileChange} accept={isVoice ? '.wav,.flac,.mp3,.m4a' : renderBackend === 'flashhead' ? '.png,.jpg,.jpeg' : '.mp4,.webm,.mov,.png,.jpg,.jpeg'} />
      </label>
      {!isVoice && file && localPreviewUrl ? (
        <div className="upload-preview">
          {file.type.startsWith('image/')
            ? <img src={localPreviewUrl} alt="待上传形象预览" />
            : file.type.startsWith('video/')
              ? <video src={localPreviewUrl} controls playsInline preload="metadata" />
              : <span>该文件将在上传后按服务端识别的类型处理。</span>}
        </div>
      ) : null}
      {isVoice ? <label className="checkbox"><input name="authorized" type="checkbox" value="true" required />我确认已取得该声音的合法授权</label> : null}
      {upload.isError ? <div className="login-error" role="alert">{upload.error.message}</div> : null}
      <div className="creation-note"><ShieldCheck aria-hidden /><span><b>创建后自动提交到所选渲染服务</b><small>FlashHead 仅接受 PNG/JPG；页面会自动刷新处理状态。</small></span></div>
      <div className="dialog-actions">
        <Button type="button" variant="secondary" onClick={onClose}>取消</Button>
        <Button type="submit" disabled={upload.isPending}>{upload.isPending ? '安全上传中…' : '上传并创建'}</Button>
      </div>
    </form>
  </div>
}

function useEscapeKey(onEscape: () => void) {
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onEscape()
    }
    document.addEventListener('keydown', handleKeyDown)
    return () => document.removeEventListener('keydown', handleKeyDown)
  }, [onEscape])
}
