import { create } from 'zustand'
import type { SessionState } from '@dh/shared'

interface SessionStore {
  sessionId: string | null
  state: SessionState
  connected: boolean
  /** 当前用户语音字幕；partial 持续覆盖，final 保留到下一轮或会话结束 */
  partial: string
  /** 已随音频实际播放进度展示的数字人回复 */
  reply: string
  /** LLM 已生成但不一定已经播放的完整回复缓存 */
  fullReply: string
  utteranceId: string | null
  error: string | null
  micLevel: number

  setSession: (id: string | null) => void
  setState: (s: SessionState) => void
  setConnected: (b: boolean) => void
  setPartial: (t: string) => void
  beginReply: () => void
  appendReply: (t: string) => void
  revealReply: (spokenChars: number) => void
  revealFullReply: () => void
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
  fullReply: '',
  utteranceId: null,
  error: null,
  micLevel: 0,

  setSession: (id) => set({ sessionId: id }),
  setState: (s) => set({ state: s }),
  setConnected: (b) => set({ connected: b }),
  setPartial: (t) => set({ partial: t }),
  beginReply: () => set({ reply: '', fullReply: '', utteranceId: null }),
  appendReply: (t) => set((s) => ({ fullReply: s.fullReply + t })),
  revealReply: (spokenChars) =>
    set((s) => {
      const nextReply = takeTextChars(s.fullReply, spokenChars)
      return nextReply === s.reply ? s : { reply: nextReply }
    }),
  revealFullReply: () => set((s) => (s.reply === s.fullReply ? s : { reply: s.fullReply })),
  startUtterance: (id) => set({ utteranceId: id }),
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
      fullReply: '',
      utteranceId: null,
      error: null,
      micLevel: 0,
    }),
}))

/** JavaScript 的 string.length 会把部分 emoji 计为两个字符；按 Unicode 字符截取以匹配后端。 */
function takeTextChars(text: string, count: number): string {
  if (count <= 0) return ''
  return Array.from(text).slice(0, count).join('')
}

// 开发期调试钩子：可在控制台直接驱动 UI 状态，
// 便于在推理链路尚未接通时验证各状态的视觉表现。
if (import.meta.env.DEV) {
  ;(window as unknown as { __dh: unknown }).__dh = useSession
}
