/**
 * 调试端点的 SSE 客户端。
 *
 * 不能用 EventSource：它只发 GET，也不允许自定义请求头，带不了 CSRF 令牌。
 * 所以手写 fetch + ReadableStream 的解析，鉴权与错误约定与 api() 保持同构。
 */
import { ApiError, getCsrfToken } from '@/api'

export interface DebugEvent<T = any> {
  event: string
  data: T
}

/**
 * 向 `/api/admin{path}` 发一次流式请求，逐条产出解析后的事件。
 *
 * 前置失败（401/403/404/409/413/422）在这里抛 ApiError，与普通 admin 请求一致；
 * 但流一旦开始 HTTP 状态就是 200，中途失败会以 `error` 事件出现在流里 ——
 * 调用方两层都要处理。
 */
export async function* debugStream(
  path: string,
  body: BodyInit,
  signal: AbortSignal,
): AsyncGenerator<DebugEvent> {
  const headers = new Headers()
  if (!(body instanceof FormData)) headers.set('Content-Type', 'application/json')
  headers.set('X-CSRF-Token', getCsrfToken())

  const response = await fetch(`/api/admin${path}`, {
    method: 'POST',
    headers,
    body,
    signal,
    credentials: 'same-origin',
  })

  if (!response.ok) {
    const failure = await response.json().catch(() => null)
    throw new ApiError(
      failure?.message ?? failure?.detail ?? '请求失败',
      response.status,
      failure?.code ?? 'REQUEST_FAILED',
      failure?.requestId,
    )
  }
  if (!response.body) throw new ApiError('响应没有可读流', response.status, 'NO_STREAM')

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''

  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      // stream: true 是必须的 —— 多字节 UTF-8 字符可能被切在两个 chunk 之间。
      buffer += decoder.decode(value, { stream: true })
      let split = buffer.indexOf('\n\n')
      while (split !== -1) {
        const parsed = parseBlock(buffer.slice(0, split))
        buffer = buffer.slice(split + 2)
        if (parsed) yield parsed
        split = buffer.indexOf('\n\n')
      }
    }
    const tail = parseBlock(buffer)
    if (tail) yield tail
  } finally {
    // 提前 break 时必须主动放开连接，否则后端的取消路径不会被触发。
    await reader.cancel().catch(() => undefined)
  }
}

function parseBlock(block: string): DebugEvent | null {
  let event = ''
  const data: string[] = []
  for (const line of block.split('\n')) {
    // 注释行是心跳，忽略。
    if (!line || line.startsWith(':')) continue
    if (line.startsWith('event:')) event = line.slice(6).trim()
    else if (line.startsWith('data:')) data.push(line.slice(5).trim())
  }
  if (!event || data.length === 0) return null
  try {
    return { event, data: JSON.parse(data.join('\n')) }
  } catch {
    return null
  }
}
