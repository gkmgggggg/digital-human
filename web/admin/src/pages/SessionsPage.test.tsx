import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ConversationDetail, RoundLatency } from '@/api'
import SessionsPage, { SessionContent } from './SessionsPage'

const round: RoundLatency = {
  utteranceId: 'u_text', inputType: 'text', turnIds: [1, 2], status: 'completed',
  baseline: { event: 'input_received', occurredAt: '2026-10-10T08:00:00Z' },
  metrics: [
    { stage: 'asr_final', durationMs: null, cumulativeMs: null, state: 'not_applicable' },
    { stage: 'llm_first_delta', durationMs: 0, cumulativeMs: 10, state: 'measured' },
    { stage: 'render_first_video', durationMs: null, cumulativeMs: null, state: 'not_collected' },
  ],
}
const detail: ConversationDetail = {
  id: 's_example', state: 'ended', avatarId: 'avatar', renderBackend: 'musetalk',
  voiceId: 'voice', kbId: 'kb', personaVersion: null, startedAt: '2026-10-10T08:00:00Z',
  endedAt: '2026-10-10T08:01:00Z', endReason: 'client.end', errorCount: 0,
  turns: [
    { id: 1, utteranceId: 'u_text', role: 'user', text: '测试提问', interrupted: false, createdAt: '2026-10-10T08:00:00Z' },
    { id: 2, utteranceId: 'u_text', role: 'assistant', text: '测试回答', interrupted: false, createdAt: '2026-10-10T08:00:01Z' },
  ],
  events: [{ id: 1, utteranceId: 'u_text', event: 'speaking_started', value: null, occurredAt: '2026-10-10T08:00:00Z' }],
  rounds: [round],
}

const clients: QueryClient[] = []
function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })
  clients.push(client)
  return render(<QueryClientProvider client={client}><SessionsPage /></QueryClientProvider>)
}
function response(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
}
function mockSessions(getDetail: () => ConversationDetail) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
    if (String(input).startsWith('/api/admin/sessions?')) {
      return response({ page: 1, pageSize: 20, total: 1, items: [detail] })
    }
    return response(getDetail())
  })
}
async function flush() {
  await act(async () => { await vi.advanceTimersByTimeAsync(0) })
}
function detailRequests(mock: ReturnType<typeof mockSessions>) {
  return mock.mock.calls.filter(([input]) => String(input) === '/api/admin/sessions/s_example')
}

afterEach(() => {
  cleanup()
  clients.splice(0).forEach((client) => client.clear())
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('session round latency', () => {
  it('places text and both latency columns in the same round and preserves zero', () => {
    render(<SessionContent detail={detail} />)
    const section = within(screen.getByRole('region', { name: '第 1 轮对话' }))
    expect(section.getByText('测试提问')).toBeVisible()
    expect(section.getByText('测试回答')).toBeVisible()
    expect(section.getByText('累计起点：有效文本收到')).toBeVisible()
    const table = within(section.getByRole('table', { name: '第 1 轮延迟（毫秒）' }))
    expect(table.getByRole('cell', { name: '0 ms' })).toBeVisible()
    expect(table.getByRole('cell', { name: '10 ms' })).toBeVisible()
    expect(table.getAllByText('不适用')).toHaveLength(2)
    expect(table.getAllByText('未采集')).toHaveLength(2)
    expect(screen.getByText('合成启动')).toBeVisible()
    expect(screen.queryByText('开始发声')).not.toBeInTheDocument()
  })

  it('keeps legacy and unassociated text and shows welcome and interruption separately', () => {
    render(<SessionContent detail={{
      ...detail,
      turns: [...detail.turns, { ...detail.turns[0], id: 3, utteranceId: null, text: '未关联历史文本' }],
      rounds: [
        { ...round, inputType: 'unknown', baseline: null },
        { ...round, utteranceId: 'u_welcome', inputType: 'welcome', turnIds: [], status: 'interrupted', baseline: { ...round.baseline!, event: 'welcome_started' } },
      ],
    }} />)
    expect(screen.getByText('累计起点未采集（旧记录不回填）')).toBeVisible()
    expect(screen.getByText('未关联历史文本')).toBeVisible()
    const welcome = within(screen.getByRole('region', { name: '第 2 轮对话' }))
    expect(welcome.getByText('欢迎语')).toBeVisible()
    expect(welcome.getByText('已打断')).toBeVisible()
    expect(welcome.getByText('累计起点：欢迎语启动')).toBeVisible()
  })

  it('shows pending outputs while a missing voice baseline remains uncollected', () => {
    render(<SessionContent detail={{ ...detail, rounds: [{
      ...round, inputType: 'voice', status: 'in_progress', baseline: null,
      metrics: [{ stage: 'render_first_video', durationMs: null, cumulativeMs: null, state: 'pending' }],
    }] }} />)
    expect(screen.getByText('累计起点未采集')).toBeVisible()
    expect(screen.getByText('等待中')).toBeVisible()
    expect(screen.getByText('未采集')).toBeVisible()
  })

  it('shows an empty transcript without dropping the original timeline', () => {
    render(<SessionContent detail={{ ...detail, turns: [], rounds: [] }} />)
    expect(screen.getByText('暂无对话记录')).toBeVisible()
    expect(screen.getByText('合成启动')).toBeVisible()
  })

  it('refreshes running detail every five seconds and stops after it ends', async () => {
    vi.useFakeTimers()
    let calls = 0
    const mock = mockSessions(() => ++calls === 1 ? { ...detail, state: 'speaking', endedAt: null } : detail)
    renderPage()
    await flush()
    fireEvent.click(screen.getByRole('button', { name: '查看会话 s_example' }))
    await flush()
    expect(detailRequests(mock)).toHaveLength(1)
    await act(async () => { await vi.advanceTimersByTimeAsync(5_000) })
    expect(detailRequests(mock)).toHaveLength(2)
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000) })
    expect(detailRequests(mock)).toHaveLength(2)
  })

  it('supports keyboard closure, restores focus, and stops polling on unmount', async () => {
    vi.useFakeTimers()
    const mock = mockSessions(() => ({ ...detail, state: 'thinking', endedAt: null }))
    renderPage()
    await flush()
    const trigger = screen.getByRole('button', { name: '查看会话 s_example' })
    fireEvent.click(trigger)
    await flush()
    const close = screen.getByRole('button', { name: '关闭会话详情' })
    expect(close).toHaveFocus()
    trigger.focus() // The drawer also closes when focus is outside it.
    fireEvent.keyDown(trigger, { key: 'Escape' })
    expect(screen.queryByLabelText('会话详情')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000) })
    expect(detailRequests(mock)).toHaveLength(1)
  })

  it('does not poll a historical ended session', async () => {
    vi.useFakeTimers()
    const mock = mockSessions(() => detail)
    renderPage()
    await flush()
    fireEvent.click(screen.getByRole('button', { name: '查看会话 s_example' }))
    await flush()
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000) })
    expect(detailRequests(mock)).toHaveLength(1)
  })
})
