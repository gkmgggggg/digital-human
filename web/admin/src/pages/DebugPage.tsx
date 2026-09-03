import { useState } from 'react'
import { AudioLines, Bot, MessageSquareText, Mic } from 'lucide-react'
import { PageHeader } from '@/components/ui'
import { AsrPanel } from './debug/AsrPanel'
import { LlmPanel } from './debug/LlmPanel'
import { RenderPanel } from './debug/RenderPanel'
import { TtsPanel } from './debug/TtsPanel'

type Tab = 'asr' | 'llm' | 'tts' | 'render'

export default function DebugPage() {
  // 切 tab 会卸载面板，从而中止正在跑的请求并释放 AudioContext / 解码器 ——
  // 这正是想要的：不留后台任务偷偷占着 GPU。
  const [tab, setTab] = useState<Tab>('asr')
  return (
    <>
      <PageHeader
        eyebrow="SERVICE SELF-TEST"
        title="服务自测"
        description="对四个推理服务各跑一次真实请求，定位是哪一段不通、哪一段慢。测试会真实占用 GPU，请避开高峰。"
      />
      <div className="tabs debug-tabs">
        <button className={tab === 'asr' ? 'active' : ''} onClick={() => setTab('asr')}>
          <Mic />
          语音识别
        </button>
        <button className={tab === 'llm' ? 'active' : ''} onClick={() => setTab('llm')}>
          <MessageSquareText />
          大模型
        </button>
        <button className={tab === 'tts' ? 'active' : ''} onClick={() => setTab('tts')}>
          <AudioLines />
          语音合成
        </button>
        <button className={tab === 'render' ? 'active' : ''} onClick={() => setTab('render')}>
          <Bot />
          数字人渲染
        </button>
      </div>
      {tab === 'asr' ? (
        <AsrPanel />
      ) : tab === 'llm' ? (
        <LlmPanel />
      ) : tab === 'tts' ? (
        <TtsPanel />
      ) : (
        <RenderPanel />
      )}
    </>
  )
}
