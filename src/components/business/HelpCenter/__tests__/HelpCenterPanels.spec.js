// [B6-T10 2026-12-15] 通用消息时间线 / 知识反馈面板契约测试
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMocks = vi.hoisted(() => ({
  listMessages: vi.fn(),
  postMessage: vi.fn(),
  getArticleFeedback: vi.fn()
}))

vi.mock('@/utils/api', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    helpdeskApi: apiMocks
  }
})

vi.mock('@/composables/useMessage', () => ({
  useMessage: () => ({ success: vi.fn(), error: vi.fn() })
}))

import CaseMessageTimeline from '@/components/business/HelpCenter/CaseMessageTimeline.vue'
import ArticleFeedbackPanel from '@/components/business/HelpCenter/ArticleFeedbackPanel.vue'

describe('CaseMessageTimeline', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('按 can_internal 决定是否展示内部备注栏', async () => {
    apiMocks.listMessages.mockResolvedValue({
      success: true,
      data: {
        can_internal: false,
        items: [
          { id: 1, visibility: 'PUBLIC', direction: 'EMPLOYEE', body: '公开问题', author_name: '员工A', created_at: '2026-12-15 10:00' }
        ]
      }
    })
    const wrapper = mount(CaseMessageTimeline, { props: { caseId: 7 } })
    await flushPromises()

    expect(wrapper.text()).toContain('公开问题')
    expect(wrapper.findAll('.case-messages__column')).toHaveLength(1)
    expect(wrapper.text()).not.toContain('内部备注')
  })

  it('有权限时分栏展示 PUBLIC / INTERNAL 并发送内部备注', async () => {
    apiMocks.listMessages.mockResolvedValue({
      success: true,
      data: {
        can_internal: true,
        items: [
          { id: 1, visibility: 'PUBLIC', direction: 'AGENT', body: '公开回复', author_name: '客服A', created_at: '2026-12-15 10:00' },
          { id: 2, visibility: 'INTERNAL', direction: 'AGENT', body: '内部判断', author_name: '客服A', created_at: '2026-12-15 10:01' }
        ]
      }
    })
    apiMocks.postMessage.mockResolvedValue({ success: true, data: {} })

    const wrapper = mount(CaseMessageTimeline, { props: { caseId: 7 } })
    await flushPromises()

    expect(wrapper.findAll('.case-messages__column')).toHaveLength(2)
    expect(wrapper.text()).toContain('内部判断')

    const textareas = wrapper.findAll('textarea')
    await textareas[1].setValue('需要升级')
    const buttons = wrapper.findAll('button')
    const noteButton = buttons[buttons.length - 1]
    await noteButton.trigger('click')
    await flushPromises()

    expect(apiMocks.postMessage).toHaveBeenCalledWith(7, {
      body: '需要升级',
      visibility: 'INTERNAL'
    })
  })
})

describe('ArticleFeedbackPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('展示读时聚合统计与原因 label', async () => {
    apiMocks.getArticleFeedback.mockResolvedValue({
      success: true,
      data: {
        stats: { total: 2, helpful_count: 1, not_helpful_count: 1, helpful_rate: 0.5 },
        items: [
          { id: 1, helpful: 1, reason_code: '', source_label: '文章', created_at: '2026-12-15' },
          { id: 2, helpful: 0, reason_code: 'OUTDATED', reason_label: '内容过时', source_label: '搜索', created_at: '2026-12-15' }
        ]
      }
    })
    const wrapper = mount(ArticleFeedbackPanel, { props: { articleId: 3 } })
    await flushPromises()

    expect(wrapper.text()).toContain('50%')
    expect(wrapper.text()).toContain('内容过时')
    expect(wrapper.text()).toContain('反馈总数')
  })
})
