import { mount, flushPromises } from '@vue/test-utils'
import DocFlowTracePanel from '../DocFlowTracePanel.vue'

vi.mock('@/services/domain/X1/docFlowService', () => ({
  traceDocuments: vi.fn(),
  listEdges: vi.fn(),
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
  vi.clearAllMocks()
})

function tracePayload(overrides = {}) {
  return {
    schema_version: 'doc-flow-trace-v2',
    legend: {
      edge_kinds: ['normal', 'red_ink', 'counter', 'reversal'],
      quantity_signs: ['normal', 'red'],
      flow_directions: {
        normal: 'forward', red_ink: 'reverse', counter: 'reverse', reversal: 'reverse',
      },
    },
    expanded: true,
    line_scope: { object: 'delivery_line', count: 2, ids: ['L1', 'L2'] },
    truncated: false,
    upstream: {
      items: [{
        peer_bo: 'sales_order_line', peer_id: 'SO-1', peer_item: 'L1',
        rule_id: 'rule_a', display_rule_id: 'rule_a',
        raw_rule_ids: ['rule_a', 'rule_a#document:RED-1'],
        quantity: 5, gross_qty: 10, red_qty: 3, counter_qty: 2, reversal_qty: 0,
        edge_kinds: ['normal', 'red_ink', 'counter'],
        biz_refs: [{ biz_ref_type: 'document', biz_ref_id: 'RED-1', edge_kind: 'red_ink' }],
        edge_count: 3, raw_count: 3, legacy: false, balanced: false,
        facts_truncated: false,
        facts: [
          { edge_id: 'e1', edge_kind: 'normal', signed_qty: 10, flow_direction: 'forward', status: 'active' },
          { edge_id: 'e2', edge_kind: 'red_ink', signed_qty: -3, flow_direction: 'reverse', status: 'active' },
        ],
        ...overrides,
      }],
      total: 1,
    },
    downstream: { items: [], total: 0 },
  }
}

describe('DocFlowTracePanel [S9 T3]', () => {
  it('渲染 S9 净额/分项/类型/锚/legacy 并展开 facts 不二次请求', async () => {
    svc.traceDocuments.mockResolvedValue({
      ...tracePayload(),
      upstream: {
        items: [
          tracePayload().upstream.items[0],
          tracePayload().upstream.items[0] && {
            ...tracePayload().upstream.items[0],
            peer_id: 'SO-2', rule_id: 'rule_old', display_rule_id: 'rule_old',
            legacy: true, orphan_compensation: true,
            quantities: 0,
            quantity: 3, edge_kinds: ['normal'],
          },
        ],
        total: 2,
      },
    })
    const wrapper = mountTracked(DocFlowTracePanel, {
      props: { objectType: 'delivery', recordId: 1 },
    })
    await flushPromises()

    expect(svc.traceDocuments).toHaveBeenCalledWith({ bo: 'delivery', id: 1 })
    expect(wrapper.find('[data-test="trace-expanded"]').text()).toContain('2 行')
    const rows = wrapper.findAll('[data-test="trace-upstream-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[0].find('[data-test="trace-qty"]').text()).toContain('5')
    expect(rows[0].find('[data-test="trace-breakdown"]').text()).toContain('正向 10')
    expect(rows[0].find('[data-test="trace-breakdown"]').text()).toContain('红字 3')
    expect(rows[0].find('[data-test="trace-breakdown"]').text()).toContain('冲销 2')
    expect(rows[0].find('[data-test="trace-rule"]').text()).toContain('rule_a')
    expect(rows[0].find('[data-test="trace-biz-refs"]').text()).toContain('document:RED-1')
    expect(rows[0].find('[data-test="trace-legacy-badge"]').exists()).toBe(false)

    expect(rows[1].find('[data-test="trace-legacy-badge"]').text()).toContain('legacy')
    expect(rows[1].find('[data-test="trace-orphan-badge"]').exists()).toBe(true)

    expect(wrapper.find('[data-test="trace-facts"]').exists()).toBe(false)
    await wrapper.find('[data-test="trace-facts-toggle"]').trigger('click')
    await flushPromises()
    expect(svc.traceDocuments).toHaveBeenCalledTimes(1)
    const facts = wrapper.findAll('[data-test="trace-facts"] [data-test="trace-fact"]')
    expect(facts).toHaveLength(2)
    expect(wrapper.find('[data-test="trace-facts"]').text()).toContain('red_ink')
    expect(wrapper.find('[data-test="trace-facts"]').text()).toContain('-3')
  })

  it('错误态展示 message+fix_hint 且不保留旧数据；空态渲染提示', async () => {
    svc.traceDocuments.mockResolvedValue(tracePayload())
    const wrapper = mountTracked(DocFlowTracePanel, {
      props: { objectType: 'delivery', recordId: 1 },
    })
    await flushPromises()
    expect(wrapper.findAll('[data-test="trace-upstream-row"]')).toHaveLength(1)

    svc.traceDocuments.mockRejectedValueOnce({
      code: 'DOC_FLOW_FORBIDDEN',
      message: '无追溯权限',
      fixHint: '申请 doc_flow_edge:read',
    })
    await wrapper.setProps({ recordId: 2 })
    await flushPromises()
    expect(wrapper.find('[data-test="trace-error-message"]').text()).toContain('无追溯权限')
    expect(wrapper.find('[data-test="trace-error-fix-hint"]').text()).toContain('doc_flow_edge:read')
    expect(wrapper.findAll('[data-test="trace-upstream-row"]')).toHaveLength(0)

    svc.traceDocuments.mockResolvedValue({
      ...tracePayload(),
      upstream: { items: [], total: 0 },
      downstream: { items: [], total: 0 },
    })
    await wrapper.setProps({ recordId: 3 })
    await flushPromises()
    expect(wrapper.find('[data-test="trace-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="trace-upstream-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="trace-downstream-empty"]').exists()).toBe(true)
  })

  it('外部协作关系独立只读区：实例徽标/虚线节点/参考数量灰显/未知 kind 告警/无写入按钮', async () => {
    const externalItem = {
      peer_bo: 'collab_order', peer_id: 'EXT-1', peer_item: 'L1',
      peer_instance_id: 'tenant-b',
      peer_docs: [{ bo: 'collab_order', id: 'EXT-1', item: 'L1' }],
      edge_kind: 'collab', rule_id: 'collab.link', display_rule_id: 'collab.link',
      quantity_fact: false, quantity_role: 'reference', external: true,
      signed_qty: null, reference_qty: 12, edge_kinds: ['collab'],
      edge_count: 1, raw_count: 1,
      facts: [{
        edge_id: 'ext1', edge_kind: 'collab', quantity: 12, signed_qty: null,
        reference_qty: 12, quantity_fact: false, external: true,
        flow_direction: 'external', sync_status: 'unknown', status: 'active',
      }],
    }
    const unknownItem = {
      ...externalItem, peer_id: 'EXT-2', peer_instance_id: '',
      edge_kind: 'mystery', edge_kinds: ['mystery'], reference_qty: 3,
    }
    svc.traceDocuments.mockResolvedValue({
      ...tracePayload(),
      legend: {
        ...tracePayload().legend,
        quantity_edge_kinds: ['normal', 'red_ink', 'counter', 'reversal'],
        non_quantity_edge_kinds: ['collab'],
        external_flow_direction: 'external',
        unknown_flow_direction: 'unknown',
      },
      external_relations: {
        upstream: [externalItem],
        downstream: [unknownItem],
        total: 2,
      },
    })
    const wrapper = mountTracked(DocFlowTracePanel, {
      props: { objectType: 'delivery', recordId: 1 },
    })
    await flushPromises()

    const section = wrapper.find('[data-test="trace-external-section"]')
    expect(section.exists()).toBe(true)
    expect(section.text()).toContain('只读')
    const rows = wrapper.findAll('[data-test="trace-external-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[0].attributes('data-peer-instance')).toBe('tenant-b')
    expect(rows[0].find('[data-test="trace-external-instance"]').text()).toBe('tenant-b')
    expect(rows[0].find('[data-test="trace-external-non-quantity"]').exists()).toBe(true)
    expect(rows[0].find('[data-test="trace-external-ref-qty"]').text()).toContain('12')
    expect(rows[0].find('[data-test="trace-external-unknown"]').exists()).toBe(false)
    expect(rows[1].find('[data-test="trace-external-instance"]').text()).toBe('外部实例')
    expect(rows[1].find('[data-test="trace-external-unknown"]').text()).toContain('未知类型')
    // 外部关系区只读：不存在任何调整/写入按钮
    expect(section.findAll('button')).toHaveLength(0)
    expect(section.find('[data-test="trace-external-adjust-btn"]').exists()).toBe(false)
  })

  it('主桶含非数量边时 fail-closed：数量显示占位与告警，facts 参考数量灰显', async () => {
    svc.traceDocuments.mockResolvedValue({
      ...tracePayload({
        quantity_fact: true, has_non_quantity: true,
        facts: [{
          edge_id: 'e9', edge_kind: 'collab', quantity: 7, signed_qty: null,
          reference_qty: 7, quantity_fact: false, external: false,
          flow_direction: 'external', status: 'active',
        }],
      }),
    })
    const wrapper = mountTracked(DocFlowTracePanel, {
      props: { objectType: 'delivery', recordId: 1 },
    })
    await flushPromises()
    expect(wrapper.find('[data-test="trace-has-non-quantity"]').exists()).toBe(true)
    await wrapper.find('[data-test="trace-facts-toggle"]').trigger('click')
    await flushPromises()
    const factQty = wrapper.find('[data-test="trace-fact-qty"]')
    expect(factQty.text()).toContain('参考 7')
    expect(factQty.classes()).toContain('doc-flow-trace__reference-qty')
  })

  it('截断/已平衡/含历史边状态展示 + facts 截断下钻最多 200 条', async () => {
    const edgeIds = Array.from({ length: 205 }, (_, i) => `e${i + 1}`)
    svc.traceDocuments.mockResolvedValue({
      ...tracePayload({
        quantity: 0, balanced: true, has_retired: true,
        facts_truncated: true, edge_ids: edgeIds,
      }),
      truncated: true,
    })
    svc.listEdges.mockResolvedValue({
      items: [{
        id: 'e1', edge_kind: 'normal', quantity: 5, signed_qty: 5,
        flow_direction: 'forward', status: 'active', legacy: false,
      }],
      total: 1,
    })
    const wrapper = mountTracked(DocFlowTracePanel, {
      props: { objectType: 'delivery', recordId: 1 },
    })
    await flushPromises()
    expect(wrapper.find('[data-test="trace-truncated"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="trace-balanced"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="trace-edge-count"]').text()).toContain('含历史边')
    await wrapper.find('[data-test="trace-facts-toggle"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="trace-facts-truncated"]').exists()).toBe(true)
    await wrapper.find('[data-test="trace-load-all-facts"]').trigger('click')
    await flushPromises()
    expect(svc.listEdges).toHaveBeenCalledWith({
      edge_ids: edgeIds.slice(0, 200).join(','),
    })
    expect(wrapper.findAll('[data-test="trace-fact"]')).toHaveLength(1)
    expect(wrapper.find('[data-test="trace-facts-truncated"]').text())
      .toContain('明细已截断')
  })
})
