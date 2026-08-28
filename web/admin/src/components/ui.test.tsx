import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { EmptyState, Status } from './ui'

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
})
