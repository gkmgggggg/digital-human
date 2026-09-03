import { useState } from 'react'
import { Play, Square } from 'lucide-react'
import { Button } from '@/components/ui'
import type { DebugEvent } from '@/sse'
import { MetricList } from './MetricList'
import { DebugEmpty, PanelCard, RunBadge, runPhase } from './PanelCard'
import { useDebugRun } from './useDebugRun'

interface LlmState {
  meta: any
  text: string
  counters: any
}

const INITIAL: LlmState = { meta: null, text: '', counters: null }

const SPECS = [
  { key: 'llm.first_token', label: '首 token', hint: '决定回答起播快慢' },
  { key: 'llm.total', label: '总时长' },
]

function reduce(state: LlmState, event: DebugEvent): LlmState {
  switch (event.event) {
    case 'meta':
      return { ...state, meta: event.data }
    case 'llm.delta':
      return { ...state, text: state.text + event.data.text }
    case 'counters':
      return { ...state, counters: event.data }
    default:
      return state
  }
}

export function LlmPanel() {
  const [text, setText] = useState('你好，请用一句话介绍你自己。')
  const [systemPrompt, setSystemPrompt] = useState('')
  const [maxChars, setMaxChars] = useState('')
  const { state, metrics, error, running, run, stop } = useDebugRun(reduce, INITIAL)

  const submit = () => {
    const body: Record<string, unknown> = { text }
    if (systemPrompt.trim()) body.systemPrompt = systemPrompt
    if (maxChars.trim()) body.maxChars = Number(maxChars)
    void run('/debug/llm', JSON.stringify(body))
  }

  const phase = runPhase(running, error, Boolean(state.text))

  return (
    <div className="debug-grid">
      <PanelCard
        eyebrow="LLM PROBE"
        title="大模型单测"
        caption="直连配置好的 OpenAI 兼容端点，实测首 token 延迟。模型与思考开关是服务启动参数，此处只回显、不可覆盖。"
      >
        <div className="debug-form">
          <label>
            用户输入
            <textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} />
          </label>
          <label>
            系统提示词
            <textarea
              rows={3}
              value={systemPrompt}
              placeholder="留空则使用后端配置的系统提示词"
              onChange={(e) => setSystemPrompt(e.target.value)}
            />
          </label>
          <label>
            回复字数上限
            <input
              type="number"
              min={0}
              max={2000}
              value={maxChars}
              placeholder="留空则使用后端配置"
              onChange={(e) => setMaxChars(e.target.value)}
            />
          </label>
          <div className="debug-actions">
            <Button onClick={submit} disabled={running || !text.trim()}>
              <Play />
              开始测试
            </Button>
            {running ? (
              <Button variant="secondary" onClick={stop}>
                <Square />
                停止
              </Button>
            ) : null}
          </div>
          {error ? <div className="login-error">{error.message}</div> : null}
        </div>
      </PanelCard>

      <PanelCard eyebrow="RESULT" title="输出与指标" aside={<RunBadge phase={phase} />}>
        <MetricList specs={SPECS} metrics={metrics} />
        {state.meta ? (
          <div className="settings-list debug-meta">
            <div>
              <span>模型</span>
              <code>{state.meta.params.model}</code>
            </div>
            <div>
              <span>端点</span>
              <code>{state.meta.endpoint}</code>
            </div>
            <div>
              <span>思考模式</span>
              <code>{String(state.meta.params.enableThinking)}</code>
            </div>
            <div>
              <span>口播约束</span>
              <code>{state.meta.params.speechConstraintsInjected ? '已注入' : '未注入'}</code>
            </div>
          </div>
        ) : null}
        {state.text ? (
          <div className="debug-output">{state.text}</div>
        ) : (
          <DebugEmpty
            label={running ? '正在等待首个 token' : '尚无输出'}
            hint="回答会随流式增量逐字出现"
          />
        )}
        {state.counters ? (
          <p className="debug-summary">
            共 {state.counters.chars} 字 · {state.counters.charsPerSec ?? '—'} 字/秒
          </p>
        ) : null}
      </PanelCard>
    </div>
  )
}
