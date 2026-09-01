import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import PersonasPage from './PersonasPage'

const draft: {
  id: string
  version: number
  name: string
  systemPrompt: string
  welcomeMessage: string
  published: boolean
  createdAt: string
  publishedAt: string | null
} = {
  id: 'pv_draft',
  version: 8,
  name: '展厅接待草稿',
  systemPrompt: '你是展厅接待员。',
  welcomeMessage: '欢迎来到展厅。',
  published: false,
  createdAt: '2026-08-28T08:00:00Z',
  publishedAt: null,
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(<QueryClientProvider client={client}><PersonasPage /></QueryClientProvider>)
}

function jsonResponse(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
}

function personaPage(items = [draft], overrides: Record<string, unknown> = {}) {
  return { page: 1, pageSize: 6, total: items.length, published: null, items, ...overrides }
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('personas page', () => {
  it('loads persona versions page by page', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse(personaPage([draft], { total: 7 })))
      .mockResolvedValueOnce(jsonResponse(personaPage([{ ...draft, id: 'pv_old', version: 1 }], { page: 2, total: 7 })))
    renderPage()

    await screen.findByText('展厅接待草稿')
    expect(fetchMock.mock.calls[0][0]).toBe('/api/admin/personas?page=1&pageSize=6')
    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    await waitFor(() => expect(fetchMock.mock.calls[1][0]).toBe('/api/admin/personas?page=2&pageSize=6'))
  })

  it('edits an unpublished persona draft', async () => {
    const updated = { ...draft, name: '展厅接待正式稿' }
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse(personaPage()))
      .mockResolvedValueOnce(jsonResponse(updated))
      .mockResolvedValueOnce(jsonResponse(personaPage([updated])))
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: '编辑' }))
    fireEvent.change(screen.getByLabelText('版本名称'), { target: { value: updated.name } })
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }))

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/admin/personas/pv_draft',
      expect.objectContaining({
        method: 'PATCH',
        body: JSON.stringify({
          name: updated.name,
          systemPrompt: draft.systemPrompt,
          welcomeMessage: draft.welcomeMessage,
        }),
      }),
    ))
    expect(await screen.findByText(updated.name)).toBeVisible()
  })

  it('forks a published version instead of mutating it', async () => {
    const published = { ...draft, id: 'pv_live', published: true, publishedAt: draft.createdAt }
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse(personaPage([published], { published })))
      .mockResolvedValueOnce(jsonResponse({ ...published, id: 'pv_new', published: false }))
      .mockResolvedValueOnce(jsonResponse(personaPage([published], { published })))
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: '基于此版本编辑' }))
    expect(screen.getByRole('dialog', { name: '基于已发布版本创建草稿' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: '另存为新版本' }))

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/admin/personas',
      expect.objectContaining({ method: 'POST' }),
    ))
    expect(fetchMock).not.toHaveBeenCalledWith(
      '/api/admin/personas/pv_live',
      expect.objectContaining({ method: 'PATCH' }),
    )
  })

  it('confirms deletion and refreshes the list', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse(personaPage()))
      .mockResolvedValueOnce(jsonResponse({ ok: true }))
      .mockResolvedValueOnce(jsonResponse(personaPage([])))
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: '删除展厅接待草稿' }))
    expect(screen.getByRole('alertdialog', { name: '删除“展厅接待草稿”？' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: '确认删除' }))

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/admin/personas/pv_draft',
      expect.objectContaining({ method: 'DELETE' }),
    ))
    expect(await screen.findByText('还没有人设版本')).toBeVisible()
  })
})
