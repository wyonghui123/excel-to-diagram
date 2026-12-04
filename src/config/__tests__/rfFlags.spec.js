import { describe, expect, it } from 'vitest'
import { isCameraScanAvailable, rfFlags } from '@/config/rfFlags'

function fakeWindow(overrides = {}) {
  return {
    isSecureContext: true,
    BarcodeDetector: function BarcodeDetector() {},
    navigator: { mediaDevices: { getUserMedia: () => {} } },
    ...overrides
  }
}

describe('isCameraScanAvailable', () => {
  it('默认开关关闭 → 不可用', () => {
    expect(rfFlags.cameraScanEnabled).toBe(false)
    expect(isCameraScanAvailable({ window: fakeWindow() })).toBe(false)
  })

  it('开关打开且能力齐备 → 可用', () => {
    expect(isCameraScanAvailable({ flag: true, window: fakeWindow() })).toBe(true)
  })

  it('非安全上下文 / 无 BarcodeDetector / 无 getUserMedia 任一缺失 → 不可用', () => {
    expect(isCameraScanAvailable({ flag: true, window: fakeWindow({ isSecureContext: false }) }))
      .toBe(false)
    expect(isCameraScanAvailable({ flag: true, window: fakeWindow({ BarcodeDetector: undefined }) }))
      .toBe(false)
    expect(isCameraScanAvailable({
      flag: true,
      window: fakeWindow({ navigator: { mediaDevices: {} } })
    })).toBe(false)
    expect(isCameraScanAvailable({ flag: true, window: null })).toBe(false)
  })
})