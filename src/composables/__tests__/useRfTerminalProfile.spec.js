import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick } from 'vue'
import { mount } from '@vue/test-utils'
import {
  DEFAULT_RF_PROFILE, profileFromWidth, useRfTerminalProfile
} from '@/composables/useRfTerminalProfile'

/* eslint-disable max-lines-per-function -- 测试 describe 块按场景分组，可读性 > 单函数行数 */

const wrappers = []

/** 统一挂载：生命周期钩子只在 setup 内注册，避免测试告警。 */
function mountProfile(options = {}) {
  let api = null
  const Comp = defineComponent({
    setup() {
      api = useRfTerminalProfile({
        user: 'u1',
        storage: localStorage,
        ...options
      })
      return () => h('div', api.profile.value)
    }
  })
  const instance = mount(Comp)
  wrappers.push(instance)
  return { instance, api: () => api }
}

describe('useRfTerminalProfile', () => {
  beforeEach(() => localStorage.clear())
  afterEach(() => {
    while (wrappers.length) wrappers.pop().unmount()
    localStorage.clear()
    vi.useRealTimers()
  })

  it('屏宽三档：<600 pda / <1024 tablet / 其余 desktop', () => {
    expect(profileFromWidth(320)).toBe('pda')
    expect(profileFromWidth(599)).toBe('pda')
    expect(profileFromWidth(600)).toBe('tablet')
    expect(profileFromWidth(1023)).toBe('tablet')
    expect(profileFromWidth(1024)).toBe('desktop')
    expect(profileFromWidth(0)).toBe(DEFAULT_RF_PROFILE)
  })

  it('无覆盖时 capabilities.ui_profile 优先于屏宽', () => {
    const backend = mountProfile({ width: () => 320, capabilities: { ui_profile: 'desktop' } })
    expect(backend.instance.text()).toBe('desktop')

    const invalid = mountProfile({ width: () => 320, capabilities: { ui_profile: 'projector' } })
    expect(invalid.instance.text()).toBe('pda')
  })

  it('本地覆盖优先于 capabilities 与屏宽，并持久化', async () => {
    const options = {
      width: () => 320,
      capabilities: () => ({ ui_profile: 'desktop' })
    }
    const first = mountProfile(options)
    expect(first.instance.text()).toBe('desktop')
    expect(first.api().setProfile('tablet')).toBe(true)
    await nextTick()
    expect(first.instance.text()).toBe('tablet')
    expect(localStorage.getItem('rf:profile:u1')).toBe('tablet')

    // 重新进入仍读本地覆盖
    const reloaded = mountProfile(options)
    expect(reloaded.instance.text()).toBe('tablet')
  })

  it('非法覆盖被拒绝，清除覆盖后回落 capabilities', async () => {
    const { instance, api } = mountProfile({
      width: () => 800,
      capabilities: { ui_profile: 'pda' }
    })
    expect(api().setProfile('watch')).toBe(false)
    expect(instance.text()).toBe('pda')
    api().setProfile('desktop')
    await nextTick()
    expect(instance.text()).toBe('desktop')
    api().clearOverride()
    await nextTick()
    expect(instance.text()).toBe('pda')
    expect(localStorage.getItem('rf:profile:u1')).toBeNull()
  })

  it('resize 后 200ms 去抖重算，期间保持不变', async () => {
    vi.useFakeTimers()
    let current = 320
    const { instance } = mountProfile({ width: () => current })
    expect(instance.text()).toBe('pda')

    current = 1280
    window.dispatchEvent(new Event('resize'))
    expect(instance.text()).toBe('pda')

    await vi.advanceTimersByTimeAsync(199)
    expect(instance.text()).toBe('pda')

    await vi.advanceTimersByTimeAsync(1)
    expect(instance.text()).toBe('desktop')
  })

  it('连续 resize 只按最后一次计算', async () => {
    vi.useFakeTimers()
    let current = 320
    const { instance } = mountProfile({ width: () => current })

    current = 700
    window.dispatchEvent(new Event('resize'))
    await vi.advanceTimersByTimeAsync(100)
    current = 1200
    window.dispatchEvent(new Event('resize'))
    await vi.advanceTimersByTimeAsync(199)
    expect(instance.text()).toBe('pda')

    await vi.advanceTimersByTimeAsync(1)
    expect(instance.text()).toBe('desktop')
  })

  it('orientationchange 同样触发去抖重算', async () => {
    vi.useFakeTimers()
    let current = 1200
    const { instance } = mountProfile({ width: () => current })
    expect(instance.text()).toBe('desktop')

    current = 360
    window.dispatchEvent(new Event('orientationchange'))
    await vi.advanceTimersByTimeAsync(200)
    expect(instance.text()).toBe('pda')
  })
})