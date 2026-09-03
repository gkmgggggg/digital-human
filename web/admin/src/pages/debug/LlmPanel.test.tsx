import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DebugEvent } from '@/sse'
import { LlmPanel } from './LlmPanel'

const events = vi.hoisted(() => ({ current: [] as DebugEvent[] }))

vi.mock('@/sse', () => ({
  debugStream: async function* () {
    for (const event of events.current) yield event
  },
}))

afterEach(cleanup)

describe('LlmPanel', () => {
  it('accumulates deltas and shows the first-token metric', async () => {
    events.current = [
      { event: 'meta', data: { endpoint: 'http://llm/v1', params: { model: 'Qwen3-14B-AWQ', enableThinking: false, speechConstraintsInjected: false } } },
      { event: 'metric', data: { name: 'llm.first_token', valueMs: 182 } },
      { event: 'llm.delta', data: { text: '你' } },
      { event: 'llm.delta', data: { text: '好' } },
      { event: 'counters', data: { text: '你好', chars: 2, charsPerSec: 11.1 } },
    ]
    render(<LlmPanel />)
    fireEvent.click(screen.getByRole('button', { name: /开始测试/ }))

    await waitFor(() => expect(screen.getByText('你好')).toBeInTheDocument())
    expect(screen.getByText('182 ms')).toBeInTheDocument()
    expect(screen.getByText('Qwen3-14B-AWQ')).toBeInTheDocument()
    expect(screen.getByText('未注入（不限长）')).toBeInTheDocument()
  })

  it('surfaces an in-stream error event', async () => {
    events.current = [
      { event: 'meta', data: { endpoint: '', params: {} } },
      { event: 'error', data: { code: 'DOWNSTREAM_FAILED', message: '大模型连接超时' } },
    ]
    render(<LlmPanel />)
    fireEvent.click(screen.getByRole('button', { name: /开始测试/ }))
    await waitFor(() => expect(screen.getByText('大模型连接超时')).toBeInTheDocument())
  })
})
