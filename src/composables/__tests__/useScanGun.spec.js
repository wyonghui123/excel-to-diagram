import { describe, expect, it, vi } from 'vitest'
import { createScanAssembler, useScanGun } from '@/composables/useScanGun'

describe('createScanAssembler', () => {
  it('字符逐个输入后 Enter 返回完整扫码值', () => {
    const a = createScanAssembler({ minLength: 3 })
    let out = null
    ;['A', 'B', 'C'].forEach((k, i) => { out = a.push(k, 1000 + i * 10) })
    expect(out).toBeNull()
    expect(a.push('Enter', 1040)).toBe('ABC')
    expect(a.getBuffer()).toBe('')
  })

  it('间隔超过 maxGapMs 丢弃旧缓冲（人工慢速键入不误判）', () => {
    const a = createScanAssembler({ minLength: 1, maxGapMs: 120 })
    a.push('X', 1000)
    a.push('Y', 1400) // 超过 120ms，X 被丢弃
    expect(a.push('Enter', 1410)).toBe('Y')
  })

  it('长度不足 minLength 不产生扫码值', () => {
    const a = createScanAssembler({ minLength: 3 })
    a.push('A', 1)
    expect(a.push('Enter', 2)).toBeNull()
  })

  it('reset 清空缓冲', () => {
    const a = createScanAssembler({ minLength: 1 })
    a.push('Z', 1)
    a.reset()
    expect(a.push('Enter', 2)).toBeNull()
  })

  it('超过 maxLength 只保留尾部', () => {
    const a = createScanAssembler({ minLength: 1, maxLength: 4 })
    ;['1', '2', '3', '4', '5'].forEach((k, i) => a.push(k, i))
    expect(a.push('Enter', 10)).toBe('2345')
  })
})

describe('useScanGun', () => {
  it('pause 期间不回调，resume 后恢复', () => {
    const onScan = vi.fn()
    const gun = useScanGun({ onScan, minLength: 1 })
    gun.pause()
    gun.pushKey('A')
    gun.pushKey('Enter')
    expect(onScan).not.toHaveBeenCalled()

    gun.resume()
    gun.pushKey('B')
    gun.pushKey('Enter')
    expect(onScan).toHaveBeenCalledWith('B')
  })
})
