import { mount, flushPromises } from '@vue/test-utils'
import { reactive } from 'vue'
import DocFlowAdjustPanel from '../DocFlowAdjustPanel.vue'
import DetailPageContent from '@/components/business/DetailPage/DetailPageContent.vue'

vi.mock('@/services/domain/X1/docFlowService', () => ({
  listEdges: vi.fn(),
  traceDocuments: vi.fn(),
  queryMetrics: vi.fn(),
  reversalPreview: vi.fn(),
  returnablePreview: vi.fn(),
  adjustPreview: vi.fn(),
  adjustApply: vi.fn(),
  listRules: vi.fn(),
  listSources: vi.fn(),
  deriveDocuments: vi.fn(),
  fetchEffectiveRules: vi.fn(),
  fetchSources: vi.fn(),
  runSimulate: vi.fn(),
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

function normalEdge() {
  return {
    id: '1',
    source_bo: 'sales_order',
    source_id: '101',
    source_item: '',
    target_bo: 'outbound_order',
    target_id: '1',
    target_item: '',
    quantity: 10,
    quantity_sign: 'normal',
    status: 'active',
    rule_id: 'r1',
    pool: 'default',
    edge_kind: 'normal',
    reverses_edge_id: '',
  }
}

function legacyEdge() {
  return {
    ...normalEdge(),
    id: '2',
    status: 'reversed',
  }
}

function reversalResult(overrides = {}) {
  return {
    simulated: true,
    writes: 0,
    tier: 'A',
    edge_kind: 'reversal',
    flow_direction: 'reverse',
    original_edge_id: '1',
    original_edge: {
      id: '1',
      source_bo: 'sales_order',
      source_id: '101',
      source_item: '',
      target_bo: 'outbound_order',
      target_id: '1',
      quantity: 10,
      quantity_sign: 'normal',
      status: 'active',
      pool: 'default',
      rule_id: 'r1',
    },
    subject: { bo: 'sales_order', id: '101', item: '', pool: 'default' },
    base_qty: 10,
    quantity: 10,
    reversible_qty: 10,
    used: 4,
    remaining: 6,
    allowed: true,
    blocked: false,
    downstream_blockers: [
      {
        edge_id: '55',
        source_bo: 'outbound_order',
        source_id: '1',
        source_item: '',
        target_bo: 'shipment',
        target_id: '9',
        quantity: 3,
      },
    ],
    pool_before: 14,
    pool_after: 4,
    planned_edge: {
      edge_kind: 'reversal',
      flow_direction: 'reverse',
      quantity_sign: 'red',
      quantity: 10,
      reverses_edge_id: '1',
    },
    warnings: ['downstream_blocked'],
    status: 'allowed',
    as_of: '2026-12-22T00:00:00+00:00',
    ...overrides,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  tenantState.currentTenantId = 'tenant-a'
  tenantState.bootstrapVersion = 0
  svc.listEdges.mockImplementation(async (params) => {
    if (params?.expand || params?.target_bo) {
      return {
        items: [
          { ...legacyEdge(), legacy: true },
          { ...normalEdge(), legacy: false, flow_direction: 'forward', signed_qty: 10 },
        ],
        total: 2,
        expanded: true,
        line_scope: { object: 'outbound_order_line', count: 2, ids: ['L1', 'L2'] },
        scope_mode: 'head_expanded',
      }
    }
    return { items: [], total: 0 }
  })
  svc.traceDocuments.mockResolvedValue({
    upstream: { items: [{}] },
    downstream: { items: [{}, {}, {}] },
  })
  svc.queryMetrics.mockResolvedValue({
    metric: 'consumed',
    status: 'resolved',
    used: 4,
    remaining: 6,
    breakdowns: [{ key: 'source_line', qty: 4, signed_qty: 4 }],
  })
  svc.reversalPreview.mockResolvedValue(reversalResult())
  svc.returnablePreview.mockResolvedValue({
    simulated: true,
    writes: 0,
    subject: { bo: 'sales_order', id: '5', item: '' },
    quantity: 3,
    base_qty: 10,
    returnable_qty: 8,
    used: 2,
    remaining: 8,
    allowed: true,
    warnings: [],
    status: 'allowed',
    ...{},
  })
  svc.fetchEffectiveRules.mockResolvedValue({
    rules: [
      { rule_id: 'r-red', edge_kind: 'red_ink', status: 'active' },
      { rule_id: 'r-cnt', edge_kind: 'counter', status: 'active' },
    ],
    total: 2,
  })
})

describe('DocFlowAdjustPanel 只读预览 [S9-5 U4-01]', () => {
  it('legacy 边只读：禁用编辑控件并说明原因，不发起调整预检', async () => {
    const wrapper = mountTracked(DocFlowAdjustPanel, {
      props: { objectType: 'outbound_order', objectId: 1 },
    })
    await flushPromises()

    expect(wrapper.findAll('[data-test="adjust-edge-row"]')).toHaveLength(2)
    expect(wrapper.find('[data-test="adjust-edge-row"].is-legacy').exists()).toBe(true)
    expect(wrapper.find('[data-test="legacy-edge-flag"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="legacy-readonly-reason"]').text()).toContain('legacy')
    expect(wrapper.find('[data-test="adjust-tier"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="adjust-qty"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="adjust-preview-btn"]').attributes('disabled')).toBeDefined()
    expect(svc.reversalPreview).not.toHaveBeenCalled()
    expect(wrapper.find('[data-test="write-disabled-reason"]').text()).toContain('未开启')
  })

  it('选择正常边后只读预检：展示原边/计划边/池余额/下游阻断，零写入且无写按钮', async () => {
    const wrapper = mountTracked(DocFlowAdjustPanel, {
      props: { objectType: 'outbound_order', objectId: 1 },
    })
    await flushPromises()

    await wrapper.find('[data-test="adjust-edge-row"][data-edge-id="1"]').trigger('click')
    await flushPromises()

    expect(svc.reversalPreview).toHaveBeenCalledWith({
      original_edge_id: '1',
      tier: 'cancel',
      quantity: 10,
      rule_id: 'r1',
      edge_kind: 'normal',
    })
    expect(wrapper.find('[data-test="legacy-readonly-reason"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="reversal-preview"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="preview-writes"]').text()).toContain('writes=0')
    expect(wrapper.find('[data-test="preview-status"]').text()).toContain('allowed')
    expect(wrapper.find('[data-test="preview-flow-direction"]').text()).toBe('reverse')
    expect(wrapper.find('[data-test="preview-edge-kind"]').text()).toBe('reversal')
    expect(wrapper.find('[data-test="preview-original-edge"]').text()).toContain('#1')
    expect(wrapper.find('[data-test="preview-planned-edge"]').text()).toContain('reverses #1')
    expect(wrapper.find('[data-test="preview-pool"]').text()).toContain('14 → 4')
    expect(wrapper.find('[data-test="preview-reversible"]').text()).toContain('10')
    expect(wrapper.find('[data-test="downstream-blocker"]').text()).toContain('shipment #9')
    expect(wrapper.find('[data-test="preview-warning"]').text()).toBe('downstream_blocked')
    expect(wrapper.find('[data-test="adjust-trace"]').text()).toContain('上游 1 条')
    expect(wrapper.find('[data-test="adjust-trace"]').text()).toContain('下游 3 条')

    expect(svc.queryMetrics).toHaveBeenCalledWith({
      metric: 'consumed',
      subject: { bo: 'sales_order', id: '101', item: '', pool: 'default', base_qty: 10 },
    })
    expect(wrapper.find('[data-test="metrics-panel"]').text()).toContain('已消耗：4')
    expect(wrapper.find('[data-test="metrics-remaining"]').text()).toContain('6')

    // 无任何写按钮；切换档位/数量后再次预检仍复用只读接口
    expect(wrapper.find('[data-test="adjust-apply-btn"]').exists()).toBe(false)
    expect(wrapper.findAll('button').map((b) => b.text()))
      .not.toEqual(expect.arrayContaining(['确认写入']))

    await wrapper.find('[data-test="adjust-tier"]').setValue('red')
    await wrapper.find('[data-test="adjust-qty"]').setValue('4')
    await wrapper.find('[data-test="adjust-preview-btn"]').trigger('click')
    await flushPromises()
    expect(svc.reversalPreview).toHaveBeenLastCalledWith({
      original_edge_id: '1',
      tier: 'red',
      quantity: 4,
      rule_id: 'r-red',
      edge_kind: 'red_ink',
    })
  })

  it('预检错误展示后端错误码/fix_hint，不隐藏原因', async () => {
    svc.reversalPreview.mockRejectedValueOnce({
      code: 'DOC_FLOW_REVERSAL_ANCHOR_MISSING',
      message: '无法唯一解析原边',
      fixHint: '请显式指定 original_edge_id',
      status: 409,
    })
    const wrapper = mountTracked(DocFlowAdjustPanel, {
      props: { objectType: 'outbound_order', objectId: 1 },
    })
    await flushPromises()
    await wrapper.find('[data-test="adjust-edge-row"][data-edge-id="1"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="preview-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="preview-error-message"]').text()).toContain('无法唯一解析原边')
    expect(wrapper.find('[data-test="fix-hint"]').text()).toBe('请显式指定 original_edge_id')
    expect(wrapper.find('[data-test="reversal-preview"]').exists()).toBe(false)
  })
})

describe('DocFlowAdjustPanel 退货预检 [S9-5 U4-03]', () => {
  it('退货可退量预检调用 S9-1 接口并展示可退/基准/零写入，无写按钮', async () => {
    const wrapper = mountTracked(DocFlowAdjustPanel, {
      props: { objectType: 'sales_order', objectId: 5 },
    })
    await flushPromises()
    await wrapper.find('[data-test="adjust-tab-returnable"]').trigger('click')
    await wrapper.find('[data-test="returnable-pool"]').setValue('default')
    await wrapper.find('[data-test="returnable-item"]').setValue('L1')
    await wrapper.find('[data-test="returnable-base-qty"]').setValue('10')
    await wrapper.find('[data-test="returnable-qty"]').setValue('3')
    await wrapper.find('[data-test="returnable-preview-btn"]').trigger('click')
    await flushPromises()

    expect(svc.returnablePreview).toHaveBeenCalledWith({
      subject: { bo: 'sales_order', id: '5', item: 'L1', pool: 'default', base_qty: 10 },
      quantity: 3,
      base_qty: 10,
    })
    expect(wrapper.find('[data-test="returnable-preview"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="returnable-writes"]').text()).toContain('writes=0')
    expect(wrapper.find('[data-test="returnable-base"]').text()).toContain('10')
    expect(wrapper.find('[data-test="returnable-available"]').text()).toContain('8')
    expect(wrapper.find('[data-test="write-disabled-reason"]').text()).toContain('未开启')
    expect(wrapper.find('[data-test="returnable-apply-btn"]').exists()).toBe(false)
    expect(svc.reversalPreview).not.toHaveBeenCalled()
  })

  it('退货预检超退 warnings 原样展示，错误展示 fix_hint', async () => {
    svc.returnablePreview.mockResolvedValueOnce({
      simulated: true,
      writes: 0,
      subject: { bo: 'sales_order', id: '5', item: '' },
      quantity: 12,
      base_qty: 10,
      returnable_qty: 8,
      used: 2,
      remaining: 8,
      allowed: false,
      warnings: ['over_return'],
      status: 'blocked',
    })
    const wrapper = mountTracked(DocFlowAdjustPanel, {
      props: { objectType: 'sales_order', objectId: 5 },
    })
    await flushPromises()
    await wrapper.find('[data-test="adjust-tab-returnable"]').trigger('click')
    await wrapper.find('[data-test="returnable-qty"]').setValue('12')
    await wrapper.find('[data-test="returnable-preview-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="returnable-status"]').text()).toContain('blocked')
    expect(wrapper.find('[data-test="returnable-warning"]').text()).toBe('over_return')

    svc.returnablePreview.mockRejectedValueOnce({
      code: 'DOC_FLOW_METRIC_INVALID',
      message: '缺少 subject 对象',
      fixHint: '请补充原单 bo/id',
    })
    await wrapper.find('[data-test="returnable-preview-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="returnable-error-message"]').text()).toContain('缺少 subject 对象')
    expect(wrapper.find('[data-test="returnable-error"] [data-test="fix-hint"]').text())
      .toBe('请补充原单 bo/id')
  })
})

describe('DocFlowAdjustPanel 写路径开关 [S9-5 U4-02 → T4]', () => {
  it('默认只读；writeEnabled 时按档位映射调整规则并提交/刷新/展示 fix_hint', async () => {
    svc.adjustApply.mockResolvedValue({
      adjust: { edge_kind: 'red_ink', new_edge_id: 'e-new', replay: false },
      writes: 1,
    })
    const wrapper = mountTracked(DocFlowAdjustPanel, {
      props: { objectType: 'outbound_order', objectId: 1, writeEnabled: true },
    })
    await flushPromises()
    expect(svc.listEdges).toHaveBeenCalledWith({
      source_bo: 'outbound_order',
      source_id: 1,
      expand: true,
    })
    expect(wrapper.find('[data-test="edges-expanded-hint"]').text()).toContain('2 行')
    await wrapper.find('[data-test="adjust-edge-row"][data-edge-id="1"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="adjust-apply-btn"]').exists()).toBe(true)
    // 默认档位 cancel 不属于调整写命令 → 阻断并说明原因
    expect(wrapper.find('[data-test="adjust-rule-blocked"]').text()).toContain('取消/全额冲销')
    await wrapper.find('[data-test="adjust-tier"]').setValue('red')
    await flushPromises()
    expect(wrapper.find('[data-test="adjust-rule"]').element.value).toBe('r-red')
    expect(wrapper.find('[data-test="adjust-apply-btn"]').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-test="adjust-force"]').setValue(true)
    await wrapper.find('[data-test="adjust-reason"]').setValue('客户确认')
    await wrapper.find('[data-test="adjust-preview-btn"]').trigger('click')
    await flushPromises()
    expect(svc.reversalPreview).toHaveBeenLastCalledWith({
      original_edge_id: '1',
      tier: 'red',
      quantity: 10,
      rule_id: 'r-red',
      edge_kind: 'red_ink',
      force: true,
      reason: '客户确认',
    })
    const listCallsBefore = svc.listEdges.mock.calls.length
    const traceCallsBefore = svc.traceDocuments.mock.calls.length
    await wrapper.find('[data-test="adjust-apply-btn"]').trigger('click')
    await flushPromises()
    expect(svc.adjustApply).toHaveBeenCalledWith({
      rule_id: 'r-red',
      action: 'decrease',
      original_edge_id: '1',
      quantity: 10,
      tier: 'red',
      edge_kind: 'red_ink',
      force: true,
      reason: '客户确认',
    })
    expect(wrapper.find('[data-test="apply-result"]').text()).toContain('e-new')
    // 成功后刷新边与追溯
    expect(svc.listEdges.mock.calls.length).toBeGreaterThan(listCallsBefore)
    expect(svc.traceDocuments.mock.calls.length).toBeGreaterThan(traceCallsBefore)

    svc.adjustApply.mockRejectedValueOnce({
      code: 'DOC_FLOW_ADJUST_REASON_REQUIRED',
      message: '强冲必须填写 reason',
      fixHint: '填写强冲原因',
    })
    await wrapper.find('[data-test="adjust-apply-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="apply-error-message"]').text()).toContain('强冲必须填写 reason')
    expect(wrapper.find('[data-test="apply-error"] [data-test="fix-hint"]').text()).toBe('填写强冲原因')
  })

  it('allowedRuleIds 白名单限制可用调整规则（后端 capabilities 下发）', async () => {
    const wrapper = mountTracked(DocFlowAdjustPanel, {
      props: {
        objectType: 'outbound_order',
        objectId: 1,
        writeEnabled: true,
        allowedRuleIds: ['r-cnt'],
      },
    })
    await flushPromises()
    await wrapper.find('[data-test="adjust-edge-row"][data-edge-id="1"]').trigger('click')
    await flushPromises()
    const values = wrapper.findAll('[data-test="adjust-rule"] option')
      .map((opt) => opt.element.value)
    expect(values).toEqual(['', 'r-cnt'])
    await wrapper.find('[data-test="adjust-tier"]').setValue('red')
    await flushPromises()
    expect(wrapper.find('[data-test="adjust-rule-blocked"]').text())
      .toContain('未找到可用的 red_ink 类型调整规则')
    await wrapper.find('[data-test="adjust-tier"]').setValue('partial')
    await flushPromises()
    expect(wrapper.find('[data-test="adjust-rule"]').element.value).toBe('r-cnt')
  })

  it('无可用调整规则时禁用提交并提示原因', async () => {
    svc.fetchEffectiveRules.mockResolvedValueOnce({ rules: [], total: 0 })
    const wrapper = mountTracked(DocFlowAdjustPanel, {
      props: { objectType: 'outbound_order', objectId: 1, writeEnabled: true },
    })
    await flushPromises()
    await wrapper.find('[data-test="adjust-edge-row"][data-edge-id="1"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="adjust-rule-blocked"]').text())
      .toContain('未找到可用的红字/部分冲销调整规则')
    expect(wrapper.find('[data-test="adjust-apply-btn"]').attributes('disabled')).toBeDefined()
  })
})

describe('DetailPageContent 调整/逆向退货入口 [S9-5 U4-03]', () => {
  it('只读预览入口按需展开面板，不自动发起写请求', async () => {
    svc.listEdges.mockResolvedValue({ items: [], total: 0 })
    const wrapper = mountTracked(DetailPageContent, {
      props: {
        objectType: 'outbound_order',
        objectId: 1,
        data: { code: 'OUT-1' },
        metaLoaded: false,
        cascade: {},
        docFlowMatched: true,
      },
      global: {
        stubs: {
          teleport: true,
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
    await flushPromises()
    expect(wrapper.find('[data-test="adjust-panel"]').exists()).toBe(false)

    await wrapper.find('[data-test="doc-flow-adjust-toggle"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="adjust-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="preview-readonly-note"]').text()).toContain('只读预览')
    expect(wrapper.find('[data-test="write-disabled-reason"]').text()).toContain('未开启')
    expect(wrapper.find('[data-test="doc-flow-adjust-toggle"]').text()).toContain('收起')
    expect(svc.reversalPreview).not.toHaveBeenCalled()
    expect(svc.deriveDocuments).not.toHaveBeenCalled()
  })

  it('写能力由上层传入：docFlowWriteEnabled=true 才展示调整规则与提交区', async () => {
    const wrapper = mountTracked(DetailPageContent, {
      props: {
        objectType: 'outbound_order',
        objectId: 1,
        data: { code: 'OUT-1' },
        metaLoaded: false,
        cascade: {},
        docFlowMatched: true,
        docFlowWriteEnabled: true,
      },
      global: {
        stubs: {
          teleport: true,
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
    await flushPromises()
    await wrapper.find('[data-test="doc-flow-adjust-toggle"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-test="adjust-edge-row"][data-edge-id="1"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="write-disabled-reason"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="adjust-rule"]').exists()).toBe(true)
  })
})
