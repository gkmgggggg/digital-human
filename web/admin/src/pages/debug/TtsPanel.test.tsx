import { StrictMode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DebugEvent } from '@/sse'
import { TtsPanel } from './TtsPanel'

const events = vi.hoisted(() => ({ current: [] as DebugEvent[] }))
const player = vi.hoisted(() => ({ enqueued: [] as number[] }))

vi.mock('@/sse', () => ({
  debugStream: async function* () {
    for (const event of events.current) yield event
  },
}))

vi.mock('@dh/shared/media', () => ({
  AudioPlayer: class {
    enqueue(_bytes: Uint8Array, ptsUs: number) {
      player.enqueued.push(ptsUs)
    }
    stopAll() {}
  },
  SyncClock: class {},
}))

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  player.enqueued = []
})

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  // 必须带 StrictMode：它双调用 state updater，正是重复入队的复现条件。
  return render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <TtsPanel />
      </QueryClientProvider>
    </StrictMode>,
  )
}

describe('TtsPanel', () => {
  it('enqueues每个音频包恰好一次', async () => {
    vi.stubGlobal(
      'AudioContext',
      class {
        resume() {}
        close() {
          return Promise.resolve()
        }
      },
    )
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify({
          page: 1,
          pageSize: 100,
          total: 1,
          items: [{ id: 'v_ok', name: '就绪音色', enabled: true, processingStatus: 'ready' }],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    )
    events.current = [
      { event: 'meta', data: { params: { sampleRate: 24000 } } },
      { event: 'tts.audio', data: { b64: 'AAAA', ptsUs: 0 } },
      { event: 'tts.audio', data: { b64: 'AAAA', ptsUs: 20000 } },
      { event: 'counters', data: { audioMs: 40, bytes: 6, rtf: 1.2 } },
    ]

    renderPanel()
    await waitFor(() => expect(screen.getByText('就绪音色 · v_ok')).toBeInTheDocument())
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'v_ok' } })
    fireEvent.click(screen.getByRole('button', { name: /合成并播放/ }))

    await waitFor(() => expect(screen.getByText('40 ms')).toBeInTheDocument())
    // 每包排两次就是用户听到的重音；媒体副作用不能挂在会被重放的 reducer 上。
    expect(player.enqueued).toEqual([0, 20000])
  })
})
