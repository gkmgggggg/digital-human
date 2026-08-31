import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ConfirmDialog, EmptyState, MediaPreview, Modal, Pager, QueryState, SearchBox, Status } from './ui'

afterEach(cleanup)

describe('admin UI primitives', () => {
  it('translates operational state without relying on color alone', () => {
    render(<Status value="blocked" />)
    expect(screen.getByText('待接入')).toBeVisible()
    expect(screen.getByText('待接入')).toHaveClass('status-warning')
  })

  it('renders an accessible empty state', () => {
    render(<EmptyState title="暂无会话" description="完成一次对话后会显示在这里" />)
    expect(screen.getByRole('heading', { name: '暂无会话' })).toBeVisible()
    expect(screen.getByText('完成一次对话后会显示在这里')).toBeVisible()
  })

  it('centers pager controls and guards both page boundaries', () => {
    const onChange = vi.fn()
    const { container, rerender } = render(<Pager page={1} pageSize={12} total={25} onChange={onChange} />)
    expect(container.querySelector('.pager-page')?.textContent).toBe('1/3')
    expect(screen.getByRole('button', { name: '上一页' })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    expect(onChange).toHaveBeenCalledWith(2)

    rerender(<Pager page={3} pageSize={12} total={25} onChange={onChange} />)
    expect(screen.getByRole('button', { name: '下一页' })).toBeDisabled()
    expect(screen.getByRole('navigation', { name: '分页' })).toHaveTextContent('第 25–25 条 · 共 25 条')
  })

  it('hides itself when everything fits on one page', () => {
    const { container } = render(<Pager page={1} pageSize={12} total={12} onChange={() => {}} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('labels the modal, closes on overlay click and on Escape', () => {
    const onClose = vi.fn()
    const { container } = render(<Modal eyebrow="ASSET PREVIEW" title="展厅讲解员" onClose={onClose}><p>正文</p></Modal>)
    expect(screen.getByRole('dialog', { name: '展厅讲解员' })).toHaveAttribute('aria-modal', 'true')

    fireEvent.click(screen.getByRole('button', { name: '关闭弹窗' }))
    fireEvent.mouseDown(container.querySelector('.dialog-layer') as Element)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledTimes(3)
  })

  it('keeps the modal open when the panel itself is clicked', () => {
    const onClose = vi.fn()
    render(<Modal title="展厅讲解员" onClose={onClose}><p>正文</p></Modal>)
    fireEvent.mouseDown(screen.getByRole('dialog', { name: '展厅讲解员' }))
    expect(onClose).not.toHaveBeenCalled()
  })

  it('blocks confirmation when the resource cannot be removed', () => {
    const onConfirm = vi.fn()
    render(
      <ConfirmDialog
        title="删除“默认形象”？"
        description="删除后将立即隐藏。"
        blocker="内置兼容资源不能删除。"
        confirmLabel="确认删除"
        onClose={() => {}}
        onConfirm={onConfirm}
      />,
    )
    const dialog = screen.getByRole('alertdialog', { name: '删除“默认形象”？' })
    expect(dialog).toHaveTextContent('删除后将立即隐藏。')
    expect(screen.getByRole('button', { name: '确认删除' })).toBeDisabled()
    expect(onConfirm).not.toHaveBeenCalled()
  })

  it('walks the query ladder from loading to empty to data', () => {
    const empty = { title: '暂无资源', description: '创建后显示在这里' }
    const view = (query: Parameters<typeof QueryState<{ items: string[] }>>[0]['query']) =>
      <QueryState query={query} empty={empty}>{(data) => <ul>{data.items.map((item) => <li key={item}>{item}</li>)}</ul>}</QueryState>

    const { rerender } = render(view({ isPending: true, isError: false, error: null, data: undefined }))
    expect(screen.getByText('正在读取数据')).toBeVisible()

    rerender(view({ isPending: false, isError: true, error: new Error('后端不可用'), data: undefined }))
    expect(screen.getByText('后端不可用')).toBeVisible()

    rerender(view({ isPending: false, isError: false, error: null, data: { items: [] } }))
    expect(screen.getByRole('heading', { name: '暂无资源' })).toBeVisible()

    rerender(view({ isPending: false, isError: false, error: null, data: { items: ['展厅讲解员'] } }))
    expect(screen.getByText('展厅讲解员')).toBeVisible()
  })

  it('reports search input as plain text', () => {
    const onChange = vi.fn()
    render(<SearchBox value="" placeholder="搜索形象名称或 ID" onChange={onChange} />)
    fireEvent.change(screen.getByLabelText('搜索形象名称或 ID'), { target: { value: 'av_demo' } })
    expect(onChange).toHaveBeenCalledWith('av_demo')
  })

  it('picks the media element from the MIME type and falls back otherwise', () => {
    const { container, rerender } = render(<MediaPreview src="/asset" mimeType="video/mp4" alt="形象预览" />)
    expect(container.querySelector('video')).toHaveAttribute('src', '/asset')

    rerender(<MediaPreview src="/asset" mimeType="audio/wav" alt="音色预览" />)
    expect(container.querySelector('audio')).toHaveAttribute('src', '/asset')

    rerender(<MediaPreview src="/asset" mimeType="application/pdf" alt="文档" />)
    expect(screen.getByText('该素材无法在浏览器中预览')).toBeVisible()
  })
})
