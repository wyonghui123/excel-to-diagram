import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { useAuthStore } from '@/stores/authStore'

vi.mock('@/services/domain/X1/docFlowService', () => ({
  listRules: vi.fn(),
  getRule: vi.fn(),
  listRuleRevisions: vi.fn(),
  createRule: vi.fn(),
  updateRule: vi.fn(),
  publishRule: vi.fn(),
  deprecateRule: vi.fn(),
  rollbackRule: vi.fn(),
  validateRule: vi.fn(),
  simulateRule: vi.fn(),
  getRuleXml: vi.fn(),
  copyRuleDraft: vi.fn(),
  diffRuleVersions: vi.fn(),
  diffRuleBaseline: vi.fn(),
  fetchEffectiveRules: vi.fn(),
  listLookups: vi.fn(),
  replaceLookup: vi.fn(),
  deleteLookup: vi.fn(),
}))

import * as svc from '@/services/domain/X1/docFlowService'
import DocFlowRuleWorkbench from '../DocFlowRuleWorkbench.vue'

function mountWithPermissions(permissions) {
  setActivePinia(createPinia())
  const auth = useAuthStore()
  auth.user = { user_id: 1, username: 'tester', permissions }
  return mount(DocFlowRuleWorkbench)
}

beforeEach(() => {
  vi.clearAllMocks()
  svc.listRules.mockResolvedValue({
    rules: [{
      rule_id: 'shipment_line_to_issue_txn',
      source_bo: 'shipment_line',
      target_bo: 'inventory_transaction',
      pool: 'inventory_issue',
      status: 'active',
      version_no: 2,
    }],
  })
  svc.getRule.mockResolvedValue({
    source: 'platform',
    version_no: 2,
    status: 'active',
    rule: {
      rule_id: 'shipment_line_to_issue_txn',
      source_bo: 'shipment_line',
      target_bo: 'inventory_transaction',
      pool: 'inventory_issue',
    },
  })
  svc.listRuleRevisions.mockResolvedValue({
    revisions: [
      { version_no: 2, status: 'published', change_summary: 'v2', published_by: 'u' },
      { version_no: 1, status: 'archived', change_summary: 'v1', published_by: 'u' },
    ],
  })
  svc.validateRule.mockResolvedValue({ issues: [] })
  svc.simulateRule.mockResolvedValue({ writes: 0, previews: [] })
  svc.createRule.mockResolvedValue({ version_no: 1, status: 'draft' })
  svc.updateRule.mockResolvedValue({ version_no: 2, status: 'draft' })
  svc.publishRule.mockResolvedValue({ version_no: 2, status: 'active' })
  svc.rollbackRule.mockResolvedValue({ version_no: 3, status: 'active' })
  svc.replaceLookup.mockResolvedValue({ written: 1 })
  svc.deleteLookup.mockResolvedValue({ deleted: 2, effective: {} })
  svc.getRuleXml.mockResolvedValue(
    '<docFlowRule ruleId="shipment_line_to_issue_txn" version="2"><pool>inventory_issue</pool></docFlowRule>')
  svc.copyRuleDraft.mockResolvedValue({
    rule_id: 'copied_rule', version_no: 1, status: 'draft',
  })
  svc.diffRuleVersions.mockResolvedValue({
    from_version: 1, to_version: 2,
    changes: [{ field: 'split_key', before: [], after: ['item_id'] }],
    total: 1,
  })
  svc.diffRuleBaseline.mockResolvedValue({
    stale: true, total: 1,
    changes: [{ field: 'split_key', before: ['item_id'], after: [] }],
  })
  svc.fetchEffectiveRules.mockResolvedValue({
    rules: [{
      rule_id: 'shipment_line_to_issue_txn',
      configurable_fields: [
        { field: 'edge_kind', label: '边类型', type: 'string', enum: ['normal', 'red_ink', 'counter'], widget: 'select' },
        { field: 'reversal_anchor', label: '冲销锚定策略', type: 'string', widget: 'select' },
        { field: 'idem_key_fields', label: '结构化幂等键字段', type: 'json', widget: 'textarea' },
        { field: 'origin_ref_fields', label: '退货来源引用字段映射', type: 'json', widget: 'textarea' },
        { field: 'return_base_field', label: '可退基准字段', type: 'string', widget: 'input' },
      ],
      enums: {
        edge_kind: ['normal', 'red_ink', 'counter'],
        reversal_anchor: ['explicit', 'auto'],
        flow_direction: ['forward', 'reverse'],
        flow_direction_by_edge_kind: {
          normal: 'forward', red_ink: 'reverse', counter: 'reverse', reversal: 'reverse',
        },
      },
    }],
  })
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('DocFlowRuleWorkbench', () => {
  it('无权限时隐藏操作并提示无查看权限', async () => {
    const wrapper = mountWithPermissions([])
    await flushPromises()
    expect(wrapper.find('[data-test="no-permission"]').exists()).toBe(true)
    expect(svc.listRules).not.toHaveBeenCalled()
    expect(wrapper.find('[data-test="btn-new"]').exists()).toBe(false)
  })

  it('列出规则、编辑草稿、校验、试算、发布与回滚', async () => {
    const wrapper = mountWithPermissions(['doc_flow_rule:manage'])
    await flushPromises()
    expect(svc.listRules).toHaveBeenCalled()
    expect(wrapper.find('[data-rule="shipment_line_to_issue_txn"]').exists()).toBe(true)

    await wrapper.find('[data-test="btn-select"]').trigger('click')
    await flushPromises()
    expect(svc.getRule).toHaveBeenCalledWith('shipment_line_to_issue_txn')
    expect(wrapper.find('[data-test="revisions"]').text()).toContain('v2')

    await wrapper.find('[data-test="btn-validate"]').trigger('click')
    await flushPromises()
    expect(svc.validateRule).toHaveBeenCalled()
    expect(wrapper.find('[data-test="message"]').text()).toContain('校验通过')

    await wrapper.find('[data-test="btn-simulate"]').trigger('click')
    await flushPromises()
    expect(svc.simulateRule).toHaveBeenCalled()
    expect(wrapper.find('[data-test="simulation"]').exists()).toBe(true)

    await wrapper.find('[data-test="btn-save-draft"]').trigger('click')
    await flushPromises()
    expect(svc.updateRule).toHaveBeenCalled()

    await wrapper.find('[data-test="btn-publish"]').trigger('click')
    await flushPromises()
    expect(svc.publishRule).toHaveBeenCalledWith(
      'shipment_line_to_issue_txn', { expected_version: 2 })

    const rollbackButtons = wrapper.findAll('[data-test="btn-rollback"]')
    expect(rollbackButtons.length).toBe(1)
    await rollbackButtons[0].trigger('click')
    await flushPromises()
    expect(svc.rollbackRule).toHaveBeenCalledWith(
      'shipment_line_to_issue_txn', 1, { expected_version: 2 })
  })

  it('S7 基线过期提示、diff、XML 只读视图与复制草稿', async () => {
    svc.getRule.mockResolvedValue({
      source: 'tenant_override',
      version_no: 2,
      status: 'active',
      base: {
        base_version: 1,
        stale: true,
        platform_version: 3,
        reason: '平台基线已更新，租户覆盖需复核',
      },
      baseline_rule: {
        rule_id: 'shipment_line_to_issue_txn',
        pool: 'inventory_issue',
      },
      available_hooks: {
        check: [{ hook_id: 'doc_flow.hook.check', version: '1.0.0' }],
        map: [{ hook_id: 'doc_flow.hook.map', version: '1.0.0' }],
        create: [],
      },
      rule: {
        rule_id: 'shipment_line_to_issue_txn',
        source_bo: 'shipment_line',
        target_bo: 'inventory_transaction',
        pool: 'inventory_issue',
      },
    })
    const wrapper = mountWithPermissions(['doc_flow_rule:manage'])
    await flushPromises()
    await wrapper.find('[data-test="btn-select"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="base-stale"]').text()).toContain('平台基线已更新')
    expect(wrapper.find('[data-test="deprecated-fields-hint"]').text())
      .toContain('merge_key')
    expect(wrapper.find('[data-test="baseline-rule"]').text())
      .toContain('inventory_issue')
    await wrapper.find('[data-test="hook-select-check"]').setValue('doc_flow.hook.check')
    expect(wrapper.find('[data-test="rule-json"]').element.value)
      .toContain('doc_flow.hook.check')

    await wrapper.find('[data-test="btn-baseline-diff"]').trigger('click')
    await flushPromises()
    expect(svc.diffRuleBaseline).toHaveBeenCalledWith('shipment_line_to_issue_txn')
    expect(wrapper.find('[data-test="diff-view"]').text()).toContain('split_key')

    await wrapper.find('[data-test="btn-xml"]').trigger('click')
    await flushPromises()
    expect(svc.getRuleXml).toHaveBeenCalledWith('shipment_line_to_issue_txn', 2)
    expect(wrapper.find('[data-test="xml-view"]').text()).toContain('docFlowRule')

    await wrapper.find('[data-test="btn-diff-prev"]').trigger('click')
    await flushPromises()
    expect(svc.diffRuleVersions).toHaveBeenCalledWith(
      'shipment_line_to_issue_txn', 1, 2)
    expect(wrapper.find('[data-test="diff-view"]').text()).toContain('split_key')

    await wrapper.find('[data-test="copy-target-rule-id"]').setValue('copied_rule')
    await wrapper.find('[data-test="btn-copy-draft"]').trigger('click')
    await flushPromises()
    expect(svc.copyRuleDraft).toHaveBeenCalledWith(
      'shipment_line_to_issue_txn', { new_rule_id: 'copied_rule' })
  })

  it('校验失败展示 issue 列表', async () => {
    svc.validateRule.mockResolvedValue({
      issues: [{ path: 'pool', code: 'DOC_FLOW_POOL_UNKNOWN', message: '未知池' }],
    })
    const wrapper = mountWithPermissions(['doc_flow_rule:manage'])
    await flushPromises()
    await wrapper.find('[data-test="btn-select"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-test="btn-validate"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="issues"]').text()).toContain('未知池')
    expect(wrapper.find('[data-test="btn-publish"]').attributes('disabled')).toBeDefined()
  })

  it('规则工作台按 schema 元数据动态渲染 S9 字段并回写规则 JSON', async () => {
    const wrapper = mountWithPermissions(['doc_flow_rule:manage'])
    await flushPromises()
    await wrapper.find('[data-test="btn-select"]').trigger('click')
    await flushPromises()
    expect(svc.fetchEffectiveRules).toHaveBeenCalled()
    expect(wrapper.find('[data-test="schema-fields"]').exists()).toBe(true)
    const edgeKind = wrapper.find('[data-test="schema-field-edge_kind"]')
    expect(edgeKind.exists()).toBe(true)
    expect(edgeKind.findAll('option').map((o) => o.element.value))
      .toEqual(expect.arrayContaining(['normal', 'red_ink', 'counter']))
    const anchor = wrapper.find('[data-test="schema-field-reversal_anchor"]')
    expect(anchor.findAll('option').map((o) => o.element.value))
      .toEqual(expect.arrayContaining(['explicit', 'auto']))
    await edgeKind.setValue('red_ink')
    await flushPromises()
    expect(wrapper.find('[data-test="flow-direction"]').text()).toContain('reverse')
    await wrapper.find('[data-test="schema-field-idem_key_fields"]').setValue('["qty"]')
    await flushPromises()
    const parsed = JSON.parse(wrapper.find('[data-test="rule-json"]').element.value)
    expect(parsed.edge_kind).toBe('red_ink')
    expect(parsed.idem_key_fields).toEqual(['qty'])
  })

  it('schema 字段按 widget 渲染并分组，JSON 非法即时提示并禁用保存/发布', async () => {
    const wrapper = mountWithPermissions(['doc_flow_rule:manage'])
    await flushPromises()
    await wrapper.find('[data-test="btn-select"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="schema-group-json"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="schema-group-enum"]').exists()).toBe(true)
    const idem = wrapper.find('[data-test="schema-field-idem_key_fields"]')
    expect(idem.element.tagName).toBe('TEXTAREA')
    await idem.setValue('["qty",')
    await flushPromises()
    expect(wrapper.find('[data-test="schema-field-error-idem_key_fields"]').text())
      .toContain('JSON 解析失败')
    expect(wrapper.find('[data-test="btn-save-draft"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="btn-publish"]').attributes('disabled')).toBeDefined()

    await idem.setValue('["qty"]')
    await flushPromises()
    expect(wrapper.find('[data-test="schema-field-error-idem_key_fields"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="btn-save-draft"]').attributes('disabled')).toBeUndefined()
    const parsed = JSON.parse(wrapper.find('[data-test="rule-json"]').element.value)
    expect(parsed.idem_key_fields).toEqual(['qty'])
  })

  it('码表维护：加载、保存、删除租户覆盖', async () => {
    svc.listLookups.mockResolvedValue({
      items: [{ lookup_code: 'unit', values: { kg: 'KG' } }],
    })
    const wrapper = mountWithPermissions(['doc_flow_lookup:manage'])
    await flushPromises()
    const codeInput = wrapper.find('[data-test="lookup-code"]')
    await codeInput.setValue('unit')
    await wrapper.find('[data-test="btn-load-lookup"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="lookup-json"]').element.value)
      .toContain('kg')

    await wrapper.find('[data-test="lookup-json"]').setValue(
      JSON.stringify([{ source_value: 'kg', target_value: 'KILOGRAM' }]))
    await wrapper.find('[data-test="btn-save-lookup"]').trigger('click')
    await flushPromises()
    expect(svc.replaceLookup).toHaveBeenCalledWith(
      'unit', [{ source_value: 'kg', target_value: 'KILOGRAM' }])

    await wrapper.find('[data-test="btn-delete-lookup"]').trigger('click')
    await flushPromises()
    expect(svc.deleteLookup).toHaveBeenCalledWith('unit')
    expect(wrapper.find('[data-test="message"]').text()).toContain('已删除租户覆盖')
  })
})
