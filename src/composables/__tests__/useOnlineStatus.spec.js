import { describe, it, expect, vi, afterEach } from 'vitest'
import { defineComponent, h } from 'vue'
import { mount } from '@vue/test-utils'
import { useOnlineStatus } from '@/composables/useOnlineStatus'

function mountOnline(queue) {
  let api = null
  const Comp = defineComponent({
    setup() {
      api = useOnlineStatus({ queue })
      return () => h('div')
    }
  })
  const wrapper = mount(Comp)
  return { wrapper, get api() { return api } }
}

let wrapper
let api

function setup(queue) {
  const mounted = mountOnline(queue)
  wrapper = mounted.wrapper
  api = mounted.api
}

describe('useOnlineStatus', () => {
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    api = null
  })

  it('offline 事件只更新标识，不触发重放', () => {
    const queue = { replay: vi.fn() }
    setup(queue)

    window.dispatchEvent(new Event('offline'))
    expect(api.online.value).toBe(false)
    expect(queue.replay).not.toHaveBeenCalled()
  })

  it('online 事件恢复标识并触发一次队列重放', () => {
    const queue = { replay: vi.fn().mockResolvedValue({}) }
    setup(queue)

    window.dispatchEvent(new Event('offline'))
    window.dispatchEvent(new Event('online'))

    expect(api.online.value).toBe(true)
    expect(queue.replay).toHaveBeenCalledTimes(1)
  })

  it('卸载后不再响应事件', () => {
    const queue = { replay: vi.fn() }
    setup(queue)
    wrapper.unmount()

    window.dispatchEvent(new Event('online'))
    expect(queue.replay).not.toHaveBeenCalled()
    wrapper = null
  })
})