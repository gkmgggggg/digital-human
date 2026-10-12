import { StrictMode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DebugEvent } from '@/sse'
import { TtsPanel } from './TtsPanel'

const events = vi.hoisted(() => ({ current: [] as DebugEvent[], requests: [] as { path: string; body: unknown }[] }))
const player = vi.hoisted(() => ({ enqueued: [] as number[] }))

vi.mock('@/sse', () => ({
  debugStream: async function* (path: string, body: string) {
    events.requests.push({ path, body: JSON.parse(body) })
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
  clients.splice(0).forEach((client) => client.clear())
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  player.enqueued = []
  events.current = []
  events.requests = []
})

const clients: QueryClient[] = []
function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })
  clients.push(client)
  // 必须带 StrictMode：它双调用 state updater，正是重复入队的复现条件。
  return render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <TtsPanel />
      </QueryClientProvider>
    </StrictMode>,
  )
}

function response(items: unknown[], status = 200) {
  return new Response(JSON.stringify(status === 200
    ? { page: 1, pageSize: 100, total: items.length, items }
    : { message: '资源加载失败' }), { status, headers: { 'Content-Type': 'application/json' } })
}

async function choose(label: string, name: RegExp) {
  fireEvent.keyDown(screen.getByRole('combobox', { name: label }), { key: 'Enter' })
  fireEvent.keyDown(await screen.findByRole('option', { name }), { key: 'Enter' })
  await waitFor(() => expect(screen.queryByRole('listbox')).not.toBeInTheDocument())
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
    await waitFor(() => expect(screen.getByRole('combobox', { name: '音色' })).toBeEnabled())
    await choose('音色', /^就绪音色/)
    fireEvent.click(screen.getByRole('button', { name: /合成并播放/ }))

    await waitFor(() => expect(screen.getByText('40 ms')).toBeInTheDocument())
    // 每包排两次就是用户听到的重音；媒体副作用不能挂在会被重放的 reducer 上。
    expect(player.enqueued).toEqual([0, 20000])
    expect(events.requests).toEqual([{ path: '/debug/tts', body: { text: '你好，我是数字人。', voiceId: 'v_ok' } }])
  })

  it('offers ready voices, keeps names and IDs separate, and clears the selection', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => response([
      { id: 'v_ok', name: '就绪音色', enabled: true, processingStatus: 'ready' },
      { id: 'v_busy', name: '处理中音色', enabled: true, processingStatus: 'processing' },
      { id: 'v_off', name: '停用音色', enabled: false, processingStatus: 'ready' },
    ]))
    renderPanel()
    const voice = screen.getByRole('combobox', { name: '音色' })
    await waitFor(() => expect(voice).toBeEnabled())
    expect(voice).toHaveTextContent('请选择音色')
    expect(screen.getByRole('button', { name: /合成并播放/ })).toBeDisabled()
    fireEvent.keyDown(voice, { key: 'Enter' })
    const option = await screen.findByRole('option', { name: /^就绪音色/ })
    expect(option).toHaveTextContent('v_ok')
    expect(screen.queryByRole('option', { name: /处理中|停用/ })).not.toBeInTheDocument()
    fireEvent.keyDown(option, { key: 'Enter' })
    await waitFor(() => expect(voice).toHaveFocus())
    expect(voice).toHaveTextContent('就绪音色')
    expect(voice).not.toHaveTextContent('v_ok')
    expect(screen.getByRole('button', { name: /合成并播放/ })).toBeEnabled()
    await choose('音色', /清除音色选择/)
    expect(voice).toHaveTextContent('请选择音色')
    expect(screen.getByRole('button', { name: /合成并播放/ })).toBeDisabled()
    expect(events.requests).toHaveLength(0)
  })

  it('disables the selector while resources load', async () => {
    let resolve!: (value: Response) => void
    vi.spyOn(globalThis, 'fetch').mockReturnValue(new Promise<Response>((done) => { resolve = done }))
    renderPanel()
    const voice = screen.getByRole('combobox', { name: '音色' })
    expect(voice).toBeDisabled()
    expect(voice).toHaveTextContent('正在加载音色')
    resolve(response([]))
    await waitFor(() => expect(voice).toHaveTextContent('暂无可用音色'))
  })

  it.each([
    { state: 'empty', status: 200, placeholder: '暂无可用音色' },
    { state: 'failed', status: 500, placeholder: '音色加载失败' },
  ])('disables selection and synthesis when the resource query is $state', async ({ status, placeholder }) => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => response([], status))
    renderPanel()
    const voice = screen.getByRole('combobox', { name: '音色' })
    await waitFor(() => expect(voice).toHaveTextContent(placeholder))
    expect(voice).toBeDisabled()
    expect(screen.getByRole('button', { name: /合成并播放/ })).toBeDisabled()
  })
})
