import type { FrameTypeValue, MediaFrame } from '../types/framing'

/**
 * 媒体传输抽象。M1 用 WebSocket，M2+ 可换 WebRTC 而不改动上层。
 * 见 docs/architecture/system-specification.md §7.4。
 */
export interface Transport {
  connect(sessionId: string): Promise<void>
  /** 发送上行麦克风 PCM */
  sendMicAudio(pcm: Int16Array, ptsUs: number): void
  /** 下行媒体帧回调 */
  onFrame(handler: (frame: MediaFrame) => void): void
  onClose(handler: (reason: string) => void): void
  close(): void
  readonly isOpen: boolean
}

export type FrameHandler = (frame: MediaFrame) => void
export type { FrameTypeValue, MediaFrame }
