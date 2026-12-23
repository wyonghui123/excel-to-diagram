import { defineComponent, h, reactive, ref } from 'vue'
import { mount, flushPromises } from '@vue/test-utils'

vi.mock('@/services/domain/X1/docFlowService', () => ({
  fetchEffectiveRules: vi.fn(),
  fetchDocFlowCapabilities: vi.fn(),
}))

import * as docFlowService from '@/services/domain/X1/docFlowService'
import { useDetailPageView } from '../useDetailPageView'

function mountView(overrides = {}) {
  const captured = { value: null }
  const Harness = defineComponent({
    setup() {
      const props = reactive({
        objectType: 'sales_order',
        id: 9,
        ...overrides,
      })
      captured.value = useDetailPageView({
        props,
        authStore: { hasPermission: () => true },
        entityMeta: ref(null),
        effectiveMode: ref('view'),
        data: ref({}),
        internalEditing: ref(false),
        objectName: ref('SO-1'),
      })
      return () => h('div')
    },
  })
  const wrapper = mount(Harness)
  return { wrapper, captured }
}

describe('useDetailPageView DocFlow capabilities [Q-T3]', () => {
  afterEach(() => {
    vi.clearAllMocks()
  })

  it('从后端 capabilities 注入写开关/禁用原因/允许规则白名单', async () => {
    docFlowService.fetchEffectiveRules.mockResolvedValue({
      rules: [{ rule_id: 'r-red', source_bo: 'sales_order', target_bo: 'red_doc' }],
    })
    docFlowService.fetchDocFlowCapabilities.mockResolvedValue({
      bo: 'sales_order',
      id: '9',
      adjust_write: true,
      blocked_reason: '',
      allowed_rule_ids: ['r-red'],
      allowed_edge_kinds: ['red_ink'],
      rules: [{ rule_id: 'r-red', edge_kind: 'red_ink' }],
    })
    const { captured } = mountView()
    await flushPromises()
    expect(docFlowService.fetchDocFlowCapabilities).toHaveBeenCalledWith({
      bo: 'sales_order',
      id: 9,
    })
    expect(captured.value.docFlowMatched.value).toBe(true)
    expect(captured.value.docFlowWriteEnabled.value).toBe(true)
    expect(captured.value.docFlowWriteDisabledReason.value).toBe('')
    expect(captured.value.docFlowAllowedRuleIds.value).toEqual(['r-red'])
  })

  it('capabilities 失败或禁用时保守只读并给出原因', async () => {
    docFlowService.fetchEffectiveRules.mockResolvedValue({
      rules: [{ rule_id: 'r-red', source_bo: 'sales_order', target_bo: 'red_doc' }],
    })
    docFlowService.fetchDocFlowCapabilities.mockResolvedValue({
      adjust_write: false,
      blocked_reason: '当前对象未配置红字/部分冲销调整规则',
      allowed_rule_ids: [],
    })
    const { captured } = mountView()
    await flushPromises()
    expect(captured.value.docFlowWriteEnabled.value).toBe(false)
    expect(captured.value.docFlowWriteDisabledReason.value)
      .toContain('未配置红字/部分冲销调整规则')
    expect(captured.value.docFlowAllowedRuleIds.value).toEqual([])

    docFlowService.fetchDocFlowCapabilities.mockRejectedValueOnce(new Error('boom'))
    const failed = mountView({ objectType: 'other_bo', id: 10 })
    await flushPromises()
    expect(failed.captured.value.docFlowWriteEnabled.value).toBe(false)
    expect(failed.captured.value.docFlowWriteDisabledReason.value).toBe('')
  })
})
