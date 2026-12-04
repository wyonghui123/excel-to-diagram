import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { useRfPreferences } from '../useRfPreferences'

/* eslint-disable max-lines-per-function -- 测试 describe 块按场景分组，可读性 > 单函数行数 */

const KEY = 'rf:prefs:u1'

describe('useRfPreferences', () => {
  beforeEach(() => localStorage.clear())
  afterEach(() => localStorage.clear())

  it('默认 guided + 声音 + 震动 + 不自动连续作业', () => {
    const prefs = useRfPreferences({ user: 'u1', storage: localStorage })
    expect(prefs.mode.value).toBe('guided')
    expect(prefs.sound.value).toBe(true)
    expect(prefs.vibrate.value).toBe(true)
    expect(prefs.autoNext.value).toBe(false)
  })

  it('切换模式与反馈通道后持久化', () => {
    const prefs = useRfPreferences({ user: 'u1', storage: localStorage })
    expect(prefs.setMode('fast')).toBe(true)
    prefs.setSound(false)
    prefs.setVibrate(false)
    prefs.setAutoNext(true)

    const reloaded = useRfPreferences({ user: 'u1', storage: localStorage })
    expect(reloaded.mode.value).toBe('fast')
    expect(reloaded.sound.value).toBe(false)
    expect(reloaded.vibrate.value).toBe(false)
    expect(reloaded.autoNext.value).toBe(true)
    expect(JSON.parse(localStorage.getItem(KEY))).toEqual({
      mode: 'fast', sound: false, vibrate: false, autoNext: true
    })
  })

  it('非法模式被拒绝且不写入', () => {
    const prefs = useRfPreferences({ user: 'u1', storage: localStorage })
    expect(prefs.setMode('turbo')).toBe(false)
    expect(prefs.mode.value).toBe('guided')
    expect(localStorage.getItem(KEY)).toBeNull()
  })

  it('损坏 JSON 与非法字段回落到默认值', () => {
    localStorage.setItem(KEY, '{oops')
    expect(useRfPreferences({ user: 'u1', storage: localStorage }).mode.value).toBe('guided')

    localStorage.setItem(KEY, JSON.stringify({ mode: 'x', sound: 'yes', vibrate: 0 }))
    const prefs = useRfPreferences({ user: 'u1', storage: localStorage })
    expect(prefs.mode.value).toBe('guided')
    expect(prefs.sound.value).toBe(true)
    expect(prefs.vibrate.value).toBe(true)
  })

  it('身份缺失时仅内存态，不写 key', () => {
    const prefs = useRfPreferences({ user: '', storage: localStorage })
    prefs.setMode('fast')
    expect(prefs.mode.value).toBe('fast')
    expect(localStorage.length).toBe(0)
  })
})