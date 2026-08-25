/**
 * 麦克风采集 → 16k PCM。
 *
 * echoCancellation 必须开启：否则扬声器里数字人自己的声音会绕回麦克风，
 * 触发误打断 —— 数字人会不停打断自己。这是最容易翻车的一处。
 */
export interface AudioCaptureOptions {
  deviceId?: string
  targetSampleRate: number
  frameMs: number
  onFrame: (pcm: Int16Array, ptsUs: number) => void
  onLevel?: (rms: number) => void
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
        ...(this.opts.deviceId ? { deviceId: { exact: this.opts.deviceId } } : {}),
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
        // 不强制 channelCount=1：部分 Realtek/USB 设备把麦克风放在第二声道，
        // 浏览器或驱动若错误截取第一声道，会在进入 Worklet 前就变成全零。
        // mic-worklet 会从设备实际提供的声道中选择有效输入并输出单声道 PCM。
      },
    })

    this.ctx = new AudioContext()
    // WebRTC 协商和权限确认都是异步操作，执行到这里时最初的点击手势可能已经失效，
    // Chrome 会让新建的 AudioContext 停在 suspended。显式恢复后 Worklet 才会拉取输入帧。
    await this.ctx.resume()
    await this.ctx.audioWorklet.addModule('/mic-worklet.js')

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
