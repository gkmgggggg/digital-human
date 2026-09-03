/**
 * 浏览器侧音频解码与封装。
 *
 * 解码放在前端而非后端：app 服务没有任何音频解码依赖（它对上传的音色文件
 * 一向是原样透传给 tts-svc 的），而浏览器本来就能解 mp3/m4a/ogg/flac。
 * 解码成 16k 单声道后上传，正好与麦克风采集的产物是同一种字节流，
 * 两条输入路径因此可以共用同一个调试接口。
 */

/** 解码任意浏览器支持的音频文件，重采样到 16kHz 单声道。 */
export async function fileToPcm16k(file: File): Promise<Int16Array> {
  const bytes = await file.arrayBuffer()
  const decodeCtx = new AudioContext()
  let decoded: AudioBuffer
  try {
    decoded = await decodeCtx.decodeAudioData(bytes)
  } catch {
    throw new Error('无法解码该音频文件，请换用 wav/mp3/m4a/ogg。')
  } finally {
    await decodeCtx.close()
  }

  const frames = Math.ceil(decoded.duration * 16000)
  if (frames <= 0) throw new Error('音频内容为空。')
  const offline = new OfflineAudioContext(1, frames, 16000)
  const source = offline.createBufferSource()
  source.buffer = decoded
  source.connect(offline.destination)
  source.start()
  const resampled = await offline.startRendering()
  return floatToInt16(resampled.getChannelData(0))
}

export function floatToInt16(input: Float32Array): Int16Array {
  const out = new Int16Array(input.length)
  for (let i = 0; i < input.length; i++) {
    const v = Math.max(-1, Math.min(1, input[i]!))
    out[i] = v < 0 ? v * 0x8000 : v * 0x7fff
  }
  return out
}

export function concatFrames(frames: Int16Array[]): Int16Array {
  let total = 0
  for (const frame of frames) total += frame.length
  const out = new Int16Array(total)
  let offset = 0
  for (const frame of frames) {
    out.set(frame, offset)
    offset += frame.length
  }
  return out
}

export function base64ToBytes(b64: string): Uint8Array {
  const binary = atob(b64)
  const out = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i++) out[i] = binary.charCodeAt(i)
  return out
}

/** 把 s16le PCM 包成 WAV，供「下载」按钮使用。 */
export function pcmToWavBlob(pcm: Uint8Array<ArrayBuffer>, sampleRate: number): Blob {
  const header = new ArrayBuffer(44)
  const view = new DataView(header)
  const ascii = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i++) view.setUint8(offset + i, text.charCodeAt(i))
  }
  ascii(0, 'RIFF')
  view.setUint32(4, 36 + pcm.byteLength, true)
  ascii(8, 'WAVE')
  ascii(12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true) // PCM
  view.setUint16(22, 1, true) // mono
  view.setUint32(24, sampleRate, true)
  view.setUint32(28, sampleRate * 2, true)
  view.setUint16(32, 2, true)
  view.setUint16(34, 16, true)
  ascii(36, 'data')
  view.setUint32(40, pcm.byteLength, true)
  return new Blob([header, pcm], { type: 'audio/wav' })
}

export function formatMs(value: number | undefined): string {
  return value === undefined ? '—' : `${value.toFixed(0)} ms`
}
