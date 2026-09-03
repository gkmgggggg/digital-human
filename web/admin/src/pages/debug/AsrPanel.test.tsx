import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DebugEvent } from '@/sse'
import { AsrPanel } from './AsrPanel'

const events = vi.hoisted(() => ({ current: [] as DebugEvent[] }))
const captured = vi.hoisted(() => ({ path: '', body: null as BodyInit | null }))

vi.mock('@/sse', () => ({
  debugStream: async function* (path: string, body: BodyInit) {
    captured.path = path
    captured.body = body
    for (const event of events.current) yield event
  },
}))

vi.mock('./pcm', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./pcm')>()),
  fileToPcm16k: async () => new Int16Array(1600),
}))

afterEach(cleanup)

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <AsrPanel />
    </QueryClientProvider>,
  )
}

describe('AsrPanel', () => {
  it('disables recording when the browser cannot capture audio', () => {
    // jsdom 没有 AudioWorklet，等同于非安全上下文的情形。
    renderPanel()
    expect(screen.getByRole('button', { name: /录音/ })).toBeDisabled()
    expect(screen.getByText(/https 或 localhost/)).toBeInTheDocument()
  })

  it('uploads decoded 16k PCM and renders the timeline', async () => {
    events.current = [
      { event: 'meta', data: { params: { sampleRate: 16000, sourceSampleRate: 48000 } } },
      { event: 'metric', data: { name: 'asr.first_final', valueMs: 640 } },
      { event: 'asr.event', data: { type: 'partial', text: '你', atMs: 300 } },
      { event: 'asr.event', data: { type: 'final', text: '你好', atMs: 640 } },
      { event: 'counters', data: { finalText: '你好', audioDurationMs: 100, rtf: 6.4 } },
    ]
    const { container } = renderPanel()
    const input = container.querySelector('input[type="file"]') as HTMLInputElement
    fireEvent.change(input, {
      target: { files: [new File(['x'], 'probe.wav', { type: 'audio/wav' })] },
    })

    await waitFor(() => expect(screen.getByText('你好')).toBeInTheDocument())
    // 时间线里也有 640 ms，指标条用 <b> 区分。
    expect(screen.getAllByText('640 ms').map((el) => el.tagName)).toContain('B')

    // 两条输入路径共用同一个接口，产物统一是 16kHz s16le。
    expect(captured.path).toBe('/debug/asr')
    const form = captured.body as FormData
    expect(form.get('sampleRate')).toBe('16000')
    expect(form.get('frameMs')).toBe('20')
    expect(form.get('realtime')).toBe('true')
    expect((form.get('file') as Blob).size).toBe(3200)
  })
})
