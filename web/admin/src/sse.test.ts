import { afterEach, describe, expect, it, vi } from 'vitest'
import { setCsrfToken } from './api'
import { debugStream } from './sse'

afterEach(() => vi.restoreAllMocks())

/** 按给定的切分点把 SSE 文本拆成多个 chunk，模拟任意拆包。 */
function streamOf(text: string, cuts: number[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder()
  const parts: string[] = []
  let prev = 0
  for (const cut of cuts) {
    parts.push(text.slice(prev, cut))
    prev = cut
  }
  parts.push(text.slice(prev))
  return new ReadableStream({
    start(controller) {
      for (const part of parts) if (part) controller.enqueue(encoder.encode(part))
      controller.close()
    },
  })
}

function ok(body: ReadableStream<Uint8Array>) {
  return new Response(body, {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  })
}

async function collect(path = '/debug/llm') {
  const events = []
  for await (const event of debugStream(path, '{}', new AbortController().signal)) {
    events.push(event)
  }
  return events
}

describe('debugStream', () => {
  const body =
    'event: meta\ndata: {"service":"llm"}\n\n' +
    ': ping\n\n' +
    'event: llm.delta\ndata: {"text":"你好"}\n\n' +
    'event: done\ndata: {"ok":true}\n\n'

  it('parses events regardless of where chunks are split', async () => {
    // 切点刻意落在 data: 中间、\n\n 中间、以及多字节字符边界附近
    for (const cuts of [[10], [30, 31], [5, 22, 60, 61, 90], [1, 2, 3]]) {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(ok(streamOf(body, cuts)))
      const events = await collect()
      expect(events.map((e) => e.event)).toEqual(['meta', 'llm.delta', 'done'])
      expect(events[1]?.data).toEqual({ text: '你好' })
    }
  })

  it('ignores heartbeat comments and empty blocks', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      ok(streamOf(': ping\n\n\n\nevent: done\ndata: {"ok":true}\n\n', [3])),
    )
    const events = await collect()
    expect(events).toHaveLength(1)
    expect(events[0]?.event).toBe('done')
  })

  it('emits a trailing block that has no terminating blank line', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      ok(streamOf('event: done\ndata: {"ok":true}', [])),
    )
    expect((await collect())[0]?.event).toBe('done')
  })

  it('sends the CSRF token and JSON content type', async () => {
    setCsrfToken('csrf-debug')
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(ok(streamOf('event: done\ndata: {}\n\n', [])))
    await collect()
    const init = fetchMock.mock.calls[0]?.[1]
    const headers = new Headers(init?.headers)
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/admin/debug/llm')
    expect(init?.method).toBe('POST')
    expect(headers.get('X-CSRF-Token')).toBe('csrf-debug')
    expect(headers.get('Content-Type')).toBe('application/json')
  })

  it('omits the content type for FormData so the boundary survives', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(ok(streamOf('event: done\ndata: {}\n\n', [])))
    const form = new FormData()
    form.append('realtime', 'true')
    for await (const _ of debugStream('/debug/asr', form, new AbortController().signal));
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get('Content-Type')).toBeNull()
  })

  it('raises the structured error for a pre-stream failure', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify({ code: 'CONFLICT', message: '已有渲染自测在进行中', requestId: 'req_9' }),
        { status: 409, headers: { 'Content-Type': 'application/json' } },
      ),
    )
    await expect(collect('/debug/render')).rejects.toEqual(
      expect.objectContaining({
        status: 409,
        code: 'CONFLICT',
        message: '已有渲染自测在进行中',
        requestId: 'req_9',
      }),
    )
  })

  it('stops cleanly when the caller aborts', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(ok(streamOf(body, [])))
    const controller = new AbortController()
    const seen = []
    for await (const event of debugStream('/debug/llm', '{}', controller.signal)) {
      seen.push(event)
      controller.abort()
      break
    }
    expect(seen).toHaveLength(1)
  })
})
