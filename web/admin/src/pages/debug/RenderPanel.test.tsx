import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { RenderPanel } from './RenderPanel'

vi.mock('@/sse', () => ({ debugStream: async function* () {} }))

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <RenderPanel />
    </QueryClientProvider>,
  )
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
    await waitFor(() => expect(screen.getByText('就绪形象 · flashhead')).toBeInTheDocument())
    expect(screen.queryByText(/处理中/)).not.toBeInTheDocument()
    expect(screen.queryByText(/已停用/)).not.toBeInTheDocument()
    vi.unstubAllGlobals()
  })
})
