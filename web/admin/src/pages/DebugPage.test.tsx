import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import DebugPage from './DebugPage'

// 四个面板各自依赖 WebAudio / WebCodecs，jsdom 里没有，这里只验证 tab 装配。
vi.mock('./debug/AsrPanel', () => ({ AsrPanel: () => <div>ASR 面板</div> }))
vi.mock('./debug/LlmPanel', () => ({ LlmPanel: () => <div>LLM 面板</div> }))
vi.mock('./debug/TtsPanel', () => ({ TtsPanel: () => <div>TTS 面板</div> }))
vi.mock('./debug/RenderPanel', () => ({ RenderPanel: () => <div>渲染面板</div> }))

afterEach(cleanup)

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <DebugPage />
    </QueryClientProvider>,
  )
}

describe('DebugPage', () => {
  it('opens on the ASR panel', () => {
    renderPage()
    expect(screen.getByText('ASR 面板')).toBeInTheDocument()
  })

  it('mounts only the selected panel', () => {
    renderPage()
    fireEvent.click(screen.getByRole('button', { name: /数字人渲染/ }))
    expect(screen.getByText('渲染面板')).toBeInTheDocument()
    // 切走会卸载上一个面板，这正是释放 AudioContext 与后端会话的方式。
    expect(screen.queryByText('ASR 面板')).not.toBeInTheDocument()
  })

  it('warns that self-test consumes real GPU', () => {
    renderPage()
    expect(screen.getByText(/真实占用 GPU/)).toBeInTheDocument()
  })
})
