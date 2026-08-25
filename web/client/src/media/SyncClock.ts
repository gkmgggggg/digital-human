/**
 * 音视频同步时钟。
 *
 * WebRTC 靠 RTP timestamp + RTCP SR 自动完成同步，WebSocket 方案必须自己做。
 * 见 docs/architecture/system-specification.md §3.2。
 *
 * 策略：**音频为主时钟**。音频一旦排期就必须按时播完，否则会听到爆音；
 * 视频则可以等待或丢弃 —— 人对声音断续远比对画面卡顿敏感。
 */

export interface SyncConfig {
  /** 视频早于音频超过此值则等待 */
  aheadToleranceMs: number
  /** 视频晚于音频超过此值则丢帧追赶 */
  behindToleranceMs: number
}

export const DEFAULT_SYNC: SyncConfig = {
  aheadToleranceMs: 40,
  behindToleranceMs: 80,
}

export type FrameDecision = 'render' | 'wait' | 'drop'

export class SyncClock {
  /** 音频时间轴原点：媒体 pts 0 对应的 AudioContext.currentTime */
  private originSec: number | null = null

  constructor(
    private readonly ctx: AudioContext,
    private readonly cfg: SyncConfig = DEFAULT_SYNC,
  ) {}

  /** 首个音频块排期时调用，建立媒体时间与音频硬件时钟的映射 */
  anchor(firstPtsUs: number, scheduledAtSec: number): void {
    this.originSec = scheduledAtSec - firstPtsUs / 1e6
  }

  get isAnchored(): boolean {
    return this.originSec !== null
  }

  /** 重锚。打断后新一轮发言需重建映射。 */
  reset(): void {
    this.originSec = null
  }

  /** 当前音频播放位置（媒体时间轴，微秒）。未锚定时返回 null。 */
  nowUs(): number | null {
    if (this.originSec === null) return null
    return Math.round((this.ctx.currentTime - this.originSec) * 1e6)
  }

  /**
   * 判断一帧视频此刻该如何处理。
   *
   * 未锚定时一律 render —— 说明音频还没来，此时不该卡住画面。
   */
  decide(framePtsUs: number): FrameDecision {
    const now = this.nowUs()
    if (now === null) return 'render'
    const driftMs = (framePtsUs - now) / 1000
    if (driftMs > this.cfg.aheadToleranceMs) return 'wait'
    if (driftMs < -this.cfg.behindToleranceMs) return 'drop'
    return 'render'
  }

  /** 当前漂移，正值表示视频超前。用于延迟 HUD。 */
  driftMs(framePtsUs: number): number | null {
    const now = this.nowUs()
    return now === null ? null : (framePtsUs - now) / 1000
  }
}
