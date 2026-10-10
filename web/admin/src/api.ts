export interface AdminUser {
  username: string
  csrfToken: string
}

export interface Page<T> {
  page: number
  pageSize: number
  total: number
  items: T[]
}

export interface ResourceItem {
  id: string
  kind: string
  parentId: string | null
  name: string
  description: string
  enabled: boolean
  external: boolean
  processingStatus: 'ready' | 'blocked' | 'processing' | 'failed'
  processingCode: string | null
  version: number
  fileName: string | null
  mimeType: string | null
  fileSize: number | null
  checksum: string | null
  referenceText: string | null
  authorized: boolean
  renderBackend: 'musetalk' | 'flashhead' | null
  previewUrl: string | null
  previewMimeType: string | null
  createdAt: string
  updatedAt: string
}

export interface Conversation {
  id: string
  state: string
  avatarId: string
  renderBackend: string
  voiceId: string
  kbId: string
  personaVersion: number | null
  startedAt: string
  endedAt: string | null
  endReason: string | null
  errorCount: number
}

export interface ConversationTurnRecord {
  id: number
  utteranceId: string | null
  role: string
  text: string
  interrupted: boolean
  createdAt: string
}

export interface ConversationEventRecord {
  id: number
  utteranceId: string | null
  event: string
  value: string | null
  occurredAt: string
}

export interface RoundLatency {
  utteranceId: string
  inputType: 'voice' | 'text' | 'welcome' | 'unknown'
  turnIds: number[]
  status: 'in_progress' | 'completed' | 'interrupted' | 'error' | 'ended'
  baseline: { event: string; occurredAt: string } | null
  metrics: {
    stage: string
    durationMs: number | null
    cumulativeMs: number | null
    state: 'measured' | 'pending' | 'not_applicable' | 'not_collected'
  }[]
}

export interface ConversationDetail extends Conversation {
  turns: ConversationTurnRecord[]
  events: ConversationEventRecord[]
  rounds: RoundLatency[]
}

let csrfToken = ''

export function setCsrfToken(token: string) {
  csrfToken = token
}

/** 供 sse.ts 复用同一份令牌 —— 流式请求走不了 api()，但 CSRF 约定必须一致。 */
export function getCsrfToken(): string {
  return csrfToken
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string,
    readonly requestId?: string,
  ) {
    super(message)
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (!(init.body instanceof FormData) && init.body !== undefined) headers.set('Content-Type', 'application/json')
  if (init.method && !['GET', 'HEAD'].includes(init.method)) headers.set('X-CSRF-Token', csrfToken)
  const response = await fetch(`/api/admin${path}`, { ...init, headers, credentials: 'same-origin' })
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    throw new ApiError(body?.message ?? body?.detail ?? '请求失败', response.status, body?.code ?? 'REQUEST_FAILED', body?.requestId)
  }
  return body as T
}

export function formatDate(value: string | null): string {
  if (!value) return '—'
  return new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value))
}

export function formatBytes(value: number | null): string {
  if (value === null) return '—'
  if (value < 1024) return `${value} B`
  if (value < 1024 ** 2) return `${(value / 1024).toFixed(1)} KB`
  return `${(value / 1024 ** 2).toFixed(1)} MB`
}
