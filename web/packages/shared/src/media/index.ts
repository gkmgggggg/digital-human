/**
 * 实时媒体链路的浏览器侧构件，由对话客户端与管理后台自测页共用。
 *
 * 刻意不并入根导出（`@dh/shared`）：VideoRenderer 依赖 WebCodecs 全局类型，
 * 走根导出会让所有消费者的类型图被迫拉进这些声明。按需从 `@dh/shared/media` 取。
 */
export { SyncClock, DEFAULT_SYNC } from './SyncClock'
export type { SyncConfig, FrameDecision } from './SyncClock'
export { AudioPlayer } from './AudioPlayer'
export type { AudioPlayerOptions } from './AudioPlayer'
export { VideoRenderer } from './VideoRenderer'
export type { VideoRendererStats } from './VideoRenderer'
export { AudioCapture } from './AudioCapture'
export type { AudioCaptureOptions } from './AudioCapture'
