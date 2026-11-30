/**
 * StateTransitionButtons 工单命令入口测试（M1）
 *
 * 守：work_order 状态迁移一律走后端下发的 commandEndpoint（专用命令接口），
 *     未下发时显式报错、不回落到通用 BO 更新；其它对象仍走 apiV2.put。
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'

vi.mock('@/utils/httpClient', () => ({
  apiV1: { post: vi.fn() },
  apiV2: { get: vi.fn(), put: vi.fn() },
}))

vi.mock('@/composables/useCrudMessage', () => ({
  useCrudMessage: () => ({
    stateChanged: vi.fn(),
    stateChangeFailed: vi.fn(),
  }),
}))

vi.mock('@/components/common/AppButton/AppButton.vue', () => ({
  default: {
    name: 'AppButton',
    template: '<button @click="$emit(\'click\')"><slot /></button>',
  },
}))

import { apiV1, apiV2 } from '@/utils/httpClient'
import StateTransitionButtons from '@/components/bo/StateTransitionButtons.vue'

const ACCEPT = {
  id: 'accept_work_order',
  label: '受理',
  stateField: 'status',
  toState: 'In Progress',
  commandEndpoint: '/work-orders/21/start',
  available: true,
}

const mountButtons = (objectType) => mount(StateTransitionButtons, {
  props: { objectType, objectId: 21, autoLoad: false },
  global: { stubs: { 'el-dialog': true } },
})

beforeEach(() => {
  vi.clearAllMocks()
  apiV1.post.mockResolvedValue({ success: true, data: { id: 21 } })
  apiV2.put.mockResolvedValue({ success: true, data: { id: 21 } })
  apiV2.get.mockResolvedValue({ success: true, data: [] })
})

describe('StateTransitionButtons 工单命令入口', () => {
  it('work_order 受理走 commandEndpoint 而非通用更新', async () => {
    const wrapper = mountButtons('work_order')

    await wrapper.vm.executeTransition(ACCEPT)

    expect(apiV1.post).toHaveBeenCalledWith('/work-orders/21/start', {})
    expect(apiV2.put).not.toHaveBeenCalled()
  })

  it('work_order 缺少 commandEndpoint 时显式报错且不回落到通用更新', async () => {
    const wrapper = mountButtons('work_order')

    await wrapper.vm.executeTransition({
      id: 'hold_work_order',
      label: '挂起',
      stateField: 'status',
      toState: 'Waiting',
      available: true,
    })

    expect(apiV1.post).not.toHaveBeenCalled()
    expect(apiV2.put).not.toHaveBeenCalled()
    expect(wrapper.emitted('error')).toBeTruthy()
  })

  it('普通对象的状态迁移不受影响', async () => {
    const wrapper = mountButtons('project')

    await wrapper.vm.executeTransition({
      id: 'start',
      label: '开始',
      stateField: 'status',
      toState: 'In Progress',
      available: true,
    })

    expect(apiV2.put).toHaveBeenCalledWith('/bo/project/21', { status: 'In Progress' })
    expect(apiV1.post).not.toHaveBeenCalled()
  })

  it('work_order 关单走专用入口', async () => {
    const wrapper = mountButtons('work_order')

    await wrapper.vm.executeTransition({
      id: 'close_work_order',
      label: '关单',
      stateField: 'status',
      toState: 'Closed',
      commandEndpoint: '/work-orders/21/close',
      available: true,
    })

    expect(apiV1.post).toHaveBeenCalledWith('/work-orders/21/close', {})
    expect(apiV2.put).not.toHaveBeenCalled()
  })

  it('work_order 取消走专用入口', async () => {
    const wrapper = mountButtons('work_order')

    await wrapper.vm.executeTransition({
      id: 'cancel_work_order',
      label: '取消',
      stateField: 'status',
      toState: 'Cancelled',
      commandEndpoint: '/work-orders/21/cancel',
      inputFields: [],
      available: true,
    })

    expect(apiV1.post).toHaveBeenCalledWith('/work-orders/21/cancel', {})
    expect(apiV2.put).not.toHaveBeenCalled()
  })
})
