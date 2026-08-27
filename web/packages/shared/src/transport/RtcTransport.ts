import { decodeFrame, encodeFrame, FrameType, type MediaFrame } from '../types/framing'
import type { Transport } from './Transport'

const GENERATION_BYTES = 4
const MAX_PENDING_FRAMES = 64
const MAX_UPLINK_BUFFER_BYTES = 64 * 1024

/** WebRTC 双 DataChannel 媒体传输。控制和信令不进入媒体通道。 */
export class RtcTransport implements Transport {
  private pc: RTCPeerConnection | null = null
  private audio: RTCDataChannel | null = null
  private video: RTCDataChannel | null = null
  private frameHandler: ((frame: MediaFrame) => void) | null = null
  private closeHandler: ((reason: string) => void) | null = null
  private expectedGeneration: number | null = null
  private generationFloor = 0
  private pending = new Map<number, MediaFrame[]>()
  private closedByUser = false

  constructor(
    private readonly baseUrl: string,
    private readonly iceServers: RTCIceServer[] = [],
  ) {}

  static get isSupported(): boolean {
    return typeof RTCPeerConnection !== 'undefined'
  }

  get isOpen(): boolean {
    return (
      this.pc?.connectionState === 'connected' &&
      this.audio?.readyState === 'open' &&
      this.video?.readyState === 'open'
    )
  }

  async connect(sessionId: string): Promise<void> {
    const pc = new RTCPeerConnection({ iceServers: this.iceServers })
    const audio = pc.createDataChannel('audio', {
      ordered: true,
      maxPacketLifeTime: 300,
    })
    const video = pc.createDataChannel('video', {
      ordered: true,
      maxPacketLifeTime: 300,
    })
    audio.binaryType = 'arraybuffer'
    video.binaryType = 'arraybuffer'
    audio.onmessage = (event) => this.handleDownlink(event.data)
    video.onmessage = (event) => this.handleDownlink(event.data)
    this.pc = pc
    this.audio = audio
    this.video = video
    this.closedByUser = false

    pc.onconnectionstatechange = () => {
      if (!this.closedByUser && ['failed', 'disconnected', 'closed'].includes(pc.connectionState)) {
        this.closeHandler?.(`WebRTC ${pc.connectionState}`)
      }
    }

    const offer = await pc.createOffer()
    await pc.setLocalDescription(offer)
    await waitForIceGathering(pc, 5000)
    if (!pc.localDescription) throw new Error('WebRTC offer 创建失败')

    const response = await fetch(`${this.baseUrl}/api/webrtc/offer/${sessionId}`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        sdp: pc.localDescription.sdp,
        type: pc.localDescription.type,
      }),
    })
    if (!response.ok) {
      throw new Error(`WebRTC 信令失败 (${response.status})`)
    }
    const answer = (await response.json()) as RTCSessionDescriptionInit
    await pc.setRemoteDescription(answer)
    await waitForOpen(pc, audio, video, 10_000)
  }

  sendMicAudio(pcm: Int16Array, ptsUs: number): void {
    if (
      this.audio?.readyState !== 'open' ||
      this.audio.bufferedAmount > MAX_UPLINK_BUFFER_BYTES
    ) return
    const bytes = new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength)
    this.audio.send(encodeFrame(FrameType.MIC_AUDIO, ptsUs, bytes))
  }

  acceptGeneration(generation: number): void {
    this.expectedGeneration = generation
    this.generationFloor = generation
    for (const [candidate] of this.pending) {
      if (candidate !== generation) this.pending.delete(candidate)
    }
    const frames = this.pending.get(generation) ?? []
    this.pending.delete(generation)
    for (const frame of frames) this.frameHandler?.(frame)
  }

  rejectGeneration(): void {
    if (this.expectedGeneration !== null) {
      this.generationFloor = this.expectedGeneration + 1
    }
    this.expectedGeneration = null
    this.pending.clear()
  }

  onFrame(handler: (frame: MediaFrame) => void): void {
    this.frameHandler = handler
  }

  onClose(handler: (reason: string) => void): void {
    this.closeHandler = handler
  }

  close(): void {
    this.closedByUser = true
    this.pending.clear()
    this.expectedGeneration = null
    this.audio?.close()
    this.video?.close()
    this.pc?.close()
    this.audio = null
    this.video = null
    this.pc = null
  }

  private handleDownlink(data: unknown): void {
    if (!(data instanceof ArrayBuffer) || data.byteLength < GENERATION_BYTES) return
    try {
      const generation = new DataView(data).getUint32(0, false)
      if (generation < this.generationFloor) return
      const frame = decodeFrame(data.slice(GENERATION_BYTES))
      if (generation === this.expectedGeneration) {
        this.frameHandler?.(frame)
        return
      }
      const frames = this.pending.get(generation) ?? []
      if (frames.length < MAX_PENDING_FRAMES) frames.push(frame)
      this.pending.set(generation, frames)
    } catch (error) {
      console.warn('[media] WebRTC 帧解析失败', error)
    }
  }
}

function waitForIceGathering(pc: RTCPeerConnection, timeoutMs: number): Promise<void> {
  if (pc.iceGatheringState === 'complete') return Promise.resolve()
  return waitForEvent(pc, 'icegatheringstatechange', timeoutMs, () =>
    pc.iceGatheringState === 'complete',
  )
}

function waitForOpen(
  pc: RTCPeerConnection,
  audio: RTCDataChannel,
  video: RTCDataChannel,
  timeoutMs: number,
): Promise<void> {
  const ready = () =>
    pc.connectionState === 'connected' &&
    audio.readyState === 'open' &&
    video.readyState === 'open'
  if (ready()) return Promise.resolve()
  return new Promise((resolve, reject) => {
    const timeout = window.setTimeout(() => finish(new Error('WebRTC 连接超时')), timeoutMs)
    const onChange = () => {
      if (ready()) finish()
      else if (pc.connectionState === 'failed') finish(new Error('WebRTC 连接失败'))
    }
    const finish = (error?: Error) => {
      clearTimeout(timeout)
      pc.removeEventListener('connectionstatechange', onChange)
      audio.removeEventListener('open', onChange)
      video.removeEventListener('open', onChange)
      if (error) reject(error)
      else resolve()
    }
    pc.addEventListener('connectionstatechange', onChange)
    audio.addEventListener('open', onChange)
    video.addEventListener('open', onChange)
  })
}

function waitForEvent(
  target: EventTarget,
  event: string,
  timeoutMs: number,
  done: () => boolean,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const timeout = window.setTimeout(() => finish(new Error('ICE candidate 收集超时')), timeoutMs)
    const listener = () => {
      if (done()) finish()
    }
    const finish = (error?: Error) => {
      clearTimeout(timeout)
      target.removeEventListener(event, listener)
      if (error) reject(error)
      else resolve()
    }
    target.addEventListener(event, listener)
  })
}
