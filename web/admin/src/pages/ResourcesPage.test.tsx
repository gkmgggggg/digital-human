import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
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
  previewMimeType: 'video/mp4',
  createdAt: '2026-08-28T08:00:00Z',
  updatedAt: '2026-08-28T08:00:00Z',
}

function renderPage(kind: 'avatar' | 'voice' = 'avatar') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(<QueryClientProvider client={client}><ResourcesPage kind={kind} /></QueryClientProvider>)
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('voice resources page', () => {
  const voice = {
    ...avatar,
    id: 'vo_demo',
    kind: 'voice',
    name: '沉稳男声',
    fileName: 'voice.wav',
    mimeType: 'audio/wav',
    renderBackend: null,
    processingStatus: 'ready',
    processingCode: null,
  }

  it('keeps the voice empty state independent of the avatar backend default', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse({ page: 1, pageSize: 12, total: 0, items: [] }))
    renderPage('voice')
    expect(await screen.findByText('还没有音色资源')).toBeVisible()
    expect(screen.queryByRole('combobox', { name: '按渲染后端筛选' })).not.toBeInTheDocument()
  })

  it('uses server pagination for voices', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse({ page: 1, pageSize: 12, total: 13, items: [voice] }))
      .mockResolvedValueOnce(jsonResponse({ page: 2, pageSize: 12, total: 13, items: [voice] }))
    renderPage('voice')

    await screen.findByText('沉稳男声')
    expect(fetchMock.mock.calls[0][0]).toBe('/api/admin/voices?page=1&pageSize=12')
    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    await waitFor(() => expect(fetchMock.mock.calls[1][0]).toBe('/api/admin/voices?page=2&pageSize=12'))
  })

  it('allows creating a voice without reference text', async () => {
    vi.stubGlobal('URL', {
      ...URL,
      createObjectURL: vi.fn(() => 'blob:voice-preview'),
      revokeObjectURL: vi.fn(),
    })
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse({ page: 1, pageSize: 12, total: 0, items: [] }))
      .mockResolvedValueOnce(jsonResponse(voice))
      .mockResolvedValueOnce(jsonResponse({ page: 1, pageSize: 12, total: 1, items: [voice] }))
    renderPage('voice')

    fireEvent.click(await screen.findByRole('button', { name: '创建音色' }))
    fireEvent.change(screen.getByLabelText('资源名称'), { target: { value: '沉稳男声' } })
    fireEvent.change(screen.getByLabelText(/选择 WAV/), {
      target: { files: [new File(['voice'], 'voice.wav', { type: 'audio/wav' })] },
    })
    fireEvent.click(screen.getByLabelText('我确认已取得该声音的合法授权'))
    fireEvent.submit(screen.getByRole('dialog', { name: '创建授权音色' }))

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3))
    const request = fetchMock.mock.calls[1][1]
    expect(request?.body).toBeInstanceOf(FormData)
    expect((request?.body as FormData).get('referenceText')).toBe('')
  })
})

function jsonResponse(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
}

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
    expect(await screen.findByText('没有符合条件的资源')).toBeVisible()
  })

  it('filters by render backend and resets to the first page', async () => {
    const flashhead = { ...avatar, id: 'av_flash', name: '参考图形象', renderBackend: 'flashhead' }
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse({ page: 1, pageSize: 12, total: 25, items: [flashhead] }))
      .mockResolvedValueOnce(jsonResponse({ page: 2, pageSize: 12, total: 25, items: [flashhead] }))
      .mockResolvedValueOnce(jsonResponse({ page: 1, pageSize: 12, total: 1, items: [avatar] }))
    renderPage()

    await screen.findByText('参考图形象')
    expect(screen.getByRole('combobox', { name: '按渲染后端筛选' })).toHaveTextContent('SoulX-FlashHead Lite')
    expect(fetchMock.mock.calls[0][0]).toBe('/api/admin/avatars?page=1&pageSize=12&renderBackend=flashhead')
    const pager = screen.getByRole('navigation', { name: '分页' })
    expect(pager).toHaveTextContent('第 1–12 条 · 共 25 条')
    expect(pager.querySelector('.pager-page')?.textContent).toBe('1/3')

    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    await waitFor(() => expect(fetchMock.mock.calls[1][0]).toBe('/api/admin/avatars?page=2&pageSize=12&renderBackend=flashhead'))

    fireEvent.keyDown(screen.getByRole('combobox', { name: '按渲染后端筛选' }), { key: 'Enter' })
    fireEvent.click(await screen.findByRole('option', { name: /MuseTalk/ }))
    await waitFor(() => expect(fetchMock.mock.calls[2][0]).toBe('/api/admin/avatars?page=1&pageSize=12&renderBackend=musetalk'))
    expect(await screen.findByText('展厅讲解员')).toBeVisible()
  })

  it('can show all backends without a backend query parameter', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async () =>
      jsonResponse({ page: 1, pageSize: 12, total: 0, items: [] }),
    )
    renderPage()
    await screen.findByText('没有符合条件的资源')
    fireEvent.keyDown(screen.getByRole('combobox', { name: '按渲染后端筛选' }), { key: 'Enter' })
    fireEvent.click(await screen.findByRole('option', { name: '全部渲染后端' }))
    await waitFor(() => expect(fetchMock.mock.calls[1][0]).toBe('/api/admin/avatars?page=1&pageSize=12'))
    expect(await screen.findByText('还没有形象资源')).toBeVisible()
  })

  it('defaults creation to FlashHead and submits the selected backend', async () => {
    vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:avatar-preview'), revokeObjectURL: vi.fn() })
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse({ page: 1, pageSize: 12, total: 0, items: [] }))
      .mockResolvedValueOnce(jsonResponse(avatar))
      .mockResolvedValueOnce(jsonResponse({ page: 1, pageSize: 12, total: 0, items: [] }))
    renderPage()
    await screen.findByText('没有符合条件的资源')
    fireEvent.click(screen.getByRole('button', { name: '创建形象' }))
    expect(screen.getByRole('combobox', { name: '渲染后端' })).toHaveTextContent('SoulX-FlashHead Lite')
    const fileInput = screen.getByLabelText(/选择 PNG/) as HTMLInputElement
    expect(fileInput).toHaveAttribute('accept', '.png,.jpg,.jpeg')
    fireEvent.change(screen.getByLabelText('资源名称'), { target: { value: '参考图形象' } })
    fireEvent.change(fileInput, { target: { files: [new File(['image'], 'avatar.png', { type: 'image/png' })] } })
    fireEvent.submit(screen.getByRole('dialog', { name: '创建数字人形象' }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3))
    expect((fetchMock.mock.calls[1][1]?.body as FormData).get('renderBackend')).toBe('flashhead')
  })

  it('clears the file and releases its preview when changing the creation backend', async () => {
    const revoke = vi.fn()
    vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:avatar-preview'), revokeObjectURL: revoke })
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse({ page: 1, pageSize: 12, total: 0, items: [] }))
    renderPage()
    fireEvent.click(screen.getByRole('button', { name: '创建形象' }))
    const input = screen.getByLabelText(/选择 PNG/) as HTMLInputElement
    fireEvent.change(input, { target: { files: [new File(['image'], 'avatar.png', { type: 'image/png' })] } })
    expect(await screen.findByAltText('待上传形象预览')).toHaveAttribute('src', 'blob:avatar-preview')

    fireEvent.keyDown(screen.getByRole('combobox', { name: '渲染后端' }), { key: 'Enter' })
    fireEvent.click(await screen.findByRole('option', { name: /MuseTalk/ }))
    const nextInput = screen.getByLabelText(/选择 MP4/) as HTMLInputElement
    expect(nextInput).not.toBe(input)
    expect(nextInput.files).toHaveLength(0)
    expect(nextInput).toBeRequired()
    expect(screen.queryByAltText('待上传形象预览')).not.toBeInTheDocument()
    expect(revoke).toHaveBeenCalledWith('blob:avatar-preview')
    expect(new FormData(screen.getByRole('dialog', { name: '创建数字人形象' }) as HTMLFormElement).get('renderBackend')).toBe('musetalk')
  })

  it('edits the avatar name and description', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse({ page: 1, pageSize: 12, total: 1, items: [avatar] }))
      .mockResolvedValueOnce(jsonResponse({ ...avatar, name: '新名称' }))
      .mockResolvedValueOnce(jsonResponse({ page: 1, pageSize: 12, total: 1, items: [{ ...avatar, name: '新名称' }] }))
    renderPage()

    fireEvent.click(await screen.findByRole('button', { name: '编辑' }))
    const nameInput = screen.getByLabelText('资源名称')
    fireEvent.change(nameInput, { target: { value: '新名称' } })
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }))

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/admin/avatars/av_demo',
      expect.objectContaining({
        method: 'PATCH',
        body: JSON.stringify({ name: '新名称', description: '正面半身素材' }),
      }),
    ))
    expect(await screen.findByText('新名称')).toBeVisible()
  })
  it('previews a built-in resource whose asset lives in the inference service', async () => {
    const builtin = {
      ...avatar,
      id: 'default',
      name: '默认形象',
      external: true,
      processingStatus: 'ready',
      processingCode: null,
      fileName: null,
      mimeType: null,
      fileSize: null,
      previewUrl: '/api/admin/assets/default/content',
      previewMimeType: 'image/*',
    }
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      jsonResponse({ page: 1, pageSize: 20, total: 1, items: [builtin] }),
    )
    renderPage()

    const trigger = await screen.findByRole('button', { name: '预览默认形象' })
    expect(trigger).not.toBeDisabled()
    fireEvent.click(trigger)
    const dialog = screen.getByRole('dialog', { name: '默认形象' })
    expect(dialog.querySelector('img')).toHaveAttribute('src', builtin.previewUrl)
  })
})
