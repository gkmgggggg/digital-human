import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { VideoRenderer } from './VideoRenderer'
import type { SyncClock } from './SyncClock'

class FakeEncodedVideoChunk {
  readonly type: EncodedVideoChunkType

  constructor(init: EncodedVideoChunkInit) {
    this.type = init.type
  }
}

class FakeVideoDecoder {
  static instances: FakeVideoDecoder[] = []

  state: CodecState = 'unconfigured'
  decodedTypes: EncodedVideoChunkType[] = []
  private keyFrameRequired = true

  constructor(_init: VideoDecoderInit) {
    FakeVideoDecoder.instances.push(this)
  }

  configure(_config: VideoDecoderConfig): void {
    this.state = 'configured'
    this.keyFrameRequired = true
  }

  decode(chunk: EncodedVideoChunk): void {
    if (this.keyFrameRequired && chunk.type !== 'key') {
      throw new DOMException('A key frame is required after configure() or flush().', 'DataError')
    }
    this.keyFrameRequired = false
    this.decodedTypes.push(chunk.type)
  }

  close(): void {
    this.state = 'closed'
  }
}

describe('VideoRenderer key-frame recovery', () => {
  beforeEach(() => {
    FakeVideoDecoder.instances = []
    vi.stubGlobal('VideoDecoder', FakeVideoDecoder)
    vi.stubGlobal('EncodedVideoChunk', FakeEncodedVideoChunk)
    vi.stubGlobal('requestAnimationFrame', vi.fn(() => 1))
    vi.stubGlobal('cancelAnimationFrame', vi.fn())
  })

  afterEach(() => vi.unstubAllGlobals())

  it('drops delta frames after configure until a key frame arrives', () => {
    const onError = vi.fn()
    const renderer = makeRenderer(onError)

    renderer.configure(new Uint8Array([1, 2, 3]))
    renderer.decode(new Uint8Array([4]), 0, false)

    const decoder = FakeVideoDecoder.instances[0]!
    expect(decoder.decodedTypes).toEqual([])
    expect(onError).not.toHaveBeenCalled()

    renderer.decode(new Uint8Array([5]), 40_000, true)
    renderer.decode(new Uint8Array([6]), 80_000, false)
    expect(decoder.decodedTypes).toEqual(['key', 'delta'])
  })

  it('restores the key-frame gate after an interrupt reset', () => {
    const onError = vi.fn()
    const renderer = makeRenderer(onError)
    renderer.configure(new Uint8Array([1, 2, 3]))
    renderer.decode(new Uint8Array([4]), 0, true)

    renderer.reset()
    renderer.decode(new Uint8Array([5]), 40_000, false)

    const replacement = FakeVideoDecoder.instances[1]!
    expect(replacement.decodedTypes).toEqual([])
    expect(onError).not.toHaveBeenCalled()

    renderer.decode(new Uint8Array([6]), 80_000, true)
    expect(replacement.decodedTypes).toEqual(['key'])
  })
})

function makeRenderer(onError: (error: Error) => void): VideoRenderer {
  const canvas = {
    getContext: () => ({ drawImage: vi.fn() }),
    width: 0,
    height: 0,
  } as unknown as HTMLCanvasElement
  const clock = {
    isVideoAnchored: false,
  } as unknown as SyncClock
  return new VideoRenderer(canvas, clock, onError)
}
