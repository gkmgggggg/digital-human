import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ResourcesPage from './ResourcesPage'

const avatar = {
  id: 'av_demo',
  kind: 'avatar',
  parentId: null,
  name: '展厅讲解员',
  description: '正面半身素材',
  enabled: true,
  external: false,
  processingStatus: 'blocked',
  processingCode: 'PROCESSOR_NOT_CONFIGURED',
  version: 1,
  fileName: 'guide.mp4',
  mimeType: 'video/mp4',
  fileSize: 4096,
  checksum: 'checksum',
  referenceText: null,
  authorized: false,
  renderBackend: 'musetalk',
  previewUrl: '/api/admin/assets/av_demo/content',
  createdAt: '2026-08-28T08:00:00Z',
  updatedAt: '2026-08-28T08:00:00Z',
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(<QueryClientProvider client={client}><ResourcesPage kind="avatar" /></QueryClientProvider>)
}

afterEach(() => vi.restoreAllMocks())

describe('avatar resources page', () => {
  it('previews video inside the admin console', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ page: 1, pageSize: 20, total: 1, items: [avatar] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: '预览展厅讲解员' }))
    const dialog = screen.getByRole('dialog', { name: '展厅讲解员' })
    expect(dialog).toBeVisible()
    expect(dialog.querySelector('video')).toHaveAttribute('src', avatar.previewUrl)
  })

  it('confirms deletion and refreshes the resource list', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ page: 1, pageSize: 20, total: 1, items: [avatar] }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ page: 1, pageSize: 20, total: 0, items: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: '删除展厅讲解员' }))
    expect(screen.getByRole('alertdialog', { name: '删除“展厅讲解员”？' })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: '确认删除' }))

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/admin/avatars/av_demo',
      expect.objectContaining({ method: 'DELETE' }),
    ))
    expect(await screen.findByText('还没有形象资源')).toBeVisible()
  })
})
