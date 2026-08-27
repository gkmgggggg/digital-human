/**
 * 下行 PCM 播放器 —— 系统主时钟。
 *
 * 用 AudioBufferSourceNode 精确排期，而非 MediaSource：
 * 后者的内部缓冲不可控，实时场景会引入数百毫秒延迟。
 */
import type { SyncClock } from './SyncClock'

export interface AudioPlayerOptions {
  sampleRate: number
  /** jitter buffer，太小卡顿太大延迟，需实测调优 */
  jitterMs?: number
  /** 本地输出增益，0 为静音，1 为原始音量。 */
  volume?: number
  onProgress?: (playedSamples: number) => void
}

export class AudioPlayer {
  private nextTimeSec = 0
  private scheduled = new Set<AudioBufferSourceNode>()
  private playedSamples = 0
  private receivedUntilPtsUs = -1
  private finishTargetPtsUs: number | null = null
  private finishCallback: (() => void) | null = null
  private readonly jitterSec: number
  private readonly outputGain: GainNode

  constructor(
    private readonly ctx: AudioContext,
    private readonly clock: SyncClock,
    private readonly opts: AudioPlayerOptions,
  ) {
    this.jitterSec = (opts.jitterMs ?? 100) / 1000
    this.outputGain = ctx.createGain()
    this.outputGain.gain.value = clampVolume(opts.volume ?? 1)
    this.outputGain.connect(ctx.destination)
  }

  /** 已播出的音频时长（秒），用于回报播放进度。 */
  get playedSec(): number {
    return this.playedSamples / this.opts.sampleRate
  }

  /** 排期一块 PCM（s16le mono）。 */
  enqueue(pcm: Uint8Array, ptsUs: number): void {
    const samples = pcm.byteLength >> 1
    if (samples === 0) return

    const buf = this.ctx.createBuffer(1, samples, this.opts.sampleRate)
    const ch = buf.getChannelData(0)
    const view = new DataView(pcm.buffer, pcm.byteOffset, pcm.byteLength)
    for (let i = 0; i < samples; i++) {
      ch[i] = view.getInt16(i * 2, true) / 32768
    }

    const now = this.ctx.currentTime
    if (this.nextTimeSec < now) {
      // 首块，或上一块已播完出现空档：加 jitter buffer 重新起排
      this.nextTimeSec = now + this.jitterSec
      if (!this.clock.isAnchored) {
        this.clock.anchor(ptsUs, this.nextTimeSec)
      }
    }

    const src = this.ctx.createBufferSource()
    src.buffer = buf
    src.connect(this.outputGain)
    src.start(this.nextTimeSec)
    this.scheduled.add(src)
    src.onended = () => {
      this.scheduled.delete(src)
      this.playedSamples += samples
      this.opts.onProgress?.(this.playedSamples)
      this.checkFinished()
    }

    this.nextTimeSec += buf.duration
    const endPtsUs = ptsUs + Math.round((samples * 1_000_000) / this.opts.sampleRate)
    this.receivedUntilPtsUs = Math.max(this.receivedUntilPtsUs, endPtsUs)
    this.checkFinished()
  }

  /** 正常生产完成：继续接收和播放，直到最终 PCM PTS 真正排空。 */
  finishAt(finalPtsUs: number, callback: () => void): void {
    this.finishTargetPtsUs = finalPtsUs
    this.finishCallback = callback
    this.checkFinished()
  }

  /**
   * 调节播放图的最终增益，不停止或重排已排期的音频。
   * 短斜坡可避免滑杆和静音切换时的增益瞬变爆音。
   */
  setVolume(volume: number): void {
    const gain = this.outputGain.gain
    const now = this.ctx.currentTime
    gain.cancelScheduledValues(now)
    gain.setValueAtTime(gain.value, now)
    gain.linearRampToValueAtTime(clampVolume(volume), now + 0.015)
  }

  /**
   * 立即停止全部排期音频。打断时调用。
   *
   * 必须同步完成 —— 任何 await 都会让数字人多说出半句话。
   */
  stopAll(): void {
    for (const src of this.scheduled) {
      try {
        src.onended = null
        src.stop()
      } catch {
        /* 已结束的节点 stop 会抛错，忽略 */
      }
    }
    this.scheduled.clear()
    this.nextTimeSec = 0
    this.playedSamples = 0
    this.receivedUntilPtsUs = -1
    this.finishTargetPtsUs = null
    this.finishCallback = null
    this.clock.reset()
  }

  get queuedSec(): number {
    return Math.max(0, this.nextTimeSec - this.ctx.currentTime)
  }

  private checkFinished(): void {
    if (
      this.finishTargetPtsUs === null ||
      this.receivedUntilPtsUs < this.finishTargetPtsUs ||
      this.scheduled.size > 0
    ) return
    const callback = this.finishCallback
    this.finishTargetPtsUs = null
    this.finishCallback = null
    callback?.()
  }
}

function clampVolume(volume: number): number {
  return Math.min(1, Math.max(0, volume))
}
