// [B3 自助 2026-12-17] 我的目标 / 我的绩效视图契约测试
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.setConfig({ testTimeout: 45000 })

const routerMocks = vi.hoisted(() => ({ push: vi.fn() }))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: {}, query: {} }),
  useRouter: () => routerMocks
}))

vi.mock('@/composables/useMessage', () => ({
  useMessage: () => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() })
}))

const apiMocks = vi.hoisted(() => ({
  listMyGoals: vi.fn(),
  createMyGoal: vi.fn(),
  updateMyGoal: vi.fn(),
  updateMyGoalProgress: vi.fn(),
  publishMyGoal: vi.fn(),
  listMyPerformance: vi.fn(),
  getMyPerformance: vi.fn(),
  submitMySelfEval: vi.fn(),
  acknowledgeMyPerformance: vi.fn(),
  listMyFeedbacks: vi.fn(),
  createMyAnytimeFeedback: vi.fn(),
  requestMyFeedback: vi.fn(),
  submitMyFeedback: vi.fn(),
  declineMyFeedback: vi.fn()
}))

vi.mock('@/utils/api', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    selfServiceApi: apiMocks
  }
})

const PageShellStub = {
  template: '<div><slot name="title-bar-actions" /><slot /></div>'
}
const AppCardStub = {
  props: ['title'],
  template: '<section><slot /></section>'
}
const DialogStub = {
  props: ['modelValue'],
  template: '<div v-if="modelValue"><slot /><slot name="footer" /></div>'
}
const mountOptions = {
  global: { stubs: { PageShell: PageShellStub, AppCard: AppCardStub, ElDialog: DialogStub } }
}

describe('GoalsView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMocks.listMyGoals.mockResolvedValue({
      success: true,
      data: {
        items: [
          { id: 1, goal_no: 'G-001', title: '提升年度营收', goal_type: 'PERFORMANCE', status: 'DRAFT', progress_pct: 0, period_start: '2026-01-01', period_end: '2026-12-31', weight: 1 },
          { id: 2, goal_no: 'G-002', title: '客户满意度', goal_type: 'OPERATIONAL', status: 'ACTIVE', progress_pct: 40, current_value: 40, target_value: 100, unit: '%', period_start: '2026-01-01', period_end: '2026-12-31', weight: 2 }
        ]
      }
    })
  })

  it('列出本人目标，草稿可发布/编辑，进行中可更新进度', async () => {
    const View = (await import('@/views/self-service/GoalsView.vue')).default
    const wrapper = mount(View, mountOptions)
    await flushPromises()

    expect(apiMocks.listMyGoals).toHaveBeenCalled()
    expect(wrapper.text()).toContain('G-001')
    expect(wrapper.text()).toContain('提升年度营收')
    const buttons = wrapper.findAll('button').map((btn) => btn.text())
    expect(buttons.some((text) => text.includes('发布'))).toBe(true)
    expect(buttons.some((text) => text.includes('编辑'))).toBe(true)
    expect(buttons.some((text) => text.includes('更新进度'))).toBe(true)
  })
})

describe('PerformanceView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMocks.listMyPerformance.mockResolvedValue({
      success: true,
      data: {
        items: [
          { id: 1, review_no: 'RV-001', status: 'SELF_EVAL', overall_score: null, acknowledged_at: null }
        ]
      }
    })
    apiMocks.listMyFeedbacks.mockResolvedValue({
      success: true,
      data: {
        employee_id: 7,
        items: [
          { id: 11, feedback_type: 'REQUESTED', status: 'REQUESTED', visibility: 'PUBLIC', subject_employee_id: 7, provider_employee_id: 7, body: '' },
          { id: 12, feedback_type: 'REQUESTED', status: 'REQUESTED', visibility: 'PUBLIC', subject_employee_id: 7, provider_employee_id: 8, body: '' }
        ]
      }
    })
    apiMocks.getMyPerformance.mockResolvedValue({
      success: true,
      data: {
        review: {
          id: 1,
          review_no: 'RV-001',
          status: 'SELF_EVAL',
          items: [{ id: 101, item_type: 'GOAL', title_snapshot: '年度营收', description_snapshot: '达成 1 亿', weight: 1 }],
          ratings: [],
          scale_levels: [{ id: 11, score: 5, label: '优秀', band_code: 'A' }],
          feedbacks: []
        }
      }
    })
  })

  it('评审列表加载并可查看详情（含评分档位下发）', async () => {
    const View = (await import('@/views/self-service/PerformanceView.vue')).default
    const wrapper = mount(View, mountOptions)
    await flushPromises()

    expect(wrapper.text()).toContain('RV-001')
    const detailBtn = wrapper.findAll('button').find((btn) => btn.text().includes('查看详情'))
    await detailBtn.trigger('click')
    await flushPromises()

    expect(apiMocks.getMyPerformance).toHaveBeenCalledWith(1)
    expect(wrapper.text()).toContain('年度营收')
    const optionLabels = wrapper.findAllComponents({ name: 'ElOption' }).map((option) => option.props('label'))
    expect(optionLabels).toContain('优秀 · 5 分')
  })

  it('仅我是提供者的待处理反馈显示提交/拒绝', async () => {
    const View = (await import('@/views/self-service/PerformanceView.vue')).default
    const wrapper = mount(View, mountOptions)
    await flushPromises()

    const buttons = wrapper.findAll('button').map((btn) => btn.text())
    expect(buttons.filter((text) => text.trim() === '提交')).toHaveLength(1)
    expect(buttons.filter((text) => text.trim() === '拒绝')).toHaveLength(1)
  })
})
