import { useState } from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Modal, Select } from './ui'

afterEach(cleanup)

const options = [
  { value: 'flashhead', label: 'SoulX-FlashHead Lite', description: '参考图驱动' },
  { value: 'blocked', label: '不可用后端', disabled: true },
  { value: 'musetalk', label: 'MuseTalk', description: '视频模板驱动' },
]

function FormSelect({ onClose }: { onClose?: () => void }) {
  const [value, setValue] = useState('flashhead')
  const selector = <Select label="渲染后端" name="renderBackend" value={value} options={options} onValueChange={setValue} />
  return onClose
    ? <Modal title="创建形象" onClose={onClose} onSubmit={(event) => event.preventDefault()}>{selector}</Modal>
    : <form aria-label="创建形象">{selector}</form>
}

describe('admin Select', () => {
  it('selects with the keyboard, skips disabled options and writes the form value', async () => {
    render(<FormSelect />)
    const trigger = screen.getByRole('combobox', { name: '渲染后端' })
    fireEvent.keyDown(trigger, { key: 'Enter' })
    const selected = await screen.findByRole('option', { name: /SoulX/ })
    await waitFor(() => expect(selected).toHaveFocus())
    fireEvent.keyDown(selected, { key: 'ArrowDown' })
    const next = screen.getByRole('option', { name: /MuseTalk/ })
    await waitFor(() => expect(next).toHaveFocus())
    fireEvent.keyDown(next, { key: 'Enter' })
    await waitFor(() => expect(screen.queryByRole('listbox')).not.toBeInTheDocument())
    expect(trigger).toHaveTextContent('MuseTalk')
    expect(trigger).not.toHaveTextContent('视频模板驱动')
    expect(new FormData(screen.getByRole('form') as HTMLFormElement).get('renderBackend')).toBe('musetalk')
    await waitFor(() => expect(trigger).toHaveFocus())
  })

  it('closes the dropdown before its enclosing modal on Escape', async () => {
    const onClose = vi.fn()
    render(<FormSelect onClose={onClose} />)
    const trigger = screen.getByRole('combobox', { name: '渲染后端' })
    fireEvent.keyDown(trigger, { key: 'Enter' })
    const option = await screen.findByRole('option', { name: /SoulX/ })
    fireEvent.keyDown(option, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('listbox')).not.toBeInTheDocument())
    expect(onClose).not.toHaveBeenCalled()
    await waitFor(() => expect(trigger).toHaveFocus())
    fireEvent.keyDown(trigger, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledOnce()
  })
})
