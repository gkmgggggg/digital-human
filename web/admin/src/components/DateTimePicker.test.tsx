import { useState } from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DateTimePicker } from './DateTimePicker'
import { Modal } from './ui'

afterEach(cleanup)

function Picker({ initial = '2026-10-10T09:30', onClose }: { initial?: string; onClose?: () => void }) {
  const [value, setValue] = useState(initial)
  const picker = <><DateTimePicker label="开始时间" value={value} onChange={setValue} /><output aria-label="筛选时间">{value}</output></>
  return onClose ? <Modal title="时间筛选" onClose={onClose}>{picker}</Modal> : picker
}

describe('admin DateTimePicker', () => {
  it('keeps minutes when changing days and months, and updates time separately', async () => {
    render(<Picker />)
    fireEvent.click(screen.getByRole('button', { name: '开始时间' }))
    const selected = await screen.findByRole('button', { name: /2026年10月10日.*已选择/ })
    await waitFor(() => expect(selected).toHaveFocus())
    fireEvent.keyDown(selected, { key: 'ArrowRight' })
    const next = screen.getByRole('button', { name: /2026年10月11日/ })
    await waitFor(() => expect(next).toHaveFocus())
    fireEvent.click(next)
    expect(screen.getByLabelText('筛选时间')).toHaveTextContent('2026-10-11T09:30')
    fireEvent.change(screen.getByLabelText('开始时间的时分'), { target: { value: '18:45' } })
    fireEvent.click(screen.getByRole('button', { name: '下个月' }))
    fireEvent.click(screen.getByRole('button', { name: /2026年11月12日/ }))
    expect(screen.getByLabelText('筛选时间')).toHaveTextContent('2026-11-12T18:45')
    fireEvent.click(screen.getByRole('button', { name: '确定' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByRole('button', { name: '开始时间' })).toHaveTextContent('2026/11/12 18:45')
    expect(screen.getByRole('button', { name: '开始时间' })).toHaveAccessibleDescription('2026/11/12 18:45')
  })

  it('clears the full datetime, disables time until a day is chosen, and defaults to midnight', async () => {
    render(<Picker />)
    const trigger = screen.getByRole('button', { name: '开始时间' })
    fireEvent.click(trigger)
    fireEvent.click(await screen.findByRole('button', { name: '清除' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByLabelText('筛选时间')).toBeEmptyDOMElement()
    expect(trigger).toHaveTextContent('不限')
    await waitFor(() => expect(trigger).toHaveFocus())
    fireEvent.click(trigger)
    expect(await screen.findByLabelText('开始时间的时分')).toBeDisabled()
    expect(screen.getByRole('button', { name: '清除' })).toBeDisabled()
    const day = screen.getAllByRole('button').find((button) => button.classList.contains('rdp-day_button'))!
    fireEvent.click(day)
    expect(screen.getByLabelText('筛选时间').textContent).toMatch(/^\d{4}-\d{2}-\d{2}T00:00$/)
    expect(screen.getByLabelText('开始时间的时分')).toBeEnabled()
    fireEvent.change(screen.getByLabelText('开始时间的时分'), { target: { value: '' } })
    expect(screen.getByLabelText('筛选时间').textContent).toMatch(/T00:00$/)
  })

  it('handles Escape before an enclosing modal and restores trigger focus', async () => {
    const onClose = vi.fn()
    render(<Picker onClose={onClose} />)
    const trigger = screen.getByRole('button', { name: '开始时间' })
    fireEvent.click(trigger)
    const selected = await screen.findByRole('button', { name: /2026年10月10日.*已选择/ })
    fireEvent.keyDown(selected, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByLabelText('开始时间的时分')).not.toBeInTheDocument())
    expect(onClose).not.toHaveBeenCalled()
    await waitFor(() => expect(trigger).toHaveFocus())
    fireEvent.keyDown(trigger, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledOnce()
  })
})
