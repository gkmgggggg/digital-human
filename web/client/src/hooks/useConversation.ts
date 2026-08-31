/**
 * 会话主 hook：串联控制通道、媒体通道、采集与播放。
 *
 * 所有媒体对象放在 ref 而非 state —— 它们是命令式资源，
 * 放进 state 会触发无谓重渲染，且 React 严格模式下的双调用会造成资源泄漏。
 */
import { useCallback, useEffect, useRef } from 'react'
import {
  ControlChannel,
  FrameType,
  RtcTransport,
  type MediaFrame,
  type ServerMessage,
} from '@dh/shared'
import { AudioCapture } from '@/media/AudioCapture'
import { AudioPlayer } from '@/media/AudioPlayer'
import { SyncClock } from '@/media/SyncClock'
import { VideoRenderer } from '@/media/VideoRenderer'
import { useSession } from '@/store/session'

const CONTROL_ORIGIN = location.origin.replace(/^http/, 'ws')

export function useConversation(
  canvasRef: React.RefObject<HTMLCanvasElement | null>,
  playbackVolume: number,
) {
  const control = useRef<ControlChannel | null>(null)
  const transport = useRef<RtcTransport | null>(null)
  const iceServers = useRef<RTCIceServer[]>([])
  const capture = useRef<AudioCapture | null>(null)
  const player = useRef<AudioPlayer | null>(null)
  const renderer = useRef<VideoRenderer | null>(null)
  const clock = useRef<SyncClock | null>(null)
  const audioCtx = useRef<AudioContext | null>(null)
  const playbackVolumeRef = useRef(playbackVolume)

  const store = useSession

  useEffect(() => {
    playbackVolumeRef.current = playbackVolume
    player.current?.setVolume(playbackVolume)
  }, [playbackVolume])

  const handleFrame = useCallback((frame: MediaFrame) => {
    switch (frame.type) {
      case FrameType.AUDIO:
        player.current?.enqueue(frame.payload, frame.ptsUs)
        break
      case FrameType.VIDEO_CONFIG:
        renderer.current?.configure(frame.payload)
        break
      case FrameType.VIDEO_KEY:
      case FrameType.VIDEO_DELTA:
        renderer.current?.decode(
          frame.payload,
          frame.ptsUs,
          frame.type === FrameType.VIDEO_KEY,
        )
        break
    }
  }, [])

  const handleControl = useCallback((msg: ServerMessage) => {
    const s = store.getState()
    switch (msg.type) {
      case 'session.ready':
        s.setSession(msg.sessionId)
        iceServers.current = msg.iceServers
        break
      case 'state':
        // 新一轮回复从 thinking 开始缓存；真正展示要等待音频主时钟推进。
        if (msg.value === 'thinking' && s.state !== 'thinking') s.beginReply()
        s.setState(msg.value)
        break
      case 'media.start':
        transport.current?.acceptGeneration(msg.mediaGeneration)
        break
      case 'asr.partial':
        s.setPartial(msg.text)
        break
      case 'asr.final':
        s.setPartial(msg.text)
        break
      case 'llm.delta':
        s.appendReply(msg.text)
        break
      case 'assistant.text':
        s.appendReply(msg.text)
        break
      case 'speak.start':
        transport.current?.acceptGeneration(msg.mediaGeneration)
        s.startUtterance(msg.utteranceId)
        break
      case 'speak.stop':
        if (msg.reason === 'interrupted') {
          // 控制与媒体通道相互独立：先拒绝旧代际，避免 reset 后残留 delta
          // 抢在新代际 IDR 之前进入刚配置的 VideoDecoder。
          transport.current?.rejectGeneration()
          player.current?.stopAll()
          renderer.current?.reset()
          s.endUtterance()
          break
        }
        {
          const finish = () => {
            if (store.getState().utteranceId !== msg.utteranceId) return
            // 最后一块 PCM 已真实播完；消除语速估算造成的尾部字符误差。
            store.getState().revealFullReply()
            control.current?.send({
              type: 'playback.finished',
              utteranceId: msg.utteranceId,
            })
            player.current?.stopAll()
            store.getState().endUtterance()
          }
          if (player.current) player.current.finishAt(msg.finalPtsUs, finish)
          else finish()
        }
        break
      case 'error':
        s.setError(`${msg.code}: ${msg.msg}`)
        break
    }
  }, [store])

  const start = useCallback(async () => {
    const s = store.getState()
    s.setError(null)
    // 必须先清掉上一次会话 ID；否则 waitFor 会立即返回已被服务端回收的旧会话，
    // 第二次启动的 WebRTC SDP 请求就会收到 404。
    s.setSession(null)

    if (!VideoRenderer.isSupported) {
      s.setError('浏览器不支持 WebCodecs，请使用 Chrome/Edge 94 以上版本')
      return
    }
    if (!RtcTransport.isSupported) {
      s.setError('浏览器不支持 WebRTC，请使用最新版 Chrome 或 Edge')
      return
    }

    try {
      // 1. 控制通道，拿到 sessionId
      const ctrl = new ControlChannel(`${CONTROL_ORIGIN}/ws/control`)
      ctrl.on(handleControl)
      await ctrl.connect()
      control.current = ctrl

      const sid = await waitFor(() => store.getState().sessionId, 3000)
      if (!sid) throw new Error('未能获取会话 ID')

      // 2. 播放与渲染
      const ctx = new AudioContext()
      audioCtx.current = ctx
      const sync = new SyncClock(ctx)
      clock.current = sync
      player.current = new AudioPlayer(ctx, sync, {
        sampleRate: 24000,
        jitterMs: 100,
        volume: playbackVolumeRef.current,
        onProgress: (playedSamples) => {
          const st = store.getState()
          if (st.utteranceId) {
            const spokenChars = estimateSpokenChars(playedSamples / 24000, st.fullReply)
            // 同一个实际播放进度同时驱动字幕和服务端打断截断点。
            st.revealReply(spokenChars)
            ctrl.send({
              type: 'playback.progress',
              utteranceId: st.utteranceId,
              spokenChars,
            })
          }
        },
      })
      if (canvasRef.current) {
        renderer.current = new VideoRenderer(canvasRef.current, sync, (e) =>
          store.getState().setError(`解码失败: ${e.message}`),
        )
      }

      // 3. WebRTC 媒体通道；控制 WebSocket 只承担信令与高优先级事件
      const tp = new RtcTransport(location.origin, iceServers.current)
      tp.onFrame(handleFrame)
      tp.onClose(() => store.getState().setConnected(false))
      transport.current = tp
      await tp.connect(sid)

      // 4. 麦克风
      const cap = new AudioCapture({
        targetSampleRate: 16000,
        frameMs: 20,
        onFrame: (pcm, pts) => tp.sendMicAudio(pcm, pts),
        onLevel: (rms) => store.getState().setMicLevel(rms),
      })
      await cap.start()
      capture.current = cap

      ctrl.send({ type: 'session.start' })
      s.setConnected(true)
    } catch (e) {
      s.setError(e instanceof Error ? e.message : String(e))
      await stop()
    }
  }, [canvasRef, handleControl, handleFrame, store])

  const stop = useCallback(async () => {
    control.current?.send({ type: 'session.end' })
    await capture.current?.stop()
    capture.current = null
    player.current?.stopAll()
    player.current = null
    renderer.current?.close()
    renderer.current = null
    transport.current?.close()
    transport.current = null
    control.current?.close()
    control.current = null
    clock.current?.resetAll()
    clock.current = null
    await audioCtx.current?.close()
    audioCtx.current = null
    store.getState().reset()
  }, [store])

  const interrupt = useCallback(() => {
    // 先本地停声，再通知服务端 —— 用户的感受优先于服务端状态一致性
    transport.current?.rejectGeneration()
    player.current?.stopAll()
    renderer.current?.reset()
    control.current?.send({ type: 'interrupt' })
  }, [])

  const sendText = useCallback((text: string) => {
    control.current?.send({ type: 'text.input', text })
  }, [])

  useEffect(() => () => void stop(), [stop])

  return { start, stop, interrupt, sendText, stats: () => renderer.current?.stats }
}

async function waitFor<T>(get: () => T | null, timeoutMs: number): Promise<T | null> {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const v = get()
    if (v) return v
    await new Promise((r) => setTimeout(r, 20))
  }
  return null
}

/** 按已播时长估算已朗读字数。中文约 5 字/秒，M1 够用，M2 应由 TTS 回报精确边界。 */
function estimateSpokenChars(playedSec: number, fullText: string): number {
  return Math.min(Array.from(fullText).length, Math.floor(playedSec * 5))
}
