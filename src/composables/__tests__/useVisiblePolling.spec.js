import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { mount } from '@vue/test-utils'
import { useVisiblePolling } from '@/composables/useVisiblePolling'

let wrapper = null

/* eslint-disable max-lines-per-function -- 测试 describe 块按场景分组，可读性 > 单函数行数 */

function setHidden(value) {
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => value })
}

function mountPolling(callback, options) {
  const Comp = defineComponent({
    setup() {
      useVisiblePolling(callback, options)
      return () => h('div')
    }
  })
  wrapper = mount(Comp)
  return wrapper
}

describe('useVisiblePolling', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    setHidden(false)
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    vi.useRealTimers()
    delete document.hidden
  })

  it('每 15s 触发一次刷新', async () => {
    const callback = vi.fn()
    mountPolling(callback)

    await vi.advanceTimersByTimeAsync(15000)
    expect(callback).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(30000)
    expect(callback).toHaveBeenCalledTimes(3)
  })

  it('页面隐藏时暂停，回前台立即刷新并恢复计时', async () => {
    const callback = vi.fn()
    mountPolling(callback)

    setHidden(true)
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.advanceTimersByTimeAsync(30000)
    expect(callback).not.toHaveBeenCalled()

    setHidden(false)
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.advanceTimersByTimeAsync(0)
    expect(callback).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(15000)
    expect(callback).toHaveBeenCalledTimes(2)
  })

  it('同视图 in-flight 去重，上一次未结束不叠加', async () => {
    let resolveRun
    const callback = vi.fn(() => new Promise((resolve) => { resolveRun = resolve }))
    mountPolling(callback)

    await vi.advanceTimersByTimeAsync(15000)
    expect(callback).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(30000)
    expect(callback).toHaveBeenCalledTimes(1)

    resolveRun()
    await vi.advanceTimersByTimeAsync(15000)
    expect(callback).toHaveBeenCalledTimes(2)
  })

  it('online 事件立即刷新', async () => {
    const callback = vi.fn()
    mountPolling(callback)

    window.dispatchEvent(new Event('online'))
    await vi.advanceTimersByTimeAsync(0)
    expect(callback).toHaveBeenCalledTimes(1)
  })

  it('回调失败静默，不中断后续轮询', async () => {
    const callback = vi.fn().mockRejectedValue(new Error('boom'))
    mountPolling(callback)

    await vi.advanceTimersByTimeAsync(15000)
    await vi.advanceTimersByTimeAsync(15000)
    expect(callback).toHaveBeenCalledTimes(2)
  })

  it('卸载后停止轮询', async () => {
    const callback = vi.fn()
    const instance = mountPolling(callback)
    instance.unmount()
    wrapper = null

    await vi.advanceTimersByTimeAsync(30000)
    expect(callback).not.toHaveBeenCalled()
  })
})