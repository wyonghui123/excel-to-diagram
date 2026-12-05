import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import OutboxSheet from '@/components/mobile/OutboxSheet.vue'

function makeQueue(entries) {
  return {
    list: vi.fn().mockResolvedValue(entries),
    remove: vi.fn().mockResolvedValue(undefined),
    replay: vi.fn().mockResolvedValue(undefined),
    clearAll: vi.fn().mockResolvedValue(undefined)
  }
}

function conflictEntry(overrides = {}) {
  return {
    opId: 'op-1',
    kind: 'confirm',
    taskId: 42,
    status: 'conflict',
    attempts: 2,
    updatedAt: Date.UTC(2026, 11, 5, 8, 0, 0),
    lastError: '任务已完成',
    ...overrides
  }
}

describe('OutboxSheet 冲突处理', () => {
  it('冲突条目展示冲突文案与刷新/丢弃操作', async () => {
    const queue = makeQueue([conflictEntry()])
    const wrapper = mount(OutboxSheet, { props: { queue } })
    await flushPromises()

    expect(wrapper.text()).toContain('冲突待处理')
    expect(wrapper.text()).toContain('任务 42')
    const buttons = wrapper.findAll('.outbox-sheet__mini')
    expect(buttons.map((b) => b.text())).toEqual(['刷新任务', '丢弃'])
  })

  it('点击「刷新任务」抛出 refresh-task 事件并带 taskId', async () => {
    const queue = makeQueue([conflictEntry()])
    const wrapper = mount(OutboxSheet, { props: { queue } })
    await flushPromises()

    await wrapper.findAll('.outbox-sheet__mini')[0].trigger('click')

    expect(wrapper.emitted('refresh-task')).toBeTruthy()
    expect(wrapper.emitted('refresh-task')[0]).toEqual([42])
  })

  it('点击「丢弃」调用 remove 并抛出 changed 事件', async () => {
    const queue = makeQueue([conflictEntry()])
    const wrapper = mount(OutboxSheet, { props: { queue } })
    await flushPromises()

    await wrapper.findAll('.outbox-sheet__mini')[1].trigger('click')
    await flushPromises()

    expect(queue.remove).toHaveBeenCalledWith('op-1')
    expect(wrapper.emitted('changed')).toBeTruthy()
  })

  it('空队列显示空态文案且操作按钮禁用', async () => {
    const queue = makeQueue([])
    const wrapper = mount(OutboxSheet, { props: { queue } })
    await flushPromises()

    expect(wrapper.text()).toContain('暂无待重放操作')
    expect(wrapper.find('.outbox-sheet__primary').attributes('disabled')).toBeDefined()
    expect(wrapper.find('.outbox-sheet__danger').attributes('disabled')).toBeDefined()
  })
})