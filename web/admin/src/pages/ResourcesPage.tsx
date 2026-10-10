import { useDeferredValue, useEffect, useId, useState, type ChangeEvent, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AudioLines,
  Bot,
  CheckCircle2,
  Eye,
  FileUp,
  PauseCircle,
  Pencil,
  PlayCircle,
  ShieldCheck,
  Trash2,
  UploadCloud,
  Video,
} from 'lucide-react'
import { api, formatBytes, formatDate, type Page, type ResourceItem } from '@/api'
import {
  Button,
  Card,
  ConfirmDialog,
  MediaPreview,
  Modal,
  PageHeader,
  Pager,
  QueryState,
  SearchBox,
  Select,
  Status,
  type SelectOption,
} from '@/components/ui'

type ResourceKind = 'avatar' | 'voice'
type RenderBackend = 'musetalk' | 'flashhead'
type BackendFilter = RenderBackend | 'all'

const PAGE_SIZE = 12

export const BACKEND_LABELS: Record<RenderBackend, string> = {
  musetalk: 'MuseTalk',
  flashhead: 'SoulX-FlashHead Lite',
}

const BACKEND_FILTER_OPTIONS: readonly SelectOption<BackendFilter>[] = [
  { value: 'flashhead', label: BACKEND_LABELS.flashhead, description: '参考图驱动形象' },
  { value: 'musetalk', label: BACKEND_LABELS.musetalk, description: '视频模板驱动形象' },
  { value: 'all', label: '全部渲染后端' },
]

const BACKEND_UPLOAD_OPTIONS: readonly SelectOption<RenderBackend>[] = [
  { value: 'flashhead', label: BACKEND_LABELS.flashhead, description: '参考图 · PNG / JPG · 实验' },
  { value: 'musetalk', label: BACKEND_LABELS.musetalk, description: '视频模板 · MP4 / WEBM / MOV 或图片 · 稳定' },
]

export default function ResourcesPage({ kind }: { kind: ResourceKind }) {
  const isVoice = kind === 'voice'
  const endpoint = isVoice ? '/voices' : '/avatars'
  const [search, setSearch] = useState('')
  const deferredSearch = useDeferredValue(search)
  const [backendFilter, setBackendFilter] = useState<BackendFilter>('flashhead')
  const [page, setPage] = useState(1)
  const [showUpload, setShowUpload] = useState(false)
  const [previewItem, setPreviewItem] = useState<ResourceItem | null>(null)
  const [editItem, setEditItem] = useState<ResourceItem | null>(null)
  const [deleteItem, setDeleteItem] = useState<ResourceItem | null>(null)
  const queryClient = useQueryClient()
  const resources = useQuery({
    queryKey: ['resources', kind, deferredSearch, backendFilter, page],
    queryFn: () => {
      const params = new URLSearchParams({ page: String(page), pageSize: String(PAGE_SIZE) })
      if (deferredSearch) params.set('search', deferredSearch)
      if (!isVoice && backendFilter !== 'all') params.set('renderBackend', backendFilter)
      return api<Page<ResourceItem>>(`${endpoint}?${params}`)
    },
    placeholderData: (previous) => previous,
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
  const isFiltered = Boolean(deferredSearch) || (!isVoice && backendFilter !== 'all')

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
      <SearchBox
        value={search}
        placeholder={`搜索${isVoice ? '音色' : '形象'}名称或 ID`}
        onChange={(next) => { setSearch(next); setPage(1) }}
      />
      {isVoice ? null : (
        <Select
          label="按渲染后端筛选"
          value={backendFilter}
          options={BACKEND_FILTER_OPTIONS}
          onValueChange={(next) => { setBackendFilter(next); setPage(1) }}
        />
      )}
      <div className="toolbar-note"><ShieldCheck />上传内容仅保存在私有资产目录</div>
    </Card>
    {operationError ? <div className="operation-error" role="alert">{operationError.message}</div> : null}
    <QueryState
      query={resources}
      empty={isFiltered
        ? { title: '没有符合条件的资源', description: '换个关键词或渲染后端筛选条件再试一次。' }
        : { title: `还没有${isVoice ? '音色' : '形象'}资源`, description: '创建首个资源后，可在这里预览素材并管理启停状态。' }}
    >
      {(data) => <>
        <div className="resource-grid">
          {data.items.map((item) => (
            <ResourceCard
              key={item.id}
              item={item}
              kind={kind}
              isToggling={toggle.isPending && toggle.variables?.id === item.id}
              onPreview={() => setPreviewItem(item)}
              onEdit={() => setEditItem(item)}
              onToggle={() => toggle.mutate({ id: item.id, enabled: !item.enabled })}
              onDelete={() => setDeleteItem(item)}
            />
          ))}
        </div>
        <Pager page={data.page} pageSize={data.pageSize} total={data.total} onChange={setPage} />
      </>}
    </QueryState>
    {showUpload ? <UploadDialog kind={kind} endpoint={endpoint} onClose={() => setShowUpload(false)} /> : null}
    {previewItem ? <PreviewDialog item={previewItem} onClose={() => setPreviewItem(null)} /> : null}
    {editItem ? (
      <EditDialog
        item={editItem}
        kind={kind}
        endpoint={endpoint}
        onClose={() => setEditItem(null)}
      />
    ) : null}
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
  onEdit,
  onToggle,
  onDelete,
}: {
  item: ResourceItem
  kind: ResourceKind
  isToggling: boolean
  onPreview: () => void
  onEdit: () => void
  onToggle: () => void
  onDelete: () => void
}) {
  const isVoice = kind === 'voice'
  const canPreview = Boolean(item.previewUrl)
  return <Card className={`resource-card ${item.enabled ? '' : 'is-disabled'}`}>
    <button className={`resource-preview ${isVoice ? 'voice-preview' : ''}`} type="button" onClick={onPreview} disabled={!canPreview} aria-label={`预览${item.name}`}>
      {item.previewUrl && item.previewMimeType?.startsWith('image/')
        ? <img src={item.previewUrl} alt={`${item.name}素材缩略图`} loading="lazy" decoding="async" />
        : isVoice ? <AudioLines aria-hidden /> : item.previewMimeType?.startsWith('video/') ? <Video aria-hidden /> : <Bot aria-hidden />}
      {canPreview ? <span className="preview-affordance"><Eye aria-hidden />查看完整预览</span> : null}
      <span className="version">V{item.version}</span>
      <span className={`enabled-badge ${item.enabled ? 'enabled' : 'disabled'}`}>
        {item.enabled ? '已启用' : '已停用'}
      </span>
    </button>
    <div className="resource-body">
      <div className="resource-title"><div><h3>{item.name}</h3><code>{item.id}</code></div></div>
      <p>{item.description || '暂无资源说明'}</p>
      <div className="resource-meta"><Status value={item.processingStatus} /><span>{formatBytes(item.fileSize)}</span><span>{formatDate(item.createdAt)}</span></div>
      {!isVoice && item.renderBackend ? <div className="backend-note">渲染后端 · <b>{BACKEND_LABELS[item.renderBackend]}</b></div> : null}
      {item.processingStatus === 'processing'
        ? <div className="processing-note">{isVoice ? '正在注册音色，完成后将自动变为可用。' : '正在生成形象特征与基础帧，完成后将自动变为可用。'}</div>
        : item.processingStatus === 'failed'
          ? <div className="failed-note">{isVoice ? '音色注册失败，请检查任务详情、音频格式或重新上传。' : '预处理失败，请检查任务详情或重新上传符合要求的素材。'}</div>
          : item.processingCode
            ? <div className="blocked-note">处理器未配置，资源不会进入推理链路。</div>
            : null}
      <div className="resource-actions">
        <Button variant="secondary" onClick={onPreview} disabled={!canPreview}><Eye />预览</Button>
        <div>
          <Button variant="ghost" onClick={onEdit}><Pencil />编辑</Button>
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
  return <Modal
    className="preview-dialog"
    eyebrow={`ASSET PREVIEW / V${item.version}`}
    title={item.name}
    closeLabel="关闭预览"
    onClose={onClose}
  >
    <div className="asset-viewer">
      <MediaPreview src={item.previewUrl} mimeType={item.previewMimeType} alt={`${item.name}完整预览`} />
    </div>
    <div className="preview-meta">
      <span><b>文件</b>{item.fileName ?? '—'}</span>
      <span><b>类型</b>{item.mimeType ?? '—'}</span>
      <span><b>大小</b>{formatBytes(item.fileSize)}</span>
      <span><b>状态</b>{item.enabled ? '已启用' : '已停用'}</span>
      {item.renderBackend ? <span><b>渲染后端</b>{BACKEND_LABELS[item.renderBackend]}</span> : null}
    </div>
  </Modal>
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
  return <ConfirmDialog
    eyebrow={`DELETE ${item.kind.toUpperCase()}`}
    title={`删除“${item.name}”？`}
    description="删除后将立即从资源列表和预览入口隐藏。原始文件会按系统保留策略清理。"
    icon={<Trash2 aria-hidden />}
    confirmLabel="确认删除"
    pendingLabel="删除中…"
    blocker={item.external ? '内置兼容资源不能删除。' : undefined}
    error={error}
    isPending={isDeleting}
    onClose={onClose}
    onConfirm={onConfirm}
  />
}

function UploadDialog({ kind, endpoint, onClose }: { kind: ResourceKind; endpoint: string; onClose: () => void }) {
  const queryClient = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [localPreviewUrl, setLocalPreviewUrl] = useState('')
  const [renderBackend, setRenderBackend] = useState<RenderBackend>('flashhead')
  const framingHintId = useId()
  const upload = useMutation({
    mutationFn: (body: FormData) => api<ResourceItem>(endpoint, { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['resources', kind] })
      onClose()
    },
  })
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

  return <Modal
    className="upload-dialog"
    eyebrow={`CREATE ${kind.toUpperCase()}`}
    title={`创建${isVoice ? '授权音色' : '数字人形象'}`}
    closeLabel="关闭创建窗口"
    onClose={onClose}
    onSubmit={submit}
  >
    <label>资源名称<input name="name" required maxLength={160} placeholder={isVoice ? '例如：沉稳男声' : '例如：展厅讲解员'} /></label>
    <label>说明<textarea name="description" maxLength={2000} placeholder="记录素材用途、授权范围或拍摄版本" /></label>
    {!isVoice ? <label>渲染后端
      <Select
        name="renderBackend"
        label="渲染后端"
        value={renderBackend}
        options={BACKEND_UPLOAD_OPTIONS}
        describedBy={renderBackend === 'flashhead' ? framingHintId : undefined}
        onValueChange={(next) => { setRenderBackend(next); setFile(null) }}
      />
      {renderBackend === 'flashhead' ? <small id={framingHintId}>画面取景等于参考图构图；需近似 1:1、人物居中、取到胸口或腰部以上才会出现身体</small> : null}
    </label> : null}
    {isVoice ? <label>参考文本 <small>选填；填写时须与音频逐字一致</small><textarea name="referenceText" maxLength={2000} placeholder="留空将使用跨语种克隆模式" /></label> : null}
    <label className={`file-field ${file ? 'has-file' : ''}`}>
      {file ? <CheckCircle2 aria-hidden /> : <UploadCloud aria-hidden />}
      <span>{file ? file.name : `选择${isVoice ? ' WAV / FLAC / MP3 / M4A' : renderBackend === 'flashhead' ? ' PNG / JPG' : ' MP4 / WEBM / MOV / PNG / JPG'} 文件`}</span>
      {file ? <small>{formatBytes(file.size)} · 点击可重新选择</small> : <small>文件将安全上传至私有资产目录</small>}
      <input key={isVoice ? 'voice' : renderBackend} name="file" type="file" required onChange={onFileChange} accept={isVoice ? '.wav,.flac,.mp3,.m4a' : renderBackend === 'flashhead' ? '.png,.jpg,.jpeg' : '.mp4,.webm,.mov,.png,.jpg,.jpeg'} />
    </label>
    {!isVoice && file && localPreviewUrl ? (
      <div className="upload-preview">
        <MediaPreview
          src={localPreviewUrl}
          mimeType={file.type}
          alt="待上传形象预览"
          fallback={<span>该文件将在上传后按服务端识别的类型处理。</span>}
        />
      </div>
    ) : null}
    {isVoice ? <label className="checkbox"><input name="authorized" type="checkbox" value="true" required />我确认已取得该声音的合法授权</label> : null}
    {upload.isError ? <div className="login-error" role="alert">{upload.error.message}</div> : null}
    <div className="creation-note"><ShieldCheck aria-hidden /><span><b>{isVoice ? '创建后自动提交到 TTS 服务注册' : '创建后自动提交到所选渲染服务'}</b><small>{isVoice ? '参考文本留空时使用跨语种克隆；页面会自动刷新注册状态。' : 'FlashHead 仅接受 PNG/JPG；页面会自动刷新处理状态。'}</small></span></div>
    <div className="dialog-actions">
      <Button type="button" variant="secondary" onClick={onClose}>取消</Button>
      <Button type="submit" disabled={upload.isPending}>{upload.isPending ? '安全上传中…' : '上传并创建'}</Button>
    </div>
  </Modal>
}

function EditDialog({ item, kind, endpoint, onClose }: { item: ResourceItem; kind: ResourceKind; endpoint: string; onClose: () => void }) {
  const queryClient = useQueryClient()
  const [name, setName] = useState(item.name)
  const [description, setDescription] = useState(item.description)
  const save = useMutation({
    mutationFn: () =>
      api<ResourceItem>(`${endpoint}/${item.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ name: name.trim(), description: description.trim() }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['resources', kind] })
      onClose()
    },
  })
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    save.mutate()
  }
  const isVoice = kind === 'voice'

  return <Modal
    className="upload-dialog"
    eyebrow={`EDIT ${kind.toUpperCase()} / V${item.version}`}
    title={`编辑${isVoice ? '音色' : '形象'}`}
    closeLabel="关闭编辑窗口"
    onClose={onClose}
    onSubmit={submit}
  >
    <label>资源名称<input name="name" required maxLength={160} value={name} onChange={(event) => setName(event.target.value)} /></label>
    <label>说明<textarea name="description" maxLength={2000} value={description} onChange={(event) => setDescription(event.target.value)} /></label>
    <div className="preview-meta">
      <span><b>资源 ID</b>{item.id}</span>
      <span><b>文件</b>{item.fileName ?? '—'}</span>
      {item.renderBackend ? <span><b>渲染后端</b>{BACKEND_LABELS[item.renderBackend]}</span> : null}
    </div>
    {item.renderBackend ? <div className="creation-note"><ShieldCheck aria-hidden /><span><b>渲染后端与素材不可修改</b><small>如需更换后端或参考素材，请重新创建形象以保留处理记录。</small></span></div> : null}
    {save.isError ? <div className="login-error" role="alert">{save.error.message}</div> : null}
    <div className="dialog-actions">
      <Button type="button" variant="secondary" onClick={onClose}>取消</Button>
      <Button type="submit" disabled={save.isPending || name.trim().length === 0}>{save.isPending ? '保存中…' : '保存修改'}</Button>
    </div>
  </Modal>
}
