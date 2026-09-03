/**
 * 麦克风采集 → 16k PCM。
 *
 * echoCancellation 必须开启：否则扬声器里数字人自己的声音会绕回麦克风，
 * 触发误打断 —— 数字人会不停打断自己。这是最容易翻车的一处。
 */

/**
 * worklet 走 `?url` 由 Vite 发射成带 hash 的资源，各 app 的 `base` 会自动套用
 * （client 下是 `/assets/…`，admin 下是 `/admin/assets/…`）。
 * 不能写死 `/mic-worklet.js` —— admin 挂在 `/admin/` 下会 404。
 */
import workletUrl from './mic-worklet.js?url'

export interface AudioCaptureOptions {
  targetSampleRate: number
  frameMs: number
  onFrame: (pcm: Int16Array, ptsUs: number) => void
  onLevel?: (rms: number) => void
  /** 覆盖 worklet 地址；留空则用 Vite 发射的资源地址。 */
  workletUrl?: string
}

export class AudioCapture {
  private ctx: AudioContext | null = null
  private stream: MediaStream | null = null
  private node: AudioWorkletNode | null = null
  private sampleIndex = 0

  constructor(private readonly opts: AudioCaptureOptions) {}

  static get isSupported(): boolean {
    return (
      typeof navigator !== 'undefined' &&
      !!navigator.mediaDevices?.getUserMedia &&
      typeof AudioWorkletNode !== 'undefined'
    )
  }

  async start(): Promise<void> {
    if (!AudioCapture.isSupported) {
      throw new Error(
        '当前环境不支持麦克风采集。getUserMedia 与 AudioWorklet 均要求安全上下文：' +
          '请使用 https 或 localhost 访问。',
      )
    }

    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
        channelCount: 1,
      },
    })

    this.ctx = new AudioContext()
    await this.ctx.audioWorklet.addModule(this.opts.workletUrl ?? workletUrl)

    const source = this.ctx.createMediaStreamSource(this.stream)
    this.node = new AudioWorkletNode(this.ctx, 'mic-processor', {
      numberOfInputs: 1,
      numberOfOutputs: 0,
      processorOptions: {
        targetSampleRate: this.opts.targetSampleRate,
        frameMs: this.opts.frameMs,
      },
    })

    this.node.port.onmessage = (e: MessageEvent<Int16Array>) => {
      const pcm = e.data
      const ptsUs = Math.round((this.sampleIndex * 1e6) / this.opts.targetSampleRate)
      this.sampleIndex += pcm.length
      this.opts.onFrame(pcm, ptsUs)
      if (this.opts.onLevel) this.opts.onLevel(rms(pcm))
    }

    source.connect(this.node)
  }

  async stop(): Promise<void> {
    this.node?.port.close()
    this.node?.disconnect()
    this.node = null
    this.stream?.getTracks().forEach((t) => t.stop())
    this.stream = null
    await this.ctx?.close()
    this.ctx = null
    this.sampleIndex = 0
  }

  get isActive(): boolean {
    return this.node !== null
  }
}

function rms(pcm: Int16Array): number {
  let sum = 0
  for (let i = 0; i < pcm.length; i++) {
    const v = pcm[i]! / 32768
    sum += v * v
  }
  return Math.sqrt(sum / pcm.length)
}
