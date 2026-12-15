// [B6-T10 2026-12-15] 通用员工帮助中心视图契约测试
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.setConfig({ testTimeout: 45000 })

const routerMocks = vi.hoisted(() => ({
  push: vi.fn()
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '1' }, query: {} }),
  useRouter: () => routerMocks
}))

vi.mock('@/composables/useMessage', () => ({
  useMessage: () => ({ success: vi.fn(), error: vi.fn() })
}))

const apiMocks = vi.hoisted(() => ({
  getTypes: vi.fn(),
  listArticles: vi.fn(),
  getArticle: vi.fn(),
  submitArticleFeedback: vi.fn(),
  createCase: vi.fn(),
  listCases: vi.fn(),
  getCase: vi.fn(),
  postMessage: vi.fn(),
  closeCase: vi.fn(),
  reopenCase: vi.fn(),
  submitCsat: vi.fn()
}))

vi.mock('@/utils/api', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    selfHelpApi: apiMocks
  }
})

const PageShellStub = {
  template: '<div><slot name="title-bar-actions" /><slot /></div>'
}
const AppCardStub = {
  props: ['title'],
  template: '<section><slot /></section>'
}
const mountOptions = {
  global: { stubs: { PageShell: PageShellStub, AppCard: AppCardStub } }
}

describe('HelpCenterView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMocks.listArticles.mockResolvedValue({
      success: true,
      data: {
        items: [
          { id: 1, title: '报销流程说明', summary: '一句话结论', category_code: 'BENEFIT', article_no: 'KB-1', helpful_rate: 0.8 }
        ]
      }
    })
  })

  it('可建单类型与分类来自服务端下发，不写死 HR', async () => {
    apiMocks.getTypes.mockResolvedValue({
      success: true,
      data: {
        items: [
          { code: 'ANY_SERVICE_TYPE', name: '通用服务类型', description: '类型描述', kb_category: 'BENEFIT', reasons: [{ value: 'R1', label: '原因一' }] }
        ],
        categories: [{ value: 'BENEFIT', label: '福利' }],
        feedback_reasons: [{ value: 'OUTDATED', label: '内容过时' }]
      }
    })
    const View = (await import('@/views/self/HelpCenterView.vue')).default
    const wrapper = mount(View, mountOptions)
    await flushPromises()

    const optionLabels = wrapper.findAllComponents({ name: 'ElOption' })
      .map((option) => option.props('label'))
    expect(optionLabels).toContain('通用服务类型')
    expect(optionLabels).toContain('福利')
    expect(wrapper.text()).toContain('报销流程说明')
    expect(wrapper.text()).not.toContain('HR_')
  })
})

describe('FixedSelfHelpViews', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('MyHelpCasesView 展示当前登录人工单', async () => {
    apiMocks.listCases.mockResolvedValue({
      success: true,
      data: { items: [{ id: 1, case_no: 'CASE-001', title: '请假异常', status: 'open', opened_at: '2026-12-15' }] }
    })
    const View = (await import('@/views/self/MyHelpCasesView.vue')).default
    const wrapper = mount(View, mountOptions)
    await flushPromises()
    expect(wrapper.text()).toContain('CASE-001')
    expect(wrapper.text()).toContain('请假异常')
  })

  it('HelpCaseDetailView 动作可用性来自 available_actions', async () => {
    apiMocks.getCase.mockResolvedValue({
      success: true,
      data: {
        case: { id: 1, case_no: 'CASE-001', title: '请假异常', status: 'resolved', severity: 'minor', description: '描述' },
        messages: [{ id: 1, direction: 'EMPLOYEE', body: '我的问题', author_name: '我', created_at: '2026-12-15' }],
        csat: { enabled: true, submitted: false },
        available_actions: [
          { code: 'close', enabled: true, reason: '' },
          { code: 'reopen', enabled: false, reason: '不可重开' },
          { code: 'csat', enabled: true, reason: '' }
        ]
      }
    })
    const View = (await import('@/views/self/HelpCaseDetailView.vue')).default
    const wrapper = mount(View, mountOptions)
    await flushPromises()

    expect(wrapper.text()).toContain('我的问题')
    const buttons = wrapper.findAll('button')
    const closeBtn = buttons.find((btn) => btn.text().includes('\u5173\u95ed\u5de5\u5355'))
    const reopenBtn = buttons.find((btn) => btn.text().includes('\u91cd\u5f00\u5de5\u5355'))
    expect(closeBtn.attributes('disabled')).toBeUndefined()
    expect(reopenBtn.attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('本次服务满意度')
  })
})
