import type { VideoRendererStats } from '@/media/VideoRenderer'

export type LiveTalkMessageType = 'chat' | 'echo'

interface LiveTalkClientOptions {
  baseUrl: string
  video: HTMLVideoElement
  messageType?: LiveTalkMessageType
  avatar?: string
  refAudio?: string
  refText?: string
  iceServer?: string
  onConnectionChange?: (connected: boolean) => void
  onSpeakingChange?: (speaking: boolean) => void
  onTextChunk?: (text: string) => void
  onError?: (error: Error) => void
}

interface OfferAnswer {
  sdp?: string
  type?: RTCSdpType
  sessionid?: string | number
  code?: number
  msg?: string
}

interface ApiResponse<T = unknown> {
  code: number
  msg: string
  data?: T
}

interface LiveTalkEvent {
  status?: 'start' | 'end'
  text?: string
}

/**
 * LiveTalking 浏览器适配器。
 *
 * LiveTalking 把音视频同步交给 WebRTC；控制面则使用 /human、
 * /interrupt_talk 和 /is_speaking。这里把两部分封装成与现有会话 hook
 * 接近的命令式接口，避免 WebRTC 高频状态进入 React 渲染链路。
 */
export class LiveTalkClient {
  private pc: RTCPeerConnection | null = null
  private readonly remoteStream = new MediaStream()
  private sessionId: string | null = null
  private speakingTimer: number | null = null
  private statsTimer: number | null = null
  private events: EventSource | null = null
  private hasSpoken = false
  private awaitingSpeechUntil = 0
  private readonly baseUrl: string

  readonly stats: VideoRendererStats = {
    decoded: 0,
    rendered: 0,
    dropped: 0,
    queueDepth: 0,
    lastDriftMs: null,
  }

  constructor(private readonly options: LiveTalkClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/$/, '')
  }

  async connect(): Promise<string> {
    this.close()

    const pc = new RTCPeerConnection({
      iceServers: this.options.iceServer ? [{ urls: this.options.iceServer }] : undefined,
    })
    this.pc = pc
    pc.addTransceiver('video', { direction: 'recvonly' })
    pc.addTransceiver('audio', { direction: 'recvonly' })

    pc.ontrack = ({ track }) => {
      this.remoteStream.addTrack(track)
      this.options.video.srcObject = this.remoteStream
      void this.options.video.play().catch(() => {
        this.options.onError?.(new Error('浏览器阻止了数字人音视频自动播放，请再次点击画面'))
      })
    }
    pc.onconnectionstatechange = () => {
      if (pc.connectionState === 'connected') {
        this.options.onConnectionChange?.(true)
      } else if (['failed', 'disconnected', 'closed'].includes(pc.connectionState)) {
        this.options.onConnectionChange?.(false)
      }
      if (pc.connectionState === 'failed') {
        this.options.onError?.(new Error('LiveTalking WebRTC 连接失败'))
      }
    }

    await pc.setLocalDescription(await pc.createOffer())
    await waitForIceGathering(pc, 5000)
    const offer = pc.localDescription
    if (!offer) throw new Error('无法生成 LiveTalking WebRTC offer')

    const response = await fetch(`${this.baseUrl}/offer`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        sdp: offer.sdp,
        type: offer.type,
        ...(this.options.avatar ? { avatar: this.options.avatar } : {}),
        ...(this.options.refAudio ? { refaudio: this.options.refAudio } : {}),
        ...(this.options.refText ? { reftext: this.options.refText } : {}),
      }),
    })
    const answer = await readJson<OfferAnswer>(response, 'LiveTalking 会话创建失败')
    if (answer.code && answer.code !== 0) {
      throw new Error(answer.msg ?? `LiveTalking 返回错误码 ${answer.code}`)
    }
    if (!answer.sdp || !answer.type || answer.sessionid === undefined) {
      throw new Error('LiveTalking /offer 返回格式不完整')
    }

    this.sessionId = String(answer.sessionid)
    await pc.setRemoteDescription({ sdp: answer.sdp, type: answer.type })
    this.subscribeEvents(this.sessionId)
    this.startMonitoring()
    return this.sessionId
  }

  async sendText(text: string): Promise<void> {
    const sessionid = this.requireSession()
    this.options.video.muted = false
    void this.options.video.play().catch(() => {})
    this.hasSpoken = false
    this.awaitingSpeechUntil = Date.now() + 20_000
    await this.post('/human', {
      text,
      type: this.options.messageType ?? 'chat',
      interrupt: true,
      sessionid,
    })
  }

  async interrupt(): Promise<void> {
    const sessionid = this.requireSession()
    this.awaitingSpeechUntil = 0
    this.hasSpoken = false
    // WebRTC jitter buffer 由浏览器持有，不能像自建播放器一样清空；先本地静音，
    // 确保打断立即停声，下次发送内容时再恢复。
    this.options.video.muted = true
    this.options.onSpeakingChange?.(false)
    await this.post('/interrupt_talk', { sessionid })
  }

  close(): void {
    if (this.speakingTimer !== null) window.clearInterval(this.speakingTimer)
    if (this.statsTimer !== null) window.clearInterval(this.statsTimer)
    this.speakingTimer = null
    this.statsTimer = null
    this.pc?.close()
    this.pc = null
    this.events?.close()
    this.events = null
    this.remoteStream.getTracks().forEach((track) => track.stop())
    this.options.video.pause()
    this.options.video.muted = false
    this.options.video.srcObject = null
    this.sessionId = null
    this.awaitingSpeechUntil = 0
    this.hasSpoken = false
  }

  private startMonitoring(): void {
    this.speakingTimer = window.setInterval(() => void this.pollSpeaking(), 400)
    this.statsTimer = window.setInterval(() => void this.collectStats(), 500)
  }

  private subscribeEvents(sessionId: string): void {
    const events = new EventSource(
      `${this.baseUrl}/sse?${new URLSearchParams({ sessionid: sessionId })}`,
    )
    events.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data as string) as LiveTalkEvent
        if (payload.status === 'start' && payload.text) {
          this.options.onTextChunk?.(payload.text)
        }
      } catch (error) {
        this.options.onError?.(new Error(`LiveTalking 字幕事件解析失败：${toError(error).message}`))
      }
    }
    this.events = events
  }

  private async pollSpeaking(): Promise<void> {
    if (!this.sessionId) return
    try {
      const result = await this.post<boolean>('/is_speaking', { sessionid: this.sessionId })
      if (result) {
        this.hasSpoken = true
        this.options.onSpeakingChange?.(true)
      } else if (this.hasSpoken || Date.now() >= this.awaitingSpeechUntil) {
        this.hasSpoken = false
        this.awaitingSpeechUntil = 0
        this.options.onSpeakingChange?.(false)
      }
    } catch (error) {
      this.options.onError?.(toError(error))
    }
  }

  private async collectStats(): Promise<void> {
    if (!this.pc) return
    try {
      const reports = await this.pc.getStats()
      reports.forEach((report) => {
        if (report.type !== 'inbound-rtp' || report.kind !== 'video') return
        this.stats.decoded = numberStat(report, 'framesDecoded')
        this.stats.rendered = numberStat(report, 'framesRendered', this.stats.decoded)
        this.stats.dropped = numberStat(report, 'framesDropped')
        this.stats.queueDepth = 0
        const count = numberStat(report, 'jitterBufferEmittedCount')
        const delay = numberStat(report, 'jitterBufferDelay')
        this.stats.lastDriftMs = count > 0 ? (delay / count) * 1000 : null
      })
    } catch {
      // close() 与 getStats() 并发时连接可能已关闭，无需上报用户错误。
    }
  }

  private async post<T = unknown>(path: string, body: unknown): Promise<T | undefined> {
    const response = await fetch(`${this.baseUrl}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
    const payload = await readJson<ApiResponse<T>>(response, `LiveTalking ${path} 请求失败`)
    if (payload.code !== 0) throw new Error(payload.msg || `LiveTalking ${path} 返回错误`)
    return payload.data
  }

  private requireSession(): string {
    if (!this.sessionId) throw new Error('LiveTalking 会话尚未连接')
    return this.sessionId
  }
}

async function waitForIceGathering(pc: RTCPeerConnection, timeoutMs: number): Promise<void> {
  if (pc.iceGatheringState === 'complete') return
  await new Promise<void>((resolve) => {
    const timeout = window.setTimeout(done, timeoutMs)
    pc.addEventListener('icegatheringstatechange', check)

    function check() {
      if (pc.iceGatheringState === 'complete') done()
    }

    function done() {
      window.clearTimeout(timeout)
      pc.removeEventListener('icegatheringstatechange', check)
      resolve()
    }
  })
}

async function readJson<T>(response: Response, message: string): Promise<T> {
  if (!response.ok) throw new Error(`${message}（HTTP ${response.status}）`)
  try {
    return (await response.json()) as T
  } catch {
    throw new Error(`${message}：服务端未返回 JSON`)
  }
}

function numberStat(report: RTCStats, key: string, fallback = 0): number {
  const value = (report as unknown as Record<string, unknown>)[key]
  return typeof value === 'number' ? value : fallback
}

function toError(value: unknown): Error {
  return value instanceof Error ? value : new Error(String(value))
}
