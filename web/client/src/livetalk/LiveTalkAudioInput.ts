import { AudioCapture } from '@/media/AudioCapture'

interface LiveTalkAudioInputOptions {
  baseUrl: string
  deviceId?: string
  vadThreshold?: number
  onLevel?: (level: number) => void
  onSpeechStart?: () => void
  onTranscript: (text: string) => void
  onError?: (error: Error) => void
}

interface AsrMessage {
  text?: string
  is_final?: boolean
}

const SAMPLE_RATE = 16_000
const FRAME_MS = 20
const PRE_ROLL_FRAMES = 10
const START_VOICE_FRAMES = 3
const END_SILENCE_FRAMES = 30
const MIN_SPEECH_FRAMES = 15
const MAX_SPEECH_FRAMES = 750

/**
 * LiveTalking /api/asr 连续语音输入。
 *
 * AudioWorklet 持续产出 20ms PCM；这里用轻量能量 VAD 做自动分段。高频帧完全留在
 * 命令式对象内，不进入 React state。服务端仍按 FunASR 的 start → PCM → stop 协议
 * 接收每个话轮。
 */
export class LiveTalkAudioInput {
  private ws: WebSocket | null = null
  private capture: AudioCapture | null = null
  private preRoll: Int16Array[] = []
  private speaking = false
  private pendingResult = false
  private stopped = true
  private voiceFrames = 0
  private silenceFrames = 0
  private speechFrames = 0

  constructor(private readonly options: LiveTalkAudioInputOptions) {}

  async start(): Promise<void> {
    if (!this.stopped) return
    this.stopped = false

    try {
      const ws = await connectWebSocket(toAsrUrl(this.options.baseUrl))
      if (this.stopped) {
        ws.close()
        return
      }
      this.ws = ws
      ws.onmessage = (event) => this.handleMessage(event)
      ws.onerror = () => this.options.onError?.(new Error('LiveTalking ASR 流发生错误'))
      ws.onclose = () => {
        if (!this.stopped) this.options.onError?.(new Error('LiveTalking ASR 流已断开'))
      }

      const capture = new AudioCapture({
        deviceId: this.options.deviceId,
        targetSampleRate: SAMPLE_RATE,
        frameMs: FRAME_MS,
        onFrame: (pcm) => this.handleFrame(pcm),
        onLevel: this.options.onLevel,
      })
      this.capture = capture
      await capture.start()
    } catch (error) {
      await this.stop()
      throw toError(error)
    }
  }

  async stop(): Promise<void> {
    this.stopped = true
    await this.capture?.stop()
    this.capture = null
    this.ws?.close()
    this.ws = null
    this.resetTurn()
    this.options.onLevel?.(0)
  }

  private handleFrame(pcm: Int16Array): void {
    const ws = this.ws
    if (this.stopped || !ws || ws.readyState !== WebSocket.OPEN || this.pendingResult) return

    const voiced = rms(pcm) >= (this.options.vadThreshold ?? 0.018)
    if (!this.speaking) {
      this.preRoll.push(pcm)
      if (this.preRoll.length > PRE_ROLL_FRAMES) this.preRoll.shift()
      this.voiceFrames = voiced ? this.voiceFrames + 1 : 0

      if (this.voiceFrames >= START_VOICE_FRAMES) this.beginSpeech(ws)
      return
    }

    ws.send(pcm)
    this.speechFrames += 1
    this.silenceFrames = voiced ? 0 : this.silenceFrames + 1
    if (
      this.speechFrames >= MAX_SPEECH_FRAMES ||
      (this.speechFrames >= MIN_SPEECH_FRAMES && this.silenceFrames >= END_SILENCE_FRAMES)
    ) {
      this.endSpeech(ws)
    }
  }

  private beginSpeech(ws: WebSocket): void {
    this.speaking = true
    this.silenceFrames = 0
    this.speechFrames = this.preRoll.length
    ws.send(
      JSON.stringify({
        chunk_size: [5, 10, 5],
        wav_name: 'h5',
        is_speaking: true,
        chunk_interval: 10,
        itn: true,
        mode: '2pass',
      }),
    )
    for (const frame of this.preRoll) ws.send(frame)
    this.preRoll = []
    this.options.onSpeechStart?.()
  }

  private endSpeech(ws: WebSocket): void {
    ws.send(
      JSON.stringify({
        chunk_size: [5, 10, 5],
        wav_name: 'h5',
        is_speaking: false,
        chunk_interval: 10,
        mode: '2pass',
      }),
    )
    this.speaking = false
    this.pendingResult = true
    this.voiceFrames = 0
    this.silenceFrames = 0
    this.speechFrames = 0
  }

  private handleMessage(event: MessageEvent): void {
    try {
      const message = JSON.parse(String(event.data)) as AsrMessage
      if (!message.is_final) return
      this.pendingResult = false
      this.preRoll = []
      const text = message.text?.replace(/\s+/g, ' ').trim()
      if (text) this.options.onTranscript(text)
    } catch (error) {
      this.options.onError?.(new Error(`LiveTalking ASR 消息解析失败：${toError(error).message}`))
    }
  }

  private resetTurn(): void {
    this.preRoll = []
    this.speaking = false
    this.pendingResult = false
    this.voiceFrames = 0
    this.silenceFrames = 0
    this.speechFrames = 0
  }
}

function toAsrUrl(baseUrl: string): string {
  const base = baseUrl.replace(/\/$/, '')
  const url = new URL(`${base}/api/asr`, location.href)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return url.toString()
}

function connectWebSocket(url: string): Promise<WebSocket> {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url)
    ws.onopen = () => resolve(ws)
    ws.onerror = () => {
      ws.close()
      reject(new Error('无法连接 LiveTalking ASR WebSocket'))
    }
  })
}

function rms(pcm: Int16Array): number {
  let sum = 0
  for (let i = 0; i < pcm.length; i++) {
    const value = pcm[i]! / 32768
    sum += value * value
  }
  return Math.sqrt(sum / pcm.length)
}

function toError(value: unknown): Error {
  return value instanceof Error ? value : new Error(String(value))
}
