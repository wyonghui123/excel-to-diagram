import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { defineComponent, h, nextTick, reactive, ref } from 'vue'
import GenericObjectList from '@/components/business/object/GenericObjectList.vue'
import DetailPageContent from '@/components/business/DetailPage/DetailPageContent.vue'
import { useDetailPageView } from '@/components/business/DetailPage/useDetailPageView'
import { isFeatureEnabled } from '@/utils/featureFlags'

vi.mock('@/utils/featureFlags', () => ({
  isFeatureEnabled: vi.fn(),
}))

vi.mock('@/services/domain/X1/docFlowService', () => ({
  fetchEffectiveRules: vi.fn(),
  fetchSources: vi.fn(),
  runSimulate: vi.fn(),
  listRules: vi.fn(),
  deriveDocuments: vi.fn(),
}))

const tenantState = reactive({ currentTenantId: 'tenant-a', bootstrapVersion: 0 })
vi.mock('@/stores/tenantStore', () => ({
  useTenantStore: () => tenantState,
}))

import * as svc from '@/services/domain/X1/docFlowService'

const mountedWrappers = []
function mountTracked(...args) {
  const wrapper = mount(...args)
  mountedWrappers.push(wrapper)
  return wrapper
}

afterEach(() => {
  while (mountedWrappers.length) mountedWrappers.pop().unmount()
})

function makeRule(overrides = {}) {
  return {
    rule_id: 'r-push',
    source_bo: 'sales_order',
    target_bo: 'outbound_order',
    flow_direction: 'push',
    source_columns: [{ field: 'code', label: '单号' }],
    target_fields: { head: [], line: [] },
    derived_capabilities: { selection_modes: ['push', 'select'], two_level: false, flow_direction: 'push' },
    rule_permissions: { source_read: true, target_create: true, target_update: false, append: false },
    append_available: false,
    append_blocked_reason: 'DOC_FLOW_APPEND_UNSUPPORTED',
    blocked_reason: 'DOC_FLOW_APPEND_UNSUPPORTED',
    ...overrides,
  }
}

function appendRule(overrides = {}) {
  return makeRule({
    rule_id: 'r-append',
    flow_direction: 'append',
    derived_capabilities: { selection_modes: ['append'], two_level: true, flow_direction: 'append' },
    target_fields: { head: [{ field: 'code', label: '单号' }], line: [] },
    rule_permissions: { source_read: true, target_create: true, target_update: false, append: true },
    append_available: true,
    append_blocked_reason: '',
    blocked_reason: '',
    ...overrides,
  })
}

function sourceData() {
  return {
    items: [
      { source_id: 1, code: 'UP-1', eligible: true, already_linked: false },
      { source_id: 2, code: 'UP-2', eligible: false, already_linked: true, blocked_reason: 'ALREADY_LINKED' },
    ],
    columns: [{ field: 'code', label: '单号' }],
    total: 2,
    page: 1,
    page_size: 20,
  }
}

const MetaListPageStub = {
  name: 'MetaListPage',
  props: ['objectType', 'options', 'initialFilters', 'enableDetail', 'enableAutoCrud', 'extraBatchActions', 'cellRenderers'],
  emits: ['detail', 'row-dblclick', 'batch-action'],
  template: '<div data-test="meta-list-page" />',
  methods: { refresh() {} },
}

const DocFlowDerivePanelStub = {
  name: 'DocFlowDerivePanel',
  props: ['modelValue', 'ruleId', 'ruleLabel', 'preselectedIds'],
  emits: ['update:modelValue', 'done'],
  template: '<div data-test="old-doc-flow-panel" :data-rule-id="ruleId" />',
}

const commonStubs = {
  MetaListPage: MetaListPageStub,
  DocFlowDerivePanel: DocFlowDerivePanelStub,
  teleport: true,
}

beforeEach(() => {
  vi.clearAllMocks()
  tenantState.currentTenantId = 'tenant-a'
  tenantState.bootstrapVersion = 0
  isFeatureEnabled.mockReturnValue(true)
  svc.fetchEffectiveRules.mockResolvedValue({ rules: [makeRule()], total: 1 })
  svc.fetchSources.mockResolvedValue(sourceData())
})

describe('GenericObjectList 入口接入与灰度 [S9-5 U2-03]', () => {
  it('开启灰度：走 Launcher（push/pull），不调用已废弃首规则 listRules', async () => {
    svc.fetchEffectiveRules.mockImplementation(async (params) => {
      if (params?.source_bo) return { rules: [makeRule({ rule_id: 'push-1' })], total: 1 }
      if (params?.target_bo) {
        return {
          rules: [makeRule({
            rule_id: 'pull-1',
            flow_direction: 'pull',
            derived_capabilities: { selection_modes: ['select'], two_level: false, flow_direction: 'pull' },
          })],
          total: 1,
        }
      }
      return { rules: [], total: 0 }
    })

    const wrapper = mountTracked(GenericObjectList, {
      props: { objectType: 'sales_order' },
      global: { stubs: commonStubs },
    })
    await flushPromises()

    expect(svc.listRules).not.toHaveBeenCalled()
    expect(svc.fetchEffectiveRules).toHaveBeenCalledWith({ source_bo: 'sales_order' })
    expect(svc.fetchEffectiveRules).toHaveBeenCalledWith({ target_bo: 'sales_order' })

    const actions = wrapper.findComponent(MetaListPageStub).props('extraBatchActions')
    expect(actions.map((a) => a.key)).toEqual(['doc_flow_derive', 'doc_flow_pull'])
    expect(wrapper.find('[data-test="old-doc-flow-panel"]').exists()).toBe(false)
    expect(svc.deriveDocuments).not.toHaveBeenCalled()
  })

  it('开启灰度：批量动作打开 Launcher 并带入勾选行（取消无写请求）', async () => {
    const wrapper = mountTracked(GenericObjectList, {
      props: { objectType: 'sales_order' },
      global: { stubs: commonStubs },
    })
    await flushPromises()

    const meta = wrapper.findComponent(MetaListPageStub)
    meta.vm.$emit('batch-action', {
      action: { key: 'doc_flow_derive' },
      selectedIds: [11, 12],
    })
    await nextTick()
    await flushPromises()

    const launchers = wrapper.findAllComponents({ name: 'DocFlowDeriveLauncher' })
    expect(launchers).toHaveLength(2)
    const pushLauncher = launchers[0]
    expect(pushLauncher.props('modelValue')).toBe(true)
    expect(pushLauncher.props('selectedIds')).toEqual([11, 12])
    expect(pushLauncher.props('direction')).toBe('push')
    expect(svc.deriveDocuments).not.toHaveBeenCalled()

    // 打开 pull 入口
    meta.vm.$emit('batch-action', { action: { key: 'doc_flow_pull' }, selectedIds: [] })
    await nextTick()
    expect(launchers[1].props('modelValue')).toBe(true)
    expect(svc.deriveDocuments).not.toHaveBeenCalled()
  })

  it('关闭灰度：保留旧首规则面板，不调用 effective 新接口（旧路径等价回归）', async () => {
    isFeatureEnabled.mockReturnValue(false)
    svc.listRules.mockResolvedValue({
      rules: [{
        rule_id: 'legacy-rule',
        rule_name: '销售→出库',
        source_bo: 'sales_order',
        target_bo: 'outbound_order',
      }],
    })

    const wrapper = mountTracked(GenericObjectList, {
      props: { objectType: 'sales_order' },
      global: { stubs: commonStubs },
    })
    await flushPromises()

    expect(svc.listRules).toHaveBeenCalledWith({})
    expect(svc.fetchEffectiveRules).not.toHaveBeenCalled()
    const actions = wrapper.findComponent(MetaListPageStub).props('extraBatchActions')
    expect(actions.map((a) => a.key)).toEqual(['doc_flow_derive'])

    const panel = wrapper.find('[data-test="old-doc-flow-panel"]')
    expect(panel.exists()).toBe(true)

    wrapper.findComponent(MetaListPageStub).vm.$emit('batch-action', {
      action: { key: 'doc_flow_derive' },
      selectedIds: [3],
    })
    await nextTick()
    const panelComp = wrapper.findComponent(DocFlowDerivePanelStub)
    expect(panelComp.props('modelValue')).toBe(true)
    expect(panelComp.props('ruleId')).toBe('legacy-rule')
    expect(panelComp.props('preselectedIds')).toEqual([3])
    expect(wrapper.find('[data-test="old-doc-flow-panel"]').attributes('data-rule-id')).toBe('legacy-rule')
  })
})

describe('DetailPageContent append 入口 [S9-5 U2-03]', () => {
  function mountDetail(overrides = {}) {
    return mountTracked(DetailPageContent, {
      props: {
        objectType: 'sales_order',
        objectId: 5,
        data: { code: 'SO-5' },
        metaLoaded: false,
        cascade: {},
        docFlowMatched: true,
        ...overrides,
      },
      global: {
        stubs: {
          ...commonStubs,
          ObjectPage: { name: 'ObjectPage', template: '<div data-test="object-page" />' },
          DocFlowTracePanel: { name: 'DocFlowTracePanel', template: '<div data-test="doc-flow-trace" />' },
          RuleTracePanel: true,
          AmountBreakdownPanel: true,
          AttachmentSection: true,
          CaseMessageTimeline: true,
          ArticleFeedbackPanel: true,
          WarrantyHintBanner: true,
          CaseEvidencePanel: true,
          CaseKnowledgePanel: true,
        },
      },
    })
  }

  it('已保存单据：append 入口可用，目标头固定、头字段只读、已挂行标灰，拉取 append 参数', async () => {
    svc.fetchEffectiveRules.mockResolvedValue({ rules: [appendRule()], total: 1 })
    const wrapper = mountDetail()
    await flushPromises()

    expect(svc.fetchEffectiveRules).toHaveBeenCalledWith({ target_bo: 'sales_order' })
    const btn = wrapper.find('[data-test="doc-flow-launcher-btn"]')
    expect(btn.exists()).toBe(true)
    expect(btn.attributes('disabled')).toBeUndefined()

    await btn.trigger('click')
    await nextTick()
    await flushPromises()

    expect(wrapper.find('[data-test="append-target-header"]').text()).toContain('sales_order #5')
    const codeInput = wrapper.find('[data-test="head-field-code"]')
    expect(codeInput.element.readOnly).toBe(true)
    expect(codeInput.element.value).toBe('SO-5')
    expect(wrapper.find('[data-test="source-row"]').classes()).not.toContain('is-blocked')
    expect(wrapper.findAll('[data-test="source-row"]')[1].classes()).toContain('is-blocked')
    expect(wrapper.find('[data-test="source-checkbox-2"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="append-draft-note"]').exists()).toBe(true)
    expect(svc.fetchSources).toHaveBeenCalledWith('r-append', {
      mode: 'append',
      page: 1,
      page_size: 20,
      target_bo: 'sales_order',
      target_id: 5,
      head_context: {
        code: 'SO-5',
        target_bo: 'sales_order',
        target_id: 5,
      },
    })
    expect(svc.deriveDocuments).not.toHaveBeenCalled()
  })

  it('未保存/编辑态：append 入口禁用并显示原因', async () => {
    svc.fetchEffectiveRules.mockResolvedValue({ rules: [appendRule()], total: 1 })
    const wrapper = mountDetail({ editing: true })
    await flushPromises()

    const btn = wrapper.find('[data-test="doc-flow-launcher-btn"]')
    expect(btn.attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="launcher-blocked-reason"]').text()).toContain('未保存')
  })

  it('无 append 权限：直接展示 DTO blocked_reason，入口禁用', async () => {
    svc.fetchEffectiveRules.mockResolvedValue({
      rules: [appendRule({
        append_available: false,
        append_blocked_reason: 'DOC_FLOW_FORBIDDEN',
        blocked_reason: 'DOC_FLOW_FORBIDDEN',
        rule_permissions: { source_read: true, target_create: true, target_update: false, append: false },
      })],
      total: 1,
    })
    const wrapper = mountDetail()
    await flushPromises()

    expect(wrapper.find('[data-test="doc-flow-launcher-btn"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="launcher-blocked-reason"]').text()).toBe('DOC_FLOW_FORBIDDEN')
  })

  it('历史只读视图：append 入口禁用并显示只读原因', async () => {
    svc.fetchEffectiveRules.mockResolvedValue({ rules: [appendRule()], total: 1 })
    const wrapper = mountDetail({ viewReadonly: true })
    await flushPromises()

    expect(wrapper.find('[data-test="doc-flow-launcher-btn"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="launcher-blocked-reason"]').text()).toContain('只读')
  })

  it('拉取来源 403 时展示后端 fix_hint', async () => {
    svc.fetchEffectiveRules.mockResolvedValue({ rules: [appendRule()], total: 1 })
    svc.fetchSources.mockRejectedValue({
      message: '无权执行追加',
      code: 'DOC_FLOW_FORBIDDEN',
      status: 403,
      fixHint: '请联系管理员授予追加权限',
    })
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.find('[data-test="doc-flow-launcher-btn"]').trigger('click')
    await nextTick()
    await flushPromises()

    expect(wrapper.find('[data-test="source-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="fix-hint"]').text()).toBe('请联系管理员授予追加权限')
  })
})

describe('useDetailPageView 有效规则与租户切换 [S9-5 U2-04]', () => {
  it('使用 fetchEffectiveRules，租户切换后重新拉取', async () => {
    const Host = defineComponent({
      props: { objectType: { type: String, default: 'sales_order' } },
      setup(props) {
        useDetailPageView({
          props,
          authStore: { user: null, isAdmin: false, hasPermission: () => false },
          entityMeta: ref(null),
          effectiveMode: ref('view'),
          data: ref({ code: 'SO-5' }),
          internalEditing: ref(false),
          objectName: ref('SO-5'),
        })
        return () => h('div')
      },
    })

    mountTracked(Host)
    await flushPromises()
    expect(svc.fetchEffectiveRules).toHaveBeenCalledTimes(1)
    expect(svc.fetchEffectiveRules).toHaveBeenCalledWith({})
    expect(svc.listRules).not.toHaveBeenCalled()

    tenantState.currentTenantId = 'tenant-b'
    tenantState.bootstrapVersion += 1
    await nextTick()
    await flushPromises()
    expect(svc.fetchEffectiveRules).toHaveBeenCalledTimes(2)
  })
})
