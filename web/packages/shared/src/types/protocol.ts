/**
 * 控制通道协议 v0.5 —— 与后端 dh_app/models/messages.py 一一对应。
 *
 * 后续接入 openapi-typescript 自动生成后，本文件改为生成产物，
 * 现阶段手写以便前后端并行开发。CI 需校验二者未漂移。
 */

export type SessionState = 'idle' | 'listening' | 'thinking' | 'speaking'

export interface WebRTCIceServer {
  urls: string | string[]
  username?: string
  credential?: string
}

// ── 客户端 → 服务端 ──
export type ClientMessage =
  | { type: 'session.start'; avatarId?: string; voiceId?: string; kbId?: string }
  | { type: 'text.input'; text: string }
  | { type: 'interrupt' }
  | { type: 'playback.progress'; utteranceId: string; spokenChars: number }
  | { type: 'playback.finished'; utteranceId: string }
  | { type: 'session.end' }

// ── 服务端 → 客户端 ──
export type ServerMessage =
  | {
      type: 'session.ready'
      sessionId: string
      audioSampleRate: number
      micSampleRate: number
      transport: 'webrtc'
      iceServers: WebRTCIceServer[]
    }
  | { type: 'asr.partial'; text: string }
  | { type: 'asr.final'; text: string }
  | { type: 'llm.delta'; text: string }
  | { type: 'assistant.text'; text: string; source: 'welcome' }
  | { type: 'state'; value: SessionState }
  | { type: 'media.start'; mediaGeneration: number }
  | { type: 'speak.start'; utteranceId: string; mediaGeneration: number }
  | { type: 'speak.stop'; utteranceId: string; reason: 'finished'; finalPtsUs: number }
  | { type: 'speak.stop'; utteranceId: string; reason: 'interrupted'; finalPtsUs?: never }
  | { type: 'error'; code: ErrorCode; msg: string }

export type ErrorCode =
  | 'ASR_TIMEOUT'
  | 'LLM_TIMEOUT'
  | 'RENDER_BUSY'
  | 'SESSION_EXPIRED'
  | 'CONTENT_BLOCKED'
  | 'BAD_MESSAGE'

export type ServerMessageOf<T extends ServerMessage['type']> = Extract<ServerMessage, { type: T }>
