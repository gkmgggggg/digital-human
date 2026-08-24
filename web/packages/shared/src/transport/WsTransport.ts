import { FrameType, decodeFrame, encodeFrame, type MediaFrame } from '../types/framing'
import type { Transport } from './Transport'

/** WebSocket 媒体传输（M1 实现）。 */
export class WsTransport implements Transport {
  private ws: WebSocket | null = null
  private frameHandler: ((f: MediaFrame) => void) | null = null
  private closeHandler: ((reason: string) => void) | null = null

  constructor(private readonly baseUrl: string) {}

  get isOpen(): boolean {
    return this.ws?.readyState === WebSocket.OPEN
  }

  connect(sessionId: string): Promise<void> {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(`${this.baseUrl}/ws/media/${sessionId}`)
      ws.binaryType = 'arraybuffer'
      this.ws = ws

      ws.onopen = () => resolve()
      ws.onerror = () => reject(new Error('媒体通道连接失败'))
      ws.onclose = (e) => this.closeHandler?.(e.reason || `code ${e.code}`)
      ws.onmessage = (e) => {
        if (!(e.data instanceof ArrayBuffer)) return
        try {
          this.frameHandler?.(decodeFrame(e.data))
        } catch (err) {
          // 单帧损坏不应中断整条通道
          console.warn('[media] 帧解析失败', err)
        }
      }
    })
  }

  sendMicAudio(pcm: Int16Array, ptsUs: number): void {
    if (!this.isOpen) return
    const bytes = new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength)
    this.ws!.send(encodeFrame(FrameType.MIC_AUDIO, ptsUs, bytes))
  }

  onFrame(handler: (f: MediaFrame) => void): void {
    this.frameHandler = handler
  }

  onClose(handler: (reason: string) => void): void {
    this.closeHandler = handler
  }

  close(): void {
    this.ws?.close()
    this.ws = null
  }
}
