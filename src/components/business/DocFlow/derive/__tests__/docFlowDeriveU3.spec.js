import { mount, flushPromises } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'
import DocFlowTargetEditor from '../DocFlowTargetEditor.vue'
import DocFlowQtyPlan from '../DocFlowQtyPlan.vue'
import DocFlowPreviewPanel from '../DocFlowPreviewPanel.vue'
import DocFlowWorkbench from '../DocFlowWorkbench.vue'
import { isFeatureEnabled } from '@/utils/featureFlags'

vi.mock('@/services/domain/X1/docFlowService', () => ({
  fetchEffectiveRules: vi.fn(),
  fetchSources: vi.fn(),
  runSimulate: vi.fn(),
  listRules: vi.fn(),
  deriveDocuments: vi.fn(),
  traceDocuments: vi.fn(),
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

const GK1 = '{"warehouse":"W1"}'
const GK2 = '{"warehouse":"W2"}'

function makeRule(overrides = {}) {
  return {
    rule_id: 'r-u3',
    source_bo: 'sales_order',
    target_bo: 'outbound_order',
    flow_direction: 'push',
    source_columns: [{ field: 'code', label: '单号' }],
    target_fields: {
      head: [
        { field: 'doc_no', label: '目标单号', type: 'string', required: true, editable: true, readonly: false, scope: 'head' },
        { field: 'warehouse', label: '仓库', type: 'string', required: false, editable: true, readonly: false, scope: 'head' },
        { field: 'locked_note', label: '锁定备注', type: 'string', required: false, editable: false, readonly: true, scope: 'head' },
      ],
      line: [
        { field: 'sku_code', label: '行SKU', type: 'string', required: true, editable: true, readonly: false, scope: 'line' },
        { field: 'plan_qty', label: '行数量', type: 'number', required: false, editable: true, readonly: false, scope: 'line' },
      ],
    },
    derived_capabilities: {
      selection_modes: ['push', 'select'],
      two_level: true,
      flow_direction: 'push',
    },
    rule_permissions: {
      source_read: true, target_create: true, target_update: false, append: false,
    },
    append_available: false,
    append_blocked_reason: '',
    blocked_reason: '',
    ...overrides,
  }
}

function baseGroups() {
  return [
    {
      group_key: GK1,
      split_key_values: { warehouse: 'W1' },
      source_ids: [1, 2],
      row_count: 2,
      quantity_total: 30,
      target_fields: {},
      head: {},
      head_overrides: {},
      excluded: false,
      warnings: [],
    },
    {
      group_key: GK2,
      split_key_values: { warehouse: 'W2' },
      source_ids: [3],
      row_count: 1,
      quantity_total: 7,
      target_fields: {},
      head: {},
      head_overrides: {},
      excluded: false,
      warnings: [],
    },
  ]
}

function summarize(groups) {
  const included = groups.filter((g) => !g.excluded)
  return {
    group_count: groups.length,
    included_group_count: included.length,
    excluded_group_count: groups.length - included.length,
    row_count: groups.reduce((sum, g) => sum + g.row_count, 0),
    included_row_count: included.reduce((sum, g) => sum + g.row_count, 0),
    excluded_row_count: groups.length - included.length
      ? groups.filter((g) => g.excluded).reduce((sum, g) => sum + g.row_count, 0) : 0,
    quantity_total: included.reduce((sum, g) => sum + g.quantity_total, 0),
    excluded_quantity_total: groups.filter((g) => g.excluded)
      .reduce((sum, g) => sum + g.quantity_total, 0),
    group_quantity_total: groups.reduce((sum, g) => sum + g.quantity_total, 0),
    preview_count: 0,
    warning_count: 0,
    writes: 0,
  }
}

function simulationResponse({ groups = baseGroups(), previews = [], issues = [] } = {}) {
  return {
    ok: true,
    rule_id: 'r-u3',
    groups,
    summary: summarize(groups),
    previews,
    issues,
    warnings: [],
    writes: 0,
  }
}

function applyOverridesMock() {
  return async (payload) => {
    const overrideMap = new Map(
      (payload.group_overrides || []).map((item) => [item.group_key, item])
    )
    const groups = baseGroups().map((group) => {
      const override = overrideMap.get(group.group_key)
      return {
        ...group,
        excluded: override?.exclude === true,
        head_overrides: override?.head ? { ...override.head } : {},
        head: { ...group.head, ...(override?.head || {}) },
      }
    })
    return simulationResponse({ groups })
  }
}

function samplePayload() {
  return {
    rule_id: 'r-u3',
    mode: 'create',
    target: { mode: 'create', data: { doc_no: 'OUT-1', sku_code: 'SKU-9' } },
    sources: [{ source_id: 1, quantity: 10 }],
    group_overrides: [],
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  tenantState.currentTenantId = 'tenant-a'
  tenantState.bootstrapVersion = 0
  svc.runSimulate.mockResolvedValue(simulationResponse())
  svc.deriveDocuments.mockResolvedValue({
    target: { bo: 'outbound_order', ids: [701] },
    created: [
      { source_id: 1, target_id: 701, target_item: '', quantity: 10, edge_id: 9001 },
    ],
    replayed: [],
    totals: { requested: 1, written: 1, replayed: 0 },
  })
  svc.traceDocuments.mockResolvedValue({
    upstream: { items: [{ id: 1 }] },
    downstream: { items: [{ id: 701 }, { id: 702 }] },
  })
})

describe('DocFlowTargetEditor [S9-5 U3-01]', () => {
  it('create：按 target_fields 渲染头/行，只提交可编辑字段并提示必填', async () => {
    const wrapper = mountTracked(DocFlowTargetEditor, {
      props: { rule: makeRule(), mode: 'create', modelValue: {} },
    })
    expect(wrapper.find('[data-test="head-field-doc_no"]').attributes('readonly')).toBeUndefined()
    expect(wrapper.find('[data-test="head-field-locked_note"]').attributes('readonly')).toBeDefined()
    expect(wrapper.find('[data-test="line-field-sku_code"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="field-error-doc_no"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="field-error-sku_code"]').exists()).toBe(true)

    await wrapper.find('[data-test="head-field-doc_no"]').setValue('OUT-1')
    await wrapper.find('[data-test="head-field-warehouse"]').setValue('W1')
    await wrapper.find('[data-test="line-field-sku_code"]').setValue('SKU-9')
    await wrapper.find('[data-test="line-field-plan_qty"]').setValue('12')

    const emitted = wrapper.emitted('update:modelValue').at(-1)[0]
    expect(emitted).toEqual({
      doc_no: 'OUT-1',
      warehouse: 'W1',
      sku_code: 'SKU-9',
      plan_qty: 12,
    })
    expect(emitted.locked_note).toBeUndefined()
    expect(wrapper.find('[data-test="field-error-doc_no"]').exists()).toBe(false)
  })

  it('append：目标头只读来自 targetData，仅新增行字段可编辑提交', async () => {
    const wrapper = mountTracked(DocFlowTargetEditor, {
      props: {
        rule: makeRule(),
        mode: 'append',
        targetId: 88,
        targetData: { doc_no: 'SO-88', warehouse: 'W-OLD', locked_note: 'LOCK' },
        modelValue: {},
      },
    })
    const head = wrapper.find('[data-test="head-field-doc_no"]')
    expect(head.element.readOnly).toBe(true)
    expect(head.element.value).toBe('SO-88')
    expect(wrapper.find('[data-test="head-field-warehouse"]').element.readOnly).toBe(true)

    await wrapper.find('[data-test="line-field-sku_code"]').setValue('SKU-NEW')
    const emitted = wrapper.emitted('update:modelValue').at(-1)[0]
    expect(emitted).toEqual({ sku_code: 'SKU-NEW' })
    expect(emitted.doc_no).toBeUndefined()
  })
})

describe('DocFlowQtyPlan [S9-5 U3-02]', () => {
  function mountPlan(rows = [
    { source_id: 1, code: 'SO-1', remaining: 10 },
    { source_id: 2, code: 'SO-2', remaining: 5 },
    { source_id: 3, code: 'SO-3', remaining: 7 },
  ], rule = makeRule()) {
    return mountTracked(DocFlowQtyPlan, {
      props: { rule, rows, mode: 'create', target: { mode: 'create' } },
    })
  }

  it('分组来自 simulate，改数量触发复算且不本地聚合', async () => {
    const wrapper = mountPlan()
    await flushPromises()
    expect(svc.runSimulate).toHaveBeenCalledTimes(1)
    expect(svc.runSimulate.mock.calls[0][0].sources).toEqual([
      { source_id: 1, quantity: 10 },
      { source_id: 2, quantity: 5 },
      { source_id: 3, quantity: 7 },
    ])
    const groups = wrapper.findAll('[data-test="qty-group"]')
    expect(groups).toHaveLength(2)
    // 服务端返回的 quantity_total 为 30，本地行合计仅 15，证明未本地聚合
    expect(groups[0].find('[data-test="group-qty-total"]').text()).toBe('30')
    expect(groups[0].find('[data-test="group-row-count"]').text()).toBe('2')
    expect(groups[1].find('[data-test="group-qty-total"]').text()).toBe('7')

    await wrapper.find('[data-test="qty-input-1"]').setValue('4')
    await flushPromises()
    expect(svc.runSimulate).toHaveBeenCalledTimes(2)
    const sent = svc.runSimulate.mock.calls[1][0]
    expect(sent.sources).toEqual([
      { source_id: 1, quantity: 4 },
      { source_id: 2, quantity: 5 },
      { source_id: 3, quantity: 7 },
    ])
    expect(svc.deriveDocuments).not.toHaveBeenCalled()
    expect(wrapper.find('[data-test="partial-hint"]').text()).toContain('1 行')
    expect(wrapper.emitted('payload-change').at(-1)[0].needPartialConfirm).toBe(true)
  })

  it('展示服务端返回的合并/聚合后目标字段值，不做本地重算', async () => {
    const groups = baseGroups()
    groups[0].target_fields = { qty: 30, line_count: 2, item_name: 'A,B' }
    svc.runSimulate.mockResolvedValue(simulationResponse({ groups }))
    const wrapper = mountPlan()
    await flushPromises()
    const first = wrapper.findAll('[data-test="qty-group"]')[0]
    const panel = first.find('[data-test="group-target-fields"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('qty：30')
    expect(panel.text()).toContain('line_count：2')
    expect(panel.text()).toContain('item_name：A,B')
  })

  it('零数量不提交；部分派生需显式确认', async () => {
    const wrapper = mountPlan()
    await flushPromises()
    await wrapper.find('[data-test="qty-input-1"]').setValue('4')
    await wrapper.find('[data-test="qty-input-2"]').setValue('0')
    await flushPromises()
    const lastPayload = svc.runSimulate.mock.calls.at(-1)[0]
    expect(lastPayload.sources.map((s) => s.source_id)).toEqual([1, 3])
    expect(wrapper.find('[data-test="qty-zero-2"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="partial-hint"]').text()).toContain('2 行')
    expect(wrapper.emitted('payload-change').at(-1)[0].needPartialConfirm).toBe(true)

    await wrapper.find('[data-test="partial-confirm"]').setValue(true)
    expect(wrapper.emitted('payload-change').at(-1)[0].needPartialConfirm).toBe(false)
  })

  it('group_overrides 仅包含目标可编辑头字段且排除组被提交', async () => {
    svc.runSimulate.mockImplementation(applyOverridesMock())
    const wrapper = mountPlan()
    await flushPromises()
    expect(wrapper.find('[data-test="group-head-doc_no"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="group-head-warehouse"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="group-head-locked_note"]').exists()).toBe(false)

    const warehouseInput = wrapper
      .findAll('[data-test="qty-group"]')[0]
      .find('[data-test="group-head-warehouse"]')
    await warehouseInput.setValue('W-NEW')
    await flushPromises()
    let lastPayload = svc.runSimulate.mock.calls.at(-1)[0]
    expect(lastPayload.group_overrides).toEqual([
      { group_key: GK1, head: { warehouse: 'W-NEW' } },
    ])
    expect(lastPayload.group_overrides[0].head.locked_note).toBeUndefined()

    await wrapper.findAll('[data-test="qty-group"]')[0]
      .find('[data-test="group-exclude"]').setValue(true)
    await flushPromises()
    lastPayload = svc.runSimulate.mock.calls.at(-1)[0]
    expect(lastPayload.group_overrides).toEqual([
      { group_key: GK1, head: { warehouse: 'W-NEW' }, exclude: true },
    ])
    expect(wrapper.findAll('[data-test="qty-group"]')[0].classes()).toContain('is-excluded')
  })

  it('共享头字段批量填充到所有包含组，split 差异字段与排除组不参与', async () => {
    svc.runSimulate.mockImplementation(applyOverridesMock())
    const wrapper = mountPlan()
    await flushPromises()

    // warehouse 是 split_key 差异字段，不进入顶部批量填充；doc_no 为共享可编辑头字段
    expect(wrapper.find('[data-test="group-bulk-head"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="bulk-head-doc_no"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="bulk-head-warehouse"]').exists()).toBe(false)

    // 排除第二组后再批量填充：仅包含组收到覆盖
    await wrapper.findAll('[data-test="qty-group"]')[1]
      .find('[data-test="group-exclude"]').setValue(true)
    await flushPromises()
    await wrapper.find('[data-test="bulk-head-doc_no"]').setValue('BULK-9')
    await wrapper.find('[data-test="bulk-head-apply"]').trigger('click')
    await flushPromises()

    const lastPayload = svc.runSimulate.mock.calls.at(-1)[0]
    expect(lastPayload.group_overrides).toHaveLength(2)
    expect(lastPayload.group_overrides).toEqual(expect.arrayContaining([
      { group_key: GK1, head: { doc_no: 'BULK-9' } },
      { group_key: GK2, exclude: true },
    ]))
    const firstGroup = wrapper.findAll('[data-test="qty-group"]')[0]
    expect(firstGroup.find('[data-test="group-head-doc_no"]').element.value).toBe('BULK-9')
  })

  it('append 模式不渲染组头覆盖输入', async () => {
    const wrapper = mountPlan(
      [{ source_id: 1, remaining: 10 }],
      makeRule({
        flow_direction: 'append',
        target_fields: {
          head: [{ field: 'doc_no', label: '目标单号', editable: true, readonly: false, scope: 'head' }],
          line: [{ field: 'sku_code', label: '行SKU', editable: true, readonly: false, scope: 'line' }],
        },
      })
    )
    wrapper.setProps({ mode: 'append', target: { mode: 'append', id: 88 } })
    await flushPromises()
    expect(wrapper.find('[data-test="group-head-doc_no"]').exists()).toBe(false)
  })

  it('失败定位 group_key 高亮对应分组', async () => {
    const wrapper = mountPlan()
    await flushPromises()
    await wrapper.setProps({ failureLocation: { group_key: GK1, row: 0, field: 'warehouse' } })
    const groups = wrapper.findAll('[data-test="qty-group"]')
    expect(groups[0].classes()).toContain('is-failed')
    expect(groups[1].classes()).not.toContain('is-failed')
  })
})

describe('DocFlowPreviewPanel [S9-5 U3-03]', () => {
  it('提交按钮按组统计，issues 阻断提交', async () => {
    const wrapper = mountTracked(DocFlowPreviewPanel, {
      props: {
        rule: makeRule(),
        payload: samplePayload(),
        simulation: simulationResponse(),
      },
    })
    expect(wrapper.find('[data-test="preview-submit-btn"]').text())
      .toContain('确认生成（2 组 / 3 行 / 数量 37）')

    await wrapper.setProps({
      simulation: simulationResponse({
        previews: [{
          source_id: 1,
          issues: [{ code: 'DOC_FLOW_QTY_INVALID', message: '库存不足', severity: 'error' }],
        }],
      }),
    })
    expect(wrapper.find('[data-test="preview-issues"]').text()).toContain('库存不足')
    const btn = wrapper.find('[data-test="preview-submit-btn"]')
    expect(btn.attributes('disabled')).toBeDefined()
    await btn.trigger('click')
    await flushPromises()
    expect(svc.deriveDocuments).not.toHaveBeenCalled()
  })

  it('结果按组展示单号/行/edge 并可追溯', async () => {
    svc.deriveDocuments.mockResolvedValue({
      target: { bo: 'outbound_order', ids: [701, 702] },
      created: [
        { source_id: 1, target_id: 701, target_item: '', quantity: 10, edge_id: 9001 },
        { source_id: 3, target_id: 702, target_item: '', quantity: 7, edge_id: 9002 },
      ],
      replayed: [],
      totals: { requested: 2, written: 2, replayed: 0 },
    })
    const payload = {
      ...samplePayload(),
      sources: [
        { source_id: 1, quantity: 10 },
        { source_id: 3, quantity: 7 },
      ],
    }
    const wrapper = mountTracked(DocFlowPreviewPanel, {
      props: {
        rule: makeRule(),
        payload,
        simulation: simulationResponse(),
      },
    })
    await wrapper.find('[data-test="preview-submit-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="result-totals"]').text())
      .toContain('请求 2 / 写入 2 / 重放 0')
    const groups = wrapper.findAll('[data-test="result-group"]')
    expect(groups).toHaveLength(2)
    expect(groups[0].attributes('data-group-key')).toBe(GK1)
    expect(groups[0].text()).toContain('701')
    expect(groups[0].text()).toContain('9001')
    expect(groups[1].attributes('data-group-key')).toBe(GK2)
    expect(groups[1].text()).toContain('702')
    expect(groups[1].text()).toContain('9002')

    await groups[0].find('[data-test="result-trace-btn"]').trigger('click')
    await flushPromises()
    expect(svc.traceDocuments).toHaveBeenCalledWith({ bo: 'outbound_order', id: 701 })
    expect(groups[0].find('[data-test="trace-result"]').text()).toContain('上游 1 条')
    expect(groups[0].find('[data-test="trace-result"]').text()).toContain('下游 2 条')
  })

  it('失败按 group_key+row+field 定位，保留状态并用同 payload 幂等重试', async () => {
    svc.deriveDocuments.mockRejectedValueOnce({
      status: 400,
      code: 'DOC_FLOW_GROUP_OVERRIDE_INVALID',
      message: '分组头覆盖字段非法',
      fixHint: '仅可覆盖目标可编辑头字段',
      details: { group_key: GK1, row: 0, field: 'warehouse' },
    })
    const payload = {
      ...samplePayload(),
      group_overrides: [{ group_key: GK1, head: { warehouse: 'W-NEW' } }],
    }
    const wrapper = mountTracked(DocFlowPreviewPanel, {
      props: {
        rule: makeRule(),
        payload,
        simulation: simulationResponse(),
      },
    })
    await wrapper.find('[data-test="preview-submit-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="derive-error-message"]').text())
      .toContain('分组头覆盖字段非法')
    const location = wrapper.find('[data-test="failure-location"]').text()
    expect(location).toContain(GK1)
    expect(location).toContain('row=0')
    expect(location).toContain('field=warehouse')
    expect(wrapper.find('[data-test="repreview-reason"]').exists()).toBe(false)

    const firstPayload = svc.deriveDocuments.mock.calls[0][0]
    svc.deriveDocuments.mockResolvedValueOnce({
      target: { bo: 'outbound_order', ids: [701] },
      created: [],
      replayed: [
        { source_id: 1, target_id: 701, target_item: '', quantity: 10, edge_id: 9001 },
      ],
      totals: { requested: 1, written: 0, replayed: 1 },
    })
    const submitBtn = wrapper.find('[data-test="preview-submit-btn"]')
    expect(submitBtn.attributes('disabled')).toBeUndefined()
    await submitBtn.trigger('click')
    await flushPromises()
    const secondPayload = svc.deriveDocuments.mock.calls[1][0]
    expect(secondPayload).toEqual(firstPayload)
    expect(secondPayload.group_overrides).toEqual([
      { group_key: GK1, head: { warehouse: 'W-NEW' } },
    ])
    expect(wrapper.find('[data-test="result-totals"]').text())
      .toContain('请求 1 / 写入 0 / 重放 1')
    expect(wrapper.find('[data-test="result-line"]').text()).toContain('重放')
  })

  it('并发冲突后要求重新预览，且预览与提交 payload 同构', async () => {
    svc.deriveDocuments.mockRejectedValueOnce({
      status: 409,
      code: 'DOC_FLOW_QTY_EXCEEDED',
      message: '未结数量已变化',
      details: {},
    })
    const payload = samplePayload()
    const wrapper = mountTracked(DocFlowPreviewPanel, {
      props: {
        rule: makeRule(),
        payload,
        simulation: simulationResponse(),
      },
    })
    await wrapper.find('[data-test="preview-submit-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="repreview-reason"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="preview-submit-btn"]').text()).toBe('请重新预览')
    expect(wrapper.find('[data-test="preview-submit-btn"]').attributes('disabled')).toBeDefined()

    await wrapper.find('[data-test="preview-refresh-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="repreview-reason"]').exists()).toBe(false)
    const previewPayload = svc.runSimulate.mock.calls.at(-1)[0]
    svc.deriveDocuments.mockResolvedValueOnce({
      target: { bo: 'outbound_order', ids: [701] },
      created: [
        { source_id: 1, target_id: 701, target_item: '', quantity: 10, edge_id: 9001 },
      ],
      replayed: [],
      totals: { requested: 1, written: 1, replayed: 0 },
    })
    await wrapper.find('[data-test="preview-submit-btn"]').trigger('click')
    await flushPromises()
    const submitPayload = svc.deriveDocuments.mock.calls.at(-1)[0]
    expect(submitPayload).toEqual(previewPayload)
    expect(submitPayload).toEqual(payload)
  })
})

describe('DocFlowPreviewPanel S9 T5 健壮性', () => {
  it('多目标组逐个追溯全部目标单', async () => {
    svc.deriveDocuments.mockResolvedValue({
      target: { bo: 'outbound_order', ids: [701, 702] },
      created: [
        { source_id: 1, target_id: 701, target_item: '', quantity: 10, edge_id: 9001 },
        { source_id: 2, target_id: 702, target_item: '', quantity: 7, edge_id: 9002 },
      ],
      replayed: [],
      totals: { requested: 2, written: 2, replayed: 0 },
    })
    svc.traceDocuments.mockImplementation(async ({ id }) => ({
      upstream: { items: id === 701 ? [{}] : [] },
      downstream: { items: id === 702 ? [{}, {}] : [] },
    }))
    const payload = {
      ...samplePayload(),
      sources: [
        { source_id: 1, quantity: 10 },
        { source_id: 2, quantity: 7 },
      ],
    }
    const sim = {
      summary: { included_group_count: 1, included_row_count: 2, quantity_total: 17 },
      groups: [{ group_key: 'G1', source_ids: [1, 2] }],
      issues: [],
      previews: [],
    }
    const wrapper = mountTracked(DocFlowPreviewPanel, {
      props: { rule: makeRule(), payload, simulation: sim },
    })
    await wrapper.find('[data-test="preview-submit-btn"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-test="result-trace-btn"]').trigger('click')
    await flushPromises()
    expect(svc.traceDocuments).toHaveBeenCalledWith({ bo: 'outbound_order', id: 701 })
    expect(svc.traceDocuments).toHaveBeenCalledWith({ bo: 'outbound_order', id: 702 })
    const text = wrapper.find('[data-test="trace-result"]').text()
    expect(text).toContain('目标 #701')
    expect(text).toContain('目标 #702')
  })

  it('重新预览清空旧结果与追溯；blocking issues 去重；loading 消费', async () => {
    svc.deriveDocuments.mockResolvedValue({
      target: { bo: 'outbound_order', ids: [701] },
      created: [
        { source_id: 1, target_id: 701, target_item: '', quantity: 10, edge_id: 9001 },
      ],
      replayed: [],
      totals: { requested: 1, written: 1, replayed: 0 },
    })
    svc.runSimulate.mockResolvedValue(simulationResponse())
    svc.traceDocuments.mockResolvedValue({
      upstream: { items: [{}] }, downstream: { items: [] },
    })
    const duplicateIssue = {
      code: 'DOC_FLOW_QTY_INVALID', path: 'sources[0].quantity',
      message: '库存不足', severity: 'error',
    }
    const sim = simulationResponse({
      issues: [duplicateIssue],
      previews: [
        { source_id: 1, issues: [duplicateIssue] },
        { source_id: 1, issues: [duplicateIssue] },
      ],
    })
    const payload = { ...samplePayload(), sources: [{ source_id: 1, quantity: 10 }] }
    const wrapper = mountTracked(DocFlowPreviewPanel, {
      props: { rule: makeRule(), payload, simulation: sim },
    })
    expect(wrapper.findAll('[data-test="preview-issue"]')).toHaveLength(1)
    await wrapper.setProps({ loading: true })
    expect(wrapper.find('[data-test="preview-loading"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="preview-submit-btn"]').attributes('disabled')).toBeDefined()
    await wrapper.setProps({ loading: false })
    await wrapper.setProps({
      simulation: simulationResponse({
        groups: [{ group_key: 'G1', source_ids: [1] }],
        summary: { included_group_count: 1, included_row_count: 1, quantity_total: 10 },
        issues: [], previews: [],
      }),
    })
    await wrapper.find('[data-test="preview-submit-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="derive-result"]').exists()).toBe(true)
    expect(svc.traceDocuments).not.toHaveBeenCalled()
    await wrapper.find('[data-test="preview-refresh-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="derive-result"]').exists()).toBe(false)
  })
})

describe('DocFlowWorkbench 编辑/试算/预览/提交串联 [S9-5 U3-01..03]', () => {
  it('选行→编辑目标→试算→预览→提交，预览与提交 payload 同构', async () => {
    svc.fetchEffectiveRules.mockResolvedValue({ rules: [makeRule()], total: 1 })
    svc.fetchSources.mockResolvedValue({
      items: [
        { source_id: 1, code: 'SO-1', quantity: 10, consumed_qty: 0, remaining: 10, eligible: true, already_linked: false },
      ],
      columns: [{ field: 'code', label: '单号' }],
      total: 1,
      page: 1,
      page_size: 20,
    })
    svc.runSimulate.mockImplementation(async (payload) => {
      const groups = baseGroups().map((group) => ({
        ...group,
        source_ids: payload.sources.map((s) => s.source_id),
        row_count: payload.sources.length,
        quantity_total: payload.sources.reduce((sum, s) => sum + Number(s.quantity || 0), 0),
      }))
      return simulationResponse({ groups: [groups[0]] })
    })

    const wrapper = mountTracked(DocFlowWorkbench, {
      props: { rules: [makeRule()], direction: 'push', objectType: 'sales_order' },
    })
    await flushPromises()
    expect(svc.runSimulate).not.toHaveBeenCalled()

    await wrapper.find('[data-test="source-checkbox-1"]').setValue(true)
    await flushPromises()
    await nextTick()
    expect(svc.runSimulate).toHaveBeenCalled()
    expect(wrapper.find('[data-test="qty-group"]').exists()).toBe(true)

    await wrapper.find('[data-test="head-field-doc_no"]').setValue('OUT-9')
    await wrapper.find('[data-test="line-field-sku_code"]').setValue('SKU-9')
    await flushPromises()
    const afterEditPayload = svc.runSimulate.mock.calls.at(-1)[0]
    expect(afterEditPayload.target).toEqual({
      mode: 'create',
      data: { doc_no: 'OUT-9', sku_code: 'SKU-9' },
    })
    expect(afterEditPayload.target.data.locked_note).toBeUndefined()

    await wrapper.find('[data-test="preview-refresh-btn"]').trigger('click')
    await flushPromises()
    const previewPayload = svc.runSimulate.mock.calls.at(-1)[0]

    await wrapper.find('[data-test="preview-submit-btn"]').trigger('click')
    await flushPromises()
    const submitPayload = svc.deriveDocuments.mock.calls.at(-1)[0]
    expect(submitPayload).toEqual(previewPayload)
    expect(submitPayload.sources).toEqual([{ source_id: 1, quantity: 10 }])
    expect(submitPayload.target.data).toEqual({ doc_no: 'OUT-9', sku_code: 'SKU-9' })
  })

  it('部分派生未确认时阻断提交，确认后可提交', async () => {
    svc.fetchEffectiveRules.mockResolvedValue({ rules: [makeRule()], total: 1 })
    svc.fetchSources.mockResolvedValue({
      items: [
        { source_id: 1, code: 'SO-1', quantity: 10, consumed_qty: 0, remaining: 10, eligible: true, already_linked: false },
      ],
      columns: [{ field: 'code', label: '单号' }],
      total: 1,
      page: 1,
      page_size: 20,
    })
    const wrapper = mountTracked(DocFlowWorkbench, {
      props: { rules: [makeRule()], direction: 'push', objectType: 'sales_order' },
    })
    await flushPromises()
    await wrapper.find('[data-test="source-checkbox-1"]').setValue(true)
    await flushPromises()
    await wrapper.find('[data-test="qty-input-1"]').setValue('4')
    await flushPromises()
    expect(wrapper.find('[data-test="partial-hint"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="submit-blocked-reason"]').text()).toContain('部分派生')
    expect(wrapper.find('[data-test="preview-submit-btn"]').attributes('disabled')).toBeDefined()

    await wrapper.find('[data-test="partial-confirm"]').setValue(true)
    await flushPromises()
    expect(wrapper.find('[data-test="preview-submit-btn"]').attributes('disabled')).toBeUndefined()
  })

  it('默认开启工作台，保留开关回退旧路径', () => {
    expect(isFeatureEnabled('docFlowWorkbench')).toBe(true)
  })
})
