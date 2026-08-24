/**
 * 媒体通道二进制分帧 —— 与后端 dh_app/media/framing.py 严格对齐。
 *
 * 格式（大端）：[1B type][8B pts_us][4B length][payload]
 */

export const HEADER_SIZE = 13

export const FrameType = {
  AUDIO: 0x01,
  VIDEO_KEY: 0x02,
  VIDEO_DELTA: 0x03,
  VIDEO_CONFIG: 0x04,
  MIC_AUDIO: 0x10,
} as const

export type FrameTypeValue = (typeof FrameType)[keyof typeof FrameType]

export interface MediaFrame {
  type: FrameTypeValue
  ptsUs: number
  payload: Uint8Array
}

export function encodeFrame(type: FrameTypeValue, ptsUs: number, payload: Uint8Array): ArrayBuffer {
  const buf = new ArrayBuffer(HEADER_SIZE + payload.byteLength)
  const view = new DataView(buf)
  view.setUint8(0, type)
  // pts 用 BigInt 写入 —— Number 在 2^53 后失精，长会话会导致同步漂移
  view.setBigUint64(1, BigInt(Math.max(0, Math.trunc(ptsUs))), false)
  view.setUint32(9, payload.byteLength, false)
  new Uint8Array(buf, HEADER_SIZE).set(payload)
  return buf
}

export function decodeFrame(data: ArrayBuffer): MediaFrame {
  if (data.byteLength < HEADER_SIZE) {
    throw new Error(`帧过短: ${data.byteLength} < ${HEADER_SIZE}`)
  }
  const view = new DataView(data)
  const type = view.getUint8(0) as FrameTypeValue
  const ptsUs = Number(view.getBigUint64(1, false))
  const length = view.getUint32(9, false)
  const body = new Uint8Array(data, HEADER_SIZE)
  if (body.byteLength !== length) {
    throw new Error(`长度不符: 声明 ${length}, 实际 ${body.byteLength}`)
  }
  return { type, ptsUs, payload: body }
}

export function isVideoFrame(t: FrameTypeValue): boolean {
  return t === FrameType.VIDEO_KEY || t === FrameType.VIDEO_DELTA
}
