import type { ClientMessage, ServerMessage } from '../types/protocol'

type Handler = (msg: ServerMessage) => void

/**
 * 控制通道客户端。带指数退避重连。
 *
 * 与媒体通道分离，因此重连时不受媒体流影响，
 * 打断信号也不会排在大视频帧之后。
 */
export class ControlChannel {
  private ws: WebSocket | null = null
  private handlers = new Set<Handler>()
  private retry = 0
  private timer: number | null = null
  private closedByUser = false

  constructor(
    private readonly url: string,
    private readonly opts: { maxRetry?: number; onReconnect?: () => void } = {},
  ) {}

  get isOpen(): boolean {
    return this.ws?.readyState === WebSocket.OPEN
  }

  connect(): Promise<void> {
    this.closedByUser = false
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(this.url)
      this.ws = ws
      ws.onopen = () => {
        if (this.retry > 0) this.opts.onReconnect?.()
        this.retry = 0
        resolve()
      }
      ws.onerror = () => reject(new Error('控制通道连接失败'))
      ws.onclose = () => this.scheduleReconnect()
      ws.onmessage = (e) => {
        try {
          const msg = JSON.parse(e.data as string) as ServerMessage
          this.handlers.forEach((h) => h(msg))
        } catch (err) {
          console.warn('[control] 消息解析失败', err)
        }
      }
    })
  }

  private scheduleReconnect(): void {
    if (this.closedByUser) return
    const max = this.opts.maxRetry ?? 8
    if (this.retry >= max) {
      console.error('[control] 重连次数耗尽')
      return
    }
    const delay = Math.min(1000 * 2 ** this.retry, 15_000)
    this.retry += 1
    this.timer = window.setTimeout(() => void this.connect().catch(() => {}), delay)
  }

  send(msg: ClientMessage): void {
    if (!this.isOpen) {
      console.warn('[control] 通道未就绪，丢弃', msg.type)
      return
    }
    this.ws!.send(JSON.stringify(msg))
  }

  on(handler: Handler): () => void {
    this.handlers.add(handler)
    return () => this.handlers.delete(handler)
  }

  close(): void {
    this.closedByUser = true
    if (this.timer !== null) clearTimeout(this.timer)
    this.ws?.close()
    this.ws = null
  }
}
