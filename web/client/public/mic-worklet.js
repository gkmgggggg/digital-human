/**
 * 麦克风采集 Worklet。
 *
 * 用 AudioWorklet 而非 MediaRecorder：后者输出 webm/opus，带编码延迟且服务端还要解码。
 * 这里直接拿 Float32 PCM，降采样到 16k 后交给主线程发送。
 *
 * 运行在音频渲染线程，必须极轻量 —— 任何阻塞都会导致采集丢块。
 */
class MicProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super()
    const opts = options.processorOptions || {}
    this.targetRate = opts.targetSampleRate || 16000
    this.frameSamples = Math.round((this.targetRate * (opts.frameMs || 20)) / 1000)
    this.ratio = sampleRate / this.targetRate
    this.buffer = new Float32Array(this.frameSamples)
    this.filled = 0
    this.srcPos = 0
  }

  process(inputs) {
    const input = inputs[0]
    if (!input || input.length === 0) return true
    const ch = input[0]
    if (!ch) return true

    // 线性插值降采样。对语音而言足够，且开销远低于多相滤波。
    while (this.srcPos < ch.length) {
      const i = Math.floor(this.srcPos)
      const frac = this.srcPos - i
      const a = ch[i] || 0
      const b = i + 1 < ch.length ? ch[i + 1] : a
      this.buffer[this.filled++] = a + (b - a) * frac

      if (this.filled >= this.frameSamples) {
        const pcm = new Int16Array(this.frameSamples)
        for (let k = 0; k < this.frameSamples; k++) {
          const s = Math.max(-1, Math.min(1, this.buffer[k]))
          pcm[k] = s < 0 ? s * 0x8000 : s * 0x7fff
        }
        this.port.postMessage(pcm, [pcm.buffer])
        this.filled = 0
      }
      this.srcPos += this.ratio
    }
    this.srcPos -= ch.length
    return true
  }
}

registerProcessor('mic-processor', MicProcessor)
