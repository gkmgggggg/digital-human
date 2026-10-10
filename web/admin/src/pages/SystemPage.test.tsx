import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ResourceItem } from '@/api'
import SystemPage from './SystemPage'

function resource(id: string, name: string, overrides: Partial<ResourceItem> = {}): ResourceItem {
  return {
    id, name, kind: 'avatar', parentId: null, description: '', enabled: true, external: false,
    processingStatus: 'ready', processingCode: null, version: 1, fileName: null, mimeType: null,
    fileSize: null, checksum: null, referenceText: null, authorized: false, renderBackend: null,
    previewUrl: null, previewMimeType: null, createdAt: '2026-10-10T00:00:00Z', updatedAt: '2026-10-10T00:00:00Z',
    ...overrides,
  }
}

const bindings = { avatarId: 'av_current', voiceId: 'vo_current', kbId: 'kb_current' }
const avatars = [
  resource('av_current', '当前形象'), resource('av_next', '新形象'),
  resource('av_disabled', '已停用形象', { enabled: false }),
  resource('av_processing', '处理中形象', { processingStatus: 'processing' }),
]
const voices = [resource('vo_current', '当前音色'), resource('vo_next', '新音色')]
const knowledge = [resource('kb_current', '当前知识库'), resource('kb_next', '新知识库')]

function mockApi({ defaults = bindings, avatarItems = avatars, voiceItems = voices, knowledgeItems = knowledge } = {}) {
  let current = defaults
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = String(input)
    let data: unknown
    if (url === '/api/admin/settings') {
      data = { runtime: { llmModel: 'qa-model' }, retention: { sessionsDays: 30, auditDays: 90 }, authConfigured: true }
    } else if (url === '/api/admin/defaults') {
      if (init?.method === 'PUT') current = JSON.parse(init.body as string)
      data = current
    } else {
      const items = url.includes('/avatars?') ? avatarItems : url.includes('/voices?') ? voiceItems : knowledgeItems
      data = { page: 1, pageSize: 100, total: items.length, items }
    }
    return new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } })
  })
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(<QueryClientProvider client={client}><SystemPage /></QueryClientProvider>)
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('system default resource selectors', () => {
  it.each([
    ['默认形象', '新形象', 'avatarId', 'av_next'],
    ['默认音色', '新音色', 'voiceId', 'vo_next'],
    ['默认知识库', '新知识库', 'kbId', 'kb_next'],
  ])('saves the ID chosen from %s while preserving other bindings', async (label, nextName, field, id) => {
    const fetchMock = mockApi()
    renderPage()
    const trigger = await screen.findByRole('combobox', { name: label })
    expect(screen.getAllByRole('combobox')).toHaveLength(3)
    expect(screen.getByRole('button', { name: '保存默认绑定' })).toBeDisabled()
    fireEvent.keyDown(trigger, { key: 'Enter' })
    const option = await screen.findByRole('option', { name: nextName })
    expect(option).toHaveTextContent(id)
    expect(screen.queryByRole('option', { name: '已停用形象' })).not.toBeInTheDocument()
    expect(screen.queryByRole('option', { name: '处理中形象' })).not.toBeInTheDocument()
    fireEvent.click(option)
    expect(trigger).toHaveTextContent(nextName)
    fireEvent.click(screen.getByRole('button', { name: '保存默认绑定' }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/admin/defaults', expect.objectContaining({
      method: 'PUT', body: JSON.stringify({ ...bindings, [field]: id }),
    })))
    await waitFor(() => expect(screen.getByRole('button', { name: '保存默认绑定' })).toBeDisabled())
  })

  it('preserves an unavailable current binding without selecting the first ready resource', async () => {
    mockApi({ defaults: { ...bindings, avatarId: 'av_missing' } })
    renderPage()
    const trigger = await screen.findByRole('combobox', { name: '默认形象' })
    expect(trigger).toHaveTextContent('av_missing')
    expect(screen.getByRole('button', { name: '保存默认绑定' })).toBeDisabled()
    fireEvent.keyDown(trigger, { key: 'Enter' })
    expect(await screen.findByRole('option', { name: 'av_missing' })).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByRole('option', { name: '新形象' })).not.toHaveAttribute('aria-disabled', 'true')
  })

  it('disables empty selectors and keeps the name of an unavailable bound resource', async () => {
    mockApi({
      defaults: { ...bindings, kbId: '' },
      voiceItems: [resource('vo_current', '当前音色', { processingStatus: 'failed' })],
      knowledgeItems: [],
    })
    renderPage()
    const voice = await screen.findByRole('combobox', { name: '默认音色' })
    expect(voice).toBeDisabled()
    expect(voice).toHaveTextContent('当前音色')
    const kb = screen.getByRole('combobox', { name: '默认知识库' })
    expect(kb).toBeDisabled()
    expect(kb).toHaveTextContent('暂无可用资源')
    expect(screen.getByRole('button', { name: '保存默认绑定' })).toBeDisabled()
  })
})
