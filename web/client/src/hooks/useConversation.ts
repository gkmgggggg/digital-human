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
  WsTransport,
  type MediaFrame,
  type ServerMessage,
} from '@dh/shared'
import { AudioCapture } from '@/media/AudioCapture'
import { AudioPlayer } from '@/media/AudioPlayer'
import { SyncClock } from '@/media/SyncClock'
import { VideoRenderer } from '@/media/VideoRenderer'
import { LiveTalkAudioInput } from '@/livetalk/LiveTalkAudioInput'
import { LiveTalkClient, type LiveTalkMessageType } from '@/livetalk/LiveTalkClient'
import { useSession } from '@/store/session'

const ORIGIN = location.origin.replace(/^http/, 'ws')
const MEDIA_PROVIDER: 'native' | 'livetalk' =
  import.meta.env.VITE_MEDIA_PROVIDER === 'livetalk' ? 'livetalk' : 'native'
const LIVETALK_ORIGIN = import.meta.env.VITE_LIVETALK_ORIGIN || '/livetalk'

export function useConversation(
  canvasRef: React.RefObject<HTMLCanvasElement | null>,
  videoRef: React.RefObject<HTMLVideoElement | null>,
  audioInputDeviceId?: string,
) {
  const control = useRef<ControlChannel | null>(null)
  const transport = useRef<WsTransport | null>(null)
  const capture = useRef<AudioCapture | null>(null)
  const player = useRef<AudioPlayer | null>(null)
  const renderer = useRef<VideoRenderer | null>(null)
  const clock = useRef<SyncClock | null>(null)
  const audioCtx = useRef<AudioContext | null>(null)
  const liveTalk = useRef<LiveTalkClient | null>(null)
  const liveTalkAudio = useRef<LiveTalkAudioInput | null>(null)
  const replyClearTimer = useRef<number | null>(null)

  const store = useSession

  const cancelReplyClear = useCallback(() => {
    if (replyClearTimer.current === null) return
    window.clearTimeout(replyClearTimer.current)
    replyClearTimer.current = null
  }, [])

  const scheduleReplyClear = useCallback(() => {
    cancelReplyClear()
    replyClearTimer.current = window.setTimeout(() => {
      store.getState().clearReply()
      replyClearTimer.current = null
    }, 2000)
  }, [cancelReplyClear, store])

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
        break
      case 'state':
        s.setState(msg.value)
        break
      case 'asr.partial':
        s.setPartial(msg.text)
        break
      case 'asr.final':
        s.setPartial('')
        break
      case 'llm.delta':
        cancelReplyClear()
        s.appendReply(msg.text)
        break
      case 'speak.start':
        cancelReplyClear()
        s.startUtterance(msg.utteranceId)
        break
      case 'speak.stop':
        // 无论正常结束还是被打断，都要停掉在途媒体
        player.current?.stopAll()
        renderer.current?.reset()
        s.endUtterance()
        scheduleReplyClear()
        break
      case 'error':
        s.setError(`${msg.code}: ${msg.msg}`)
        break
    }
  }, [cancelReplyClear, scheduleReplyClear, store])

  const start = useCallback(async () => {
    const s = store.getState()
    s.setError(null)
    // 必须先清掉上一次会话 ID；否则 waitFor 会立即返回已被服务端回收的旧会话，
    // 第二次启动的媒体 WebSocket 就会在握手阶段收到 403。
    s.setSession(null)

    if (MEDIA_PROVIDER === 'native' && !VideoRenderer.isSupported) {
      s.setError('浏览器不支持 WebCodecs，请使用 Chrome/Edge 94 以上版本')
      return
    }

    try {
      if (MEDIA_PROVIDER === 'livetalk') {
        if (!videoRef.current) throw new Error('LiveTalking 视频舞台尚未就绪')
        const client = new LiveTalkClient({
          baseUrl: LIVETALK_ORIGIN,
          video: videoRef.current,
          messageType: (import.meta.env.VITE_LIVETALK_MESSAGE_TYPE || 'chat') as LiveTalkMessageType,
          avatar: import.meta.env.VITE_LIVETALK_AVATAR,
          refAudio: import.meta.env.VITE_LIVETALK_REF_AUDIO,
          refText: import.meta.env.VITE_LIVETALK_REF_TEXT,
          iceServer: import.meta.env.VITE_LIVETALK_ICE_SERVER,
          onConnectionChange: (connected) => {
            store.getState().setConnected(connected)
            if (!connected) store.getState().setState('idle')
          },
          onSpeakingChange: (speaking) => {
            const current = store.getState()
            if (speaking) {
              cancelReplyClear()
              current.setPartial('')
              if (!current.utteranceId) current.startUtterance(crypto.randomUUID())
              current.setState('speaking')
            } else if (current.state === 'thinking' || current.state === 'speaking') {
              current.setPartial('')
              current.endUtterance()
              current.setState('listening')
              scheduleReplyClear()
            }
          },
          onTextChunk: (text) => {
            cancelReplyClear()
            const current = store.getState()
            if (!current.utteranceId) current.startUtterance(crypto.randomUUID())
            current.appendReply(text)
          },
          onError: (error) => store.getState().setError(error.message),
        })
        liveTalk.current = client
        const sessionId = await client.connect()
        s.setSession(sessionId)
        s.setConnected(true)
        s.setState('listening')

        const audioInput = new LiveTalkAudioInput({
          baseUrl: LIVETALK_ORIGIN,
          deviceId: audioInputDeviceId,
          onLevel: (level) => store.getState().setMicLevel(level),
          onSpeechStart: () => {
            cancelReplyClear()
            const current = store.getState()
            const shouldInterrupt = current.state === 'thinking' || current.state === 'speaking'
            current.clearReply()
            current.setPartial('正在聆听…')
            current.setState('listening')
            if (shouldInterrupt) {
              void client.interrupt().catch((error) =>
                store.getState().setError(error instanceof Error ? error.message : String(error)),
              )
            }
          },
          onTranscript: (text) => {
            const current = store.getState()
            current.setPartial(text)
            current.setState('thinking')
            void client.sendText(text).catch((error) => {
              current.setState('listening')
              current.setError(error instanceof Error ? error.message : String(error))
            })
          },
          onError: (error) => store.getState().setError(error.message),
        })
        liveTalkAudio.current = audioInput
        try {
          await audioInput.start()
        } catch (error) {
          // 音视频会话仍可用于文字输入，麦克风错误单独呈现，不拆掉已建立的 WebRTC。
          s.setError(error instanceof Error ? error.message : String(error))
        }
        return
      }

      // 1. 控制通道，拿到 sessionId
      const ctrl = new ControlChannel(`${ORIGIN}/ws/control`)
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
        onProgress: () => {
          const st = store.getState()
          if (st.utteranceId) {
            // 播放进度回报，服务端据此确定打断截断点
            ctrl.send({
              type: 'playback.progress',
              utteranceId: st.utteranceId,
              spokenChars: estimateSpokenChars(player.current!.playedSec, st.reply),
            })
          }
        },
      })
      if (canvasRef.current) {
        renderer.current = new VideoRenderer(canvasRef.current, sync, (e) =>
          store.getState().setError(`解码失败: ${e.message}`),
        )
      }

      // 3. 媒体通道
      const tp = new WsTransport(ORIGIN)
      tp.onFrame(handleFrame)
      tp.onClose(() => store.getState().setConnected(false))
      await tp.connect(sid)
      transport.current = tp

      // 4. 麦克风
      const cap = new AudioCapture({
        deviceId: audioInputDeviceId,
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
      const message = e instanceof Error ? e.message : String(e)
      await stop()
      store.getState().setError(message)
    }
  }, [
    cancelReplyClear,
    audioInputDeviceId,
    canvasRef,
    handleControl,
    handleFrame,
    scheduleReplyClear,
    store,
    videoRef,
  ])

  const stop = useCallback(async () => {
    cancelReplyClear()
    await liveTalkAudio.current?.stop()
    liveTalkAudio.current = null
    liveTalk.current?.close()
    liveTalk.current = null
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
    await audioCtx.current?.close()
    audioCtx.current = null
    store.getState().reset()
  }, [cancelReplyClear, store])

  const interrupt = useCallback(() => {
    // 先本地停声，再通知服务端 —— 用户的感受优先于服务端状态一致性
    player.current?.stopAll()
    renderer.current?.reset()
    if (liveTalk.current) {
      cancelReplyClear()
      store.getState().clearReply()
      store.getState().setState('listening')
      void liveTalk.current.interrupt().catch((error) =>
        store.getState().setError(error instanceof Error ? error.message : String(error)),
      )
      return
    }
    control.current?.send({ type: 'interrupt' })
  }, [cancelReplyClear, store])

  const sendText = useCallback((text: string) => {
    if (liveTalk.current) {
      cancelReplyClear()
      const s = store.getState()
      s.clearReply()
      s.setPartial(text)
      s.setState('thinking')
      void liveTalk.current.sendText(text).catch((error) => {
        s.setState('listening')
        s.setError(error instanceof Error ? error.message : String(error))
      })
      return
    }
    control.current?.send({ type: 'text.input', text })
  }, [cancelReplyClear, store])

  useEffect(() => () => void stop(), [stop])

  return {
    start,
    stop,
    interrupt,
    sendText,
    provider: MEDIA_PROVIDER,
    stats: () => liveTalk.current?.stats ?? renderer.current?.stats,
  }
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
  return Math.min(fullText.length, Math.floor(playedSec * 5))
}
