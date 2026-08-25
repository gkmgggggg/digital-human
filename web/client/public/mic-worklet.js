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
    // 真实 USB/板载声卡经常暴露为双声道，但麦克风信号只落在其中一路。
    // 不能固定读取 input[0]：VB-Cable 等虚拟设备通常是单声道，所以旧实现会表现为
    // “虚拟麦克风正常、真实麦克风全零”。每个渲染块选择能量最高的声道，既保留
    // 单路麦克风的原始增益，也避免简单平均时被静音声道把音量减半。
    let ch = input[0]
    let bestEnergy = -1
    for (const candidate of input) {
      let energy = 0
      for (let i = 0; i < candidate.length; i++) {
        energy += candidate[i] * candidate[i]
      }
      if (energy > bestEnergy) {
        bestEnergy = energy
        ch = candidate
      }
    }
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
