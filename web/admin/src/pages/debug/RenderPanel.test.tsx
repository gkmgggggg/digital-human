import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { RenderPanel } from './RenderPanel'

const requests = vi.hoisted(() => [] as { path: string; body: unknown }[])
vi.mock('@/sse', () => ({ debugStream: async function* (path: string, body: string) {
  requests.push({ path, body: JSON.parse(body) })
} }))
vi.mock('@dh/shared/media', () => ({
  AudioPlayer: class { stopAll() {} },
  SyncClock: class { resetAll() {} },
  VideoRenderer: class {
    static get isSupported() { return 'VideoDecoder' in window }
    stats = { decoded: 0, rendered: 0, dropped: 0, queueDepth: 0, lastDriftMs: null }
    close() {}
  },
}))

afterEach(() => {
  cleanup()
  clients.splice(0).forEach((client) => client.clear())
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  requests.length = 0
})

const clients: QueryClient[] = []
function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })
  clients.push(client)
  return render(
    <QueryClientProvider client={client}>
      <RenderPanel />
    </QueryClientProvider>,
  )
}

async function choose(label: string, name: RegExp) {
  fireEvent.keyDown(screen.getByRole('combobox', { name: label }), { key: 'Enter' })
  fireEvent.keyDown(await screen.findByRole('option', { name }), { key: 'Enter' })
  await waitFor(() => expect(screen.queryByRole('listbox')).not.toBeInTheDocument())
}

function jsonResponse(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('RenderPanel', () => {
  it('refuses to run without WebCodecs instead of failing silently', () => {
    // jsdom 没有 VideoDecoder，正是不支持 WebCodecs 的浏览器的情形。
    renderPanel()
    expect(screen.getByText(/不支持 WebCodecs/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /开始渲染/ })).not.toBeInTheDocument()
  })

  it('offers only enabled and ready avatars', async () => {
    vi.stubGlobal('VideoDecoder', class {})
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input)
      if (url.includes('/avatars'))
        return jsonResponse({
          page: 1,
          pageSize: 100,
          total: 3,
          items: [
            { id: 'av_ok', name: '就绪形象', enabled: true, processingStatus: 'ready', renderBackend: 'flashhead' },
            { id: 'av_busy', name: '处理中', enabled: true, processingStatus: 'processing', renderBackend: 'musetalk' },
            { id: 'av_off', name: '已停用', enabled: false, processingStatus: 'ready', renderBackend: 'musetalk' },
          ],
        })
      return jsonResponse({ page: 1, pageSize: 100, total: 0, items: [] })
    })

    renderPanel()
    const avatar = screen.getByRole('combobox', { name: '形象' })
    await waitFor(() => expect(avatar).toBeEnabled())
    expect(avatar).toHaveTextContent('请选择形象')
    fireEvent.keyDown(avatar, { key: 'Enter' })
    const option = await screen.findByRole('option', { name: /^就绪形象/ })
    expect(option).toHaveTextContent('av_ok · SoulX-FlashHead Lite')
    expect(screen.queryByRole('option', { name: /处理中|已停用/ })).not.toBeInTheDocument()
    fireEvent.keyDown(option, { key: 'Escape' })
    await waitFor(() => expect(avatar).toHaveFocus())
    expect(screen.getByRole('combobox', { name: '音色' })).toBeDisabled()
    expect(screen.getByRole('combobox', { name: '音色' })).toHaveTextContent('暂无可用音色')
  })

  it('switches drive modes, preserves selected resources, and submits the original IDs and fields', async () => {
    vi.stubGlobal('VideoDecoder', class {})
    vi.stubGlobal('AudioContext', class { resume() {} close() { return Promise.resolve() } })
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => jsonResponse({
      page: 1, pageSize: 100, total: 1,
      items: String(input).includes('/avatars')
        ? [{ id: 'av_ok', name: '就绪形象', enabled: true, processingStatus: 'ready', renderBackend: 'musetalk' }]
        : [{ id: 'v_ok', name: '就绪音色', enabled: true, processingStatus: 'ready' }],
    }))
    renderPanel()
    const start = screen.getByRole('button', { name: /开始渲染/ })
    expect(start).toBeDisabled()
    await waitFor(() => expect(screen.getByRole('combobox', { name: '形象' })).toBeEnabled())
    await choose('形象', /^就绪形象/)
    expect(start).toBeDisabled()
    await choose('音色', /^就绪音色/)
    fireEvent.click(start)
    await waitFor(() => expect(start).toBeEnabled())
    expect(requests).toEqual([{ path: '/debug/render', body: { avatarId: 'av_ok', source: 'tts', text: '你好，我是数字人。', voiceId: 'v_ok' } }])
    await choose('驱动方式', /静音驱动/)
    expect(screen.queryByRole('combobox', { name: '音色' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('驱动文本')).not.toBeInTheDocument()
    fireEvent.change(screen.getByRole('spinbutton', { name: '静音时长（秒）' }), { target: { value: '3.5' } })
    fireEvent.click(start)
    await waitFor(() => expect(start).toBeEnabled())
    expect(requests.at(-1)).toEqual({ path: '/debug/render', body: { avatarId: 'av_ok', source: 'silence', silenceSeconds: 3.5 } })
    await choose('驱动方式', /TTS 驱动/)
    expect(screen.getByRole('combobox', { name: '音色' })).toHaveTextContent('就绪音色')
    await choose('音色', /清除音色选择/)
    expect(start).toBeDisabled()
    await choose('驱动方式', /静音驱动/)
    expect(start).toBeEnabled()
    await choose('形象', /清除形象选择/)
    expect(start).toBeDisabled()
    expect(screen.getByRole('combobox', { name: '形象' })).toHaveTextContent('请选择形象')
  })

  it('disables resource selectors in an empty result while leaving drive modes available', async () => {
    vi.stubGlobal('VideoDecoder', class {})
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => jsonResponse({ page: 1, pageSize: 100, total: 0, items: [] }))
    renderPanel()
    await waitFor(() => expect(screen.getByRole('combobox', { name: '形象' })).toHaveTextContent('暂无可用形象'))
    expect(screen.getByRole('combobox', { name: '形象' })).toBeDisabled()
    expect(screen.getByRole('combobox', { name: '音色' })).toBeDisabled()
    expect(screen.getByRole('combobox', { name: '驱动方式' })).toBeEnabled()
    expect(screen.getByRole('button', { name: /开始渲染/ })).toBeDisabled()
  })
})
