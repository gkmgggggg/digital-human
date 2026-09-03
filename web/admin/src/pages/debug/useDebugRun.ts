/**
 * 四个自测面板共用的运行控制。
 *
 * 组件卸载即 abort：切 tab 或离开页面时后端的取消路径会关掉 render 会话，
 * 不然 GPU 会被一直占着。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { debugStream, type DebugEvent } from '@/sse'

export interface DebugRunState<T> {
  state: T
  metrics: Record<string, number>
  error: Error | null
  running: boolean
  run: (path: string, body: BodyInit) => Promise<void>
  stop: () => void
}

/**
 * @param reducer 归约面板自己关心的事件；meta/metric/error/done 已被统一消化。
 *   它跑在 setState 的 updater 里，必须是纯函数 —— React StrictMode 会刻意双调用 updater，
 *   在这里入队音频或喂解码器会让同一包播两遍。媒体副作用一律走 onEvent。
 * @param onEvent 每个事件恰好触发一次的副作用出口：音频入队、视频解码、缓存原始包。
 */
export function useDebugRun<T>(
  reducer: (state: T, event: DebugEvent) => T,
  initial: T,
  onEvent?: (event: DebugEvent) => void,
): DebugRunState<T> {
  const [state, setState] = useState<T>(initial)
  const [metrics, setMetrics] = useState<Record<string, number>>({})
  const [error, setError] = useState<Error | null>(null)
  const [running, setRunning] = useState(false)
  const controller = useRef<AbortController | null>(null)
  const reducerRef = useRef(reducer)
  reducerRef.current = reducer
  const onEventRef = useRef(onEvent)
  onEventRef.current = onEvent

  const stop = useCallback(() => {
    controller.current?.abort()
    controller.current = null
    setRunning(false)
  }, [])

  useEffect(() => () => controller.current?.abort(), [])

  const run = useCallback(
    async (path: string, body: BodyInit) => {
      controller.current?.abort()
      const ctrl = new AbortController()
      controller.current = ctrl
      setState(initial)
      setMetrics({})
      setError(null)
      setRunning(true)
      try {
        for await (const event of debugStream(path, body, ctrl.signal)) {
          if (ctrl.signal.aborted) break
          // 副作用先行，且只此一次；下面的 setState 可能被 React 重放。
          onEventRef.current?.(event)
          if (event.event === 'metric') {
            setMetrics((prev) => ({ ...prev, [event.data.name]: event.data.valueMs }))
            continue
          }
          if (event.event === 'error') {
            setError(new Error(event.data.message))
            continue
          }
          setState((prev) => reducerRef.current(prev, event))
        }
      } catch (err) {
        // abort 是使用者主动停止，不是故障。
        if (!ctrl.signal.aborted) setError(err as Error)
      } finally {
        if (controller.current === ctrl) {
          controller.current = null
          setRunning(false)
        }
      }
    },
    [initial],
  )

  return { state, metrics, error, running, run, stop }
}
