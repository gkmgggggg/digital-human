import { create } from 'zustand'
import type { SessionState } from '@dh/shared'

interface SessionStore {
  sessionId: string | null
  state: SessionState
  connected: boolean
  /** 当前用户语音字幕；partial 持续覆盖，final 保留到下一轮或会话结束 */
  partial: string
  /** 当前数字人回复的累积文本 */
  reply: string
  utteranceId: string | null
  error: string | null
  micLevel: number

  setSession: (id: string | null) => void
  setState: (s: SessionState) => void
  setConnected: (b: boolean) => void
  setPartial: (t: string) => void
  appendReply: (t: string) => void
  startUtterance: (id: string) => void
  endUtterance: () => void
  setError: (e: string | null) => void
  setMicLevel: (l: number) => void
  reset: () => void
}

export const useSession = create<SessionStore>((set) => ({
  sessionId: null,
  state: 'idle',
  connected: false,
  partial: '',
  reply: '',
  utteranceId: null,
  error: null,
  micLevel: 0,

  setSession: (id) => set({ sessionId: id }),
  setState: (s) => set({ state: s }),
  setConnected: (b) => set({ connected: b }),
  setPartial: (t) => set({ partial: t }),
  appendReply: (t) => set((s) => ({ reply: s.reply + t })),
  startUtterance: (id) => set({ utteranceId: id, reply: '' }),
  endUtterance: () => set({ utteranceId: null }),
  setError: (e) => set({ error: e }),
  setMicLevel: (l) => set({ micLevel: l }),
  reset: () =>
    set({
      sessionId: null,
      state: 'idle',
      connected: false,
      partial: '',
      reply: '',
      utteranceId: null,
      error: null,
      micLevel: 0,
    }),
}))

// 开发期调试钩子：可在控制台直接驱动 UI 状态，
// 便于在推理链路尚未接通时验证各状态的视觉表现。
if (import.meta.env.DEV) {
  ;(window as unknown as { __dh: unknown }).__dh = useSession
}
