import type { FrameTypeValue, MediaFrame } from '../types/framing'

/**
 * 浏览器媒体传输抽象。
 */
export interface Transport {
  connect(sessionId: string): Promise<void>
  /** 发送上行麦克风 PCM */
  sendMicAudio(pcm: Int16Array, ptsUs: number): void
  /** 下行媒体帧回调 */
  onFrame(handler: (frame: MediaFrame) => void): void
  onClose(handler: (reason: string) => void): void
  /** 只接收当前发言代际，隔离打断前已进入 SCTP 的迟到媒体。 */
  acceptGeneration(generation: number): void
  rejectGeneration(): void
  close(): void
  readonly isOpen: boolean
}

export type FrameHandler = (frame: MediaFrame) => void
export type { FrameTypeValue, MediaFrame }
