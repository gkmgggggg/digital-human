import { useCallback, useEffect, useState } from 'react'

export interface AudioInputDevice {
  deviceId: string
  label: string
}

const STORAGE_KEY = 'dh.audio-input-device.v1'
const VIRTUAL_DEVICE =
  /(?:virtual|vb-audio|cable|voicemeeter|todesk|stereo mix|立体声混音|虚拟)/i
const PHYSICAL_MIC = /(?:realtek|microphone|麦克风|mic\b|usb audio)/i

/**
 * 枚举并持久化麦克风选择。设备标签只有在浏览器授予过麦克风权限后才会完整显示。
 * 未手工选择时优先实体麦克风，避免 Windows 默认输入指向 VB-Cable 等虚拟设备。
 */
export function useAudioInputDevices() {
  const [devices, setDevices] = useState<AudioInputDevice[]>([])
  const [deviceId, setDeviceId] = useState(() => readStoredDeviceId())

  const refresh = useCallback(async () => {
    if (!navigator.mediaDevices?.enumerateDevices) return

    try {
      const enumerated = await navigator.mediaDevices.enumerateDevices()
      const inputs = deduplicateInputs(enumerated)
      setDevices(inputs)
      setDeviceId((current) => {
        const next = inputs.some((device) => device.deviceId === current)
          ? current
          : (pickPreferredAudioInput(inputs)?.deviceId ?? '')
        storeDeviceId(next)
        return next
      })
    } catch {
      // 权限提示或瞬时设备切换失败不应阻止页面其余功能。
    }
  }, [])

  useEffect(() => {
    void refresh()
    navigator.mediaDevices?.addEventListener('devicechange', refresh)
    return () => navigator.mediaDevices?.removeEventListener('devicechange', refresh)
  }, [refresh])

  const selectDevice = useCallback((nextDeviceId: string) => {
    setDeviceId(nextDeviceId)
    storeDeviceId(nextDeviceId)
  }, [])

  return { devices, deviceId, selectDevice, refresh }
}

export function pickPreferredAudioInput(
  devices: readonly AudioInputDevice[],
): AudioInputDevice | undefined {
  return [...devices].sort((a, b) => deviceScore(b) - deviceScore(a))[0]
}

function deviceScore(device: AudioInputDevice): number {
  const label = device.label
  let score = 0
  if (label && !VIRTUAL_DEVICE.test(label)) score += 100
  if (PHYSICAL_MIC.test(label)) score += 30
  if (VIRTUAL_DEVICE.test(label)) score -= 200
  if (device.deviceId === 'default') score -= 10
  if (device.deviceId === 'communications') score -= 20
  return score
}

function deduplicateInputs(devices: readonly MediaDeviceInfo[]): AudioInputDevice[] {
  const inputs = devices.filter((device) => device.kind === 'audioinput')
  const explicit = inputs.filter(
    (device) => device.deviceId !== 'default' && device.deviceId !== 'communications',
  )
  const candidates = explicit.length > 0 ? explicit : inputs
  const seen = new Set<string>()

  return candidates.flatMap((device, index) => {
    if (!device.deviceId || seen.has(device.deviceId)) return []
    seen.add(device.deviceId)
    return [{ deviceId: device.deviceId, label: device.label || `麦克风 ${index + 1}` }]
  })
}

function readStoredDeviceId(): string {
  try {
    return window.localStorage.getItem(STORAGE_KEY) ?? ''
  } catch {
    return ''
  }
}

function storeDeviceId(deviceId: string): void {
  try {
    if (deviceId) window.localStorage.setItem(STORAGE_KEY, deviceId)
    else window.localStorage.removeItem(STORAGE_KEY)
  } catch {
    // 无痕模式或受限存储环境下只保留当前页面内的选择。
  }
}
