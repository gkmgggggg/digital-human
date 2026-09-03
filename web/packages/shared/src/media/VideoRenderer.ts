/// <reference types="dom-webcodecs" />
/**
 * WebCodecs 硬解 H.264 → Canvas。
 *
 * 不用 <video> + MSE：MSE 需 fMP4 封装且内部缓冲不可控，会引入 300ms~1s 延迟。
 * WebCodecs 直接喂 NAL，延迟约 30~60ms。见 docs/architecture/system-specification.md §3.1。
 *
 * 三斜线引用是必需的：admin 的 tsconfig 写了显式 `types` 数组，
 * 会关闭 @types 的自动包含，本文件在 admin 的 program 里会丢 VideoDecoder 等全局。
 */
import { SyncClock } from './SyncClock'

export interface VideoRendererStats {
  decoded: number
  rendered: number
  dropped: number
  queueDepth: number
  lastDriftMs: number | null
}

export class VideoRenderer {
  private decoder: VideoDecoder | null = null
  private queue: VideoFrame[] = []
  private rafId: number | null = null
  private ctx2d: CanvasRenderingContext2D | null = null
  private configured = false
  private description: Uint8Array | null = null
  // Baseline Level 5.1。level 只是解码能力声明，声明高不影响低分辨率流，
  // 而锁在 3.1（1280x720）会让竖屏 1080x1920 形象无法解码。
  private codec = 'avc1.42E033'
  private needsKeyFrame = true
  readonly stats: VideoRendererStats = {
    decoded: 0, rendered: 0, dropped: 0, queueDepth: 0, lastDriftMs: null,
  }

  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly clock: SyncClock,
    private readonly onError?: (e: Error) => void,
  ) {
    this.ctx2d = canvas.getContext('2d', { alpha: false })
  }

  static get isSupported(): boolean {
    return typeof window !== 'undefined' && 'VideoDecoder' in window
  }

  /** 用服务端下发的 SPS/PPS 初始化解码器。必须在首个视频帧之前调用。 */
  configure(description: Uint8Array, codec = 'avc1.42E033'): void {
    this.close()
    this.description = description.slice()
    this.codec = codec
    this.createDecoder()
  }

  private createDecoder(): void {
    const decoder = new VideoDecoder({
      output: (frame) => this.onDecoded(frame),
      error: (e) => {
        this.onError?.(e instanceof Error ? e : new Error(String(e)))
      },
    })
    decoder.configure({
      codec: this.codec,
      description: this.description && this.description.byteLength > 0
        ? this.description
        : undefined,
      optimizeForLatency: true,
    })
    this.decoder = decoder
    this.configured = true
    this.needsKeyFrame = true
    this.startLoop()
  }

  get isConfigured(): boolean {
    return this.configured
  }

  decode(nal: Uint8Array, ptsUs: number, isKey: boolean): void {
    if (!this.decoder || this.decoder.state !== 'configured') return
    // configure/reset 后 WebCodecs 强制要求首帧为关键帧。打断时控制与媒体走不同
    // 通道，旧 delta 可能晚到；恢复 IDR 也可能被部分可靠传输丢弃，因此持续门禁到
    // 真正提交关键帧为止。
    if (this.needsKeyFrame && !isKey) return
    try {
      this.decoder.decode(
        new EncodedVideoChunk({
          type: isKey ? 'key' : 'delta',
          timestamp: ptsUs,
          data: nal,
        }),
      )
      if (isKey) this.needsKeyFrame = false
    } catch (e) {
      this.needsKeyFrame = true
      this.onError?.(e instanceof Error ? e : new Error(String(e)))
    }
  }

  private onDecoded(frame: VideoFrame): void {
    if (!this.clock.isVideoAnchored) this.clock.anchorVideo(frame.timestamp)
    this.stats.decoded += 1
    this.queue.push(frame)
    this.stats.queueDepth = this.queue.length
  }

  private startLoop(): void {
    if (this.rafId !== null) return
    const tick = () => {
      this.drainQueue()
      this.rafId = requestAnimationFrame(tick)
    }
    this.rafId = requestAnimationFrame(tick)
  }

  /**
   * 按同步时钟处理待渲染帧。
   *
   * 关键：一次 rAF 内可能要连续丢弃多帧才能追上音频，
   * 因此用循环而非只看队首一帧。
   */
  private drainQueue(): void {
    while (this.queue.length > 0) {
      const frame = this.queue[0]!
      const decision = this.clock.decide(frame.timestamp)
      this.stats.lastDriftMs = this.clock.driftMs(frame.timestamp)

      if (decision === 'wait') break

      this.queue.shift()
      if (decision === 'drop') {
        frame.close()
        this.stats.dropped += 1
        continue
      }

      this.paint(frame)
      frame.close()
      this.stats.rendered += 1
      break
    }
    this.stats.queueDepth = this.queue.length
  }

  private paint(frame: VideoFrame): void {
    if (!this.ctx2d) return
    if (this.canvas.width !== frame.displayWidth || this.canvas.height !== frame.displayHeight) {
      this.canvas.width = frame.displayWidth
      this.canvas.height = frame.displayHeight
    }
    this.ctx2d.drawImage(frame, 0, 0)
  }

  /** 打断：清空待渲染帧并复位解码器，保留配置等待新的 IDR。 */
  reset(): void {
    for (const f of this.queue) f.close()
    this.queue = []
    this.stats.queueDepth = 0
    if (this.description !== null) {
      try {
        if (this.decoder && this.decoder.state !== 'closed') this.decoder.close()
        this.decoder = null
        this.configured = false
        this.createDecoder()
      } catch { /* 忽略 */ }
    }
  }

  close(): void {
    if (this.rafId !== null) {
      cancelAnimationFrame(this.rafId)
      this.rafId = null
    }
    for (const f of this.queue) f.close()
    this.queue = []
    if (this.decoder && this.decoder.state !== 'closed') {
      try { this.decoder.close() } catch { /* 忽略 */ }
    }
    this.decoder = null
    this.configured = false
    this.needsKeyFrame = true
  }
}
