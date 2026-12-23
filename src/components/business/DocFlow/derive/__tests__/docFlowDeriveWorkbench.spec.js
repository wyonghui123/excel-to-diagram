import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'
import DocFlowDeriveLauncher from '../DocFlowDeriveLauncher.vue'
import DocFlowWorkbench from '../DocFlowWorkbench.vue'
import DocFlowSourceTable from '../DocFlowSourceTable.vue'
import { resolveBlockedReason, selectionModeForDirection } from '../deriveGuards'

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
    rule_id: 'r1',
    source_bo: 'sales_order',
    target_bo: 'outbound_order',
    flow_direction: 'push',
    source_columns: [{ field: 'code', label: '单号' }],
    target_fields: { head: [], line: [] },
    derived_capabilities: {
      selection_modes: ['push', 'select'],
      two_level: false,
      flow_direction: 'push',
    },
    rule_permissions: { source_read: true, target_create: true, target_update: false, append: false },
    append_available: false,
    append_blocked_reason: 'DOC_FLOW_APPEND_UNSUPPORTED',
    blocked_reason: 'DOC_FLOW_APPEND_UNSUPPORTED',
    ...overrides,
  }
}

function sourceData(overrides = {}) {
  return {
    items: [
      { source_id: 1, code: 'SO-1', quantity: 10, consumed_qty: 2, remaining: 8, eligible: true, already_linked: false },
    ],
    columns: [{ field: 'code', label: '单号' }],
    total: 1,
    page: 1,
    page_size: 20,
    ...overrides,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  tenantState.currentTenantId = 'tenant-a'
  tenantState.bootstrapVersion = 0
  svc.fetchEffectiveRules.mockResolvedValue({ rules: [makeRule()], total: 1 })
  svc.fetchSources.mockResolvedValue(sourceData())
})

describe('deriveGuards 方向/阻断判定', () => {
  it('选择模式映射：push/select(拉单)/append', () => {
    expect(selectionModeForDirection('push')).toBe('push')
    expect(selectionModeForDirection('pull')).toBe('select')
    expect(selectionModeForDirection('append')).toBe('append')
  })

  it('普通 push 规则不被 append 语义的 blocked_reason 阻断', () => {
    const rule = makeRule({ blocked_reason: 'DOC_FLOW_APPEND_UNSUPPORTED' })
    expect(resolveBlockedReason(rule, 'push')).toBe('')
  })

  it('append 消费 append_available / append_blocked_reason / rule_permissions.append', () => {
    const unsupported = makeRule({
      append_available: false,
      append_blocked_reason: 'DOC_FLOW_APPEND_UNSUPPORTED',
      rule_permissions: { source_read: true, target_create: true, target_update: false, append: true },
    })
    expect(resolveBlockedReason(unsupported, 'append')).toBe('DOC_FLOW_APPEND_UNSUPPORTED')

    const forbidden = makeRule({
      append_available: false,
      append_blocked_reason: 'DOC_FLOW_FORBIDDEN',
      rule_permissions: { source_read: true, target_create: true, target_update: false, append: false },
    })
    expect(resolveBlockedReason(forbidden, 'append')).toBe('DOC_FLOW_FORBIDDEN')
  })

  it('无 source_read/target_create 权限的 push 规则被阻断', () => {
    const rule = makeRule({
      rule_permissions: { source_read: false, target_create: true, target_update: false, append: false },
    })
    expect(resolveBlockedReason(rule, 'push')).toBe('DOC_FLOW_FORBIDDEN')
  })
})

describe('DocFlowWorkbench 多规则与分批 [S9-5 U2-02]', () => {
  it('多规则选择：按规则分批并提示跨规则提示，取消/切换零写请求', async () => {
    const r1 = makeRule({ rule_id: 'r1' })
    const r2 = makeRule({ rule_id: 'r2', source_columns: [{ field: 'code', label: '单号' }] })
    const wrapper = mountTracked(DocFlowWorkbench, {
      props: {
        rules: [r1, r2],
        direction: 'push',
        objectType: 'sales_order',
        selectedIds: [],
      },
    })
    await flushPromises()

    expect(wrapper.findAll('[data-test="rule-batch"]')).toHaveLength(1)
    expect(wrapper.find('[data-test="cross-rule-batch-tip"]').exists()).toBe(false)
    expect(svc.fetchSources).toHaveBeenCalledWith('r1', expect.objectContaining({ mode: 'push' }))

    await wrapper.find('[data-test="rule-checkbox-r2"]').setValue(true)
    await flushPromises()

    expect(wrapper.findAll('[data-test="rule-batch"]')).toHaveLength(2)
    expect(wrapper.findAll('[data-test="rule-batch"]').map((n) => n.attributes('data-rule'))).toEqual(['r1', 'r2'])
    expect(wrapper.find('[data-test="cross-rule-batch-tip"]').text()).toContain('已选择 2 条规则')
    expect(wrapper.find('[data-test="cross-rule-batch-tip"]').text()).toContain('r1、r2')
    expect(svc.fetchSources).toHaveBeenCalledWith('r2', expect.objectContaining({ mode: 'push' }))
    expect(svc.deriveDocuments).not.toHaveBeenCalled()

    // 取消勾选规则 r1 → 移除对应批次，仍无任何写请求
    await wrapper.find('[data-test="rule-checkbox-r1"]').setValue(false)
    await flushPromises()
    expect(wrapper.findAll('[data-test="rule-batch"]')).toHaveLength(1)
    expect(svc.deriveDocuments).not.toHaveBeenCalled()
  })

  it('无权限规则标灰不可选，自动选中第一条可用规则', async () => {
    const forbidden = makeRule({
      rule_id: 'r-forbidden',
      rule_permissions: { source_read: false, target_create: false, target_update: false, append: false },
    })
    const allowed = makeRule({ rule_id: 'r-allowed' })
    const wrapper = mountTracked(DocFlowWorkbench, {
      props: { rules: [forbidden, allowed], direction: 'push', objectType: 'sales_order' },
    })
    await flushPromises()

    const forbiddenBox = wrapper.find('[data-test="rule-checkbox-r-forbidden"]')
    expect(forbiddenBox.attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="rule-blocked-r-forbidden"]').text()).toBe('DOC_FLOW_FORBIDDEN')
    expect(wrapper.find('[data-test="rule-checkbox-r-allowed"]').element.checked).toBe(true)
    expect(svc.fetchSources).toHaveBeenCalledTimes(1)
    expect(svc.fetchSources).toHaveBeenCalledWith('r-allowed', expect.anything())
  })

  it('append：展示固定目标头、目标头字段只读、仅新增草稿提示', async () => {
    const appendRule = makeRule({
      rule_id: 'r-append',
      flow_direction: 'append',
      derived_capabilities: { selection_modes: ['append'], two_level: true, flow_direction: 'append' },
      target_fields: { head: [{ field: 'code', label: '单号' }, { field: 'customer', label: '客户' }], line: [] },
      rule_permissions: { source_read: true, target_create: true, target_update: false, append: true },
      append_available: true,
      append_blocked_reason: '',
      blocked_reason: '',
    })
    const wrapper = mountTracked(DocFlowWorkbench, {
      props: {
        rules: [appendRule],
        direction: 'append',
        objectType: 'sales_order',
        targetId: 88,
        targetData: { code: 'SO-88', customer: 'ACME' },
      },
    })
    await flushPromises()

    expect(wrapper.find('[data-test="append-target-header"]').text()).toContain('sales_order #88')
    const codeInput = wrapper.find('[data-test="head-field-code"]')
    expect(codeInput.element.readOnly).toBe(true)
    expect(codeInput.element.value).toBe('SO-88')
    const customerInput = wrapper.find('[data-test="head-field-customer"]')
    expect(customerInput.element.readOnly).toBe(true)
    expect(customerInput.element.value).toBe('ACME')
    expect(wrapper.find('[data-test="append-draft-note"]').exists()).toBe(true)
    expect(svc.fetchSources).toHaveBeenCalledWith('r-append', expect.objectContaining({
      mode: 'append',
      target_bo: 'sales_order',
      target_id: 88,
      head_context: {
        code: 'SO-88',
        customer: 'ACME',
        target_bo: 'sales_order',
        target_id: 88,
      },
    }))
  })

  it('全部规则无权限时显示阻断提示且不拉取来源', async () => {
    const forbidden = makeRule({
      rule_id: 'r-forbidden',
      rule_permissions: { source_read: false, target_create: false, target_update: false, append: false },
    })
    const wrapper = mountTracked(DocFlowWorkbench, {
      props: { rules: [forbidden], direction: 'push', objectType: 'sales_order' },
    })
    await flushPromises()
    expect(wrapper.find('[data-test="workbench-blocked-tip"]').exists()).toBe(true)
    expect(svc.fetchSources).not.toHaveBeenCalled()
    expect(svc.deriveDocuments).not.toHaveBeenCalled()
  })
})

describe('DocFlowSourceTable 服务端分页/过滤/已挂灰显 [S9-5 U2-02]', () => {
  it('push：已挂行标灰不可选并原样展示 blocked_reason；普通行可选', async () => {
    svc.fetchSources.mockResolvedValue(sourceData({
      items: [
        { source_id: 1, code: 'SO-1', eligible: true, already_linked: false },
        { source_id: 2, code: 'SO-2', eligible: false, already_linked: true, blocked_reason: 'ALREADY_LINKED' },
      ],
      total: 2,
    }))
    const wrapper = mountTracked(DocFlowSourceTable, {
      props: { rule: makeRule(), direction: 'push', objectType: 'sales_order' },
    })
    await flushPromises()

    const rows = wrapper.findAll('[data-test="source-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[1].classes()).toContain('is-blocked')
    expect(wrapper.find('[data-test="source-checkbox-1"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-test="source-checkbox-2"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="row-blocked-reason"]').text()).toBe('ALREADY_LINKED')
    expect(svc.fetchSources).toHaveBeenCalledWith('r1', { mode: 'push', page: 1, page_size: 20 })
  })

  it('服务端过滤与分页参数透传', async () => {
    svc.fetchSources.mockImplementation(async (_ruleId, payload) => sourceData({
      total: 45,
      page: payload.page || 1,
    }))
    const wrapper = mountTracked(DocFlowSourceTable, {
      props: { rule: makeRule(), direction: 'push', pageSize: 20 },
    })
    await flushPromises()

    expect(wrapper.find('[data-test="pager-total"]').text()).toBe('45')
    await wrapper.find('[data-test="filter-code"]').setValue('SO-9')
    await wrapper.find('[data-test="source-filter-apply"]').trigger('click')
    await flushPromises()
    expect(svc.fetchSources).toHaveBeenLastCalledWith('r1', {
      mode: 'push',
      page: 1,
      page_size: 20,
      filters: { code: 'SO-9' },
    })

    await wrapper.find('[data-test="next-page"]').trigger('click')
    await flushPromises()
    expect(svc.fetchSources).toHaveBeenLastCalledWith('r1', {
      mode: 'push',
      page: 2,
      page_size: 20,
      filters: { code: 'SO-9' },
    })
    expect(wrapper.find('[data-test="current-page"]').text()).toBe('2')
  })

  it('pull 拉单使用 select 模式；append 传 target_bo/target_id', async () => {
    const pullWrapper = mountTracked(DocFlowSourceTable, {
      props: { rule: makeRule(), direction: 'pull', objectType: 'sales_order' },
    })
    await flushPromises()
    expect(svc.fetchSources).toHaveBeenCalledWith('r1', {
      mode: 'select',
      page: 1,
      page_size: 20,
      target_bo: 'sales_order',
    })

    svc.fetchSources.mockClear()
    const appendWrapper = mountTracked(DocFlowSourceTable, {
      props: { rule: makeRule(), direction: 'append', objectType: 'sales_order', targetId: 99 },
    })
    await flushPromises()
    expect(svc.fetchSources).toHaveBeenCalledWith('r1', {
      mode: 'append',
      page: 1,
      page_size: 20,
      target_bo: 'sales_order',
      target_id: 99,
    })
    expect(pullWrapper.exists()).toBe(true)
    expect(appendWrapper.find('[data-test="append-draft-note"]').exists()).toBe(true)
  })

  it('403 权限拒绝原样展示 fix_hint', async () => {
    svc.fetchSources.mockRejectedValue({
      message: '无权读取上游行',
      code: 'DOC_FLOW_FORBIDDEN',
      status: 403,
      fixHint: '请联系管理员授予源单据读取权限',
    })
    const wrapper = mountTracked(DocFlowSourceTable, {
      props: { rule: makeRule(), direction: 'push' },
    })
    await flushPromises()
    expect(wrapper.find('[data-test="source-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="fix-hint"]').text()).toBe('请联系管理员授予源单据读取权限')
  })
})

describe('DocFlowDeriveLauncher 入口与权限 [S9-5 U2-02 / U2-04]', () => {
  it('push 入口按 source_bo 拉取 effective；pull 按 target_bo 拉取', async () => {
    const pushWrapper = mountTracked(DocFlowDeriveLauncher, {
      props: {
        showEntry: true,
        direction: 'push',
        objectType: 'sales_order',
        sourceBo: 'sales_order',
      },
    })
    await flushPromises()
    expect(svc.fetchEffectiveRules).toHaveBeenCalledWith({ source_bo: 'sales_order' })
    expect(pushWrapper.find('[data-test="doc-flow-launcher-btn"]').exists()).toBe(true)

    svc.fetchEffectiveRules.mockClear()
    const pullWrapper = mountTracked(DocFlowDeriveLauncher, {
      props: {
        showEntry: true,
        direction: 'pull',
        objectType: 'sales_order',
        targetBo: 'sales_order',
      },
    })
    await flushPromises()
    expect(svc.fetchEffectiveRules).toHaveBeenCalledWith({ target_bo: 'sales_order' })
    expect(pullWrapper.exists()).toBe(true)
  })

  it('无权限时按钮禁用、展示 DTO blocked_reason，且 open() 不可绕过', async () => {
    svc.fetchEffectiveRules.mockResolvedValue({
      rules: [makeRule({
        flow_direction: 'append',
        derived_capabilities: { selection_modes: ['append'], two_level: true, flow_direction: 'append' },
        blocked_reason: 'DOC_FLOW_FORBIDDEN',
        append_available: false,
        append_blocked_reason: 'DOC_FLOW_FORBIDDEN',
        rule_permissions: { source_read: true, target_create: true, target_update: false, append: false },
      })],
      total: 1,
    })
    const wrapper = mountTracked(DocFlowDeriveLauncher, {
      props: { showEntry: true, direction: 'append', objectType: 'sales_order', targetId: 5 },
      global: { stubs: { teleport: true } },
    })
    await flushPromises()

    const btn = wrapper.find('[data-test="doc-flow-launcher-btn"]')
    expect(btn.attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="launcher-blocked-reason"]').text()).toBe('DOC_FLOW_FORBIDDEN')

    wrapper.vm.open()
    await nextTick()
    expect(wrapper.emitted('update:modelValue')).toBeFalsy()
    expect(svc.deriveDocuments).not.toHaveBeenCalled()
  })

  it('append 未保存禁用并显示原因（不可打开、零写请求）', async () => {
    svc.fetchEffectiveRules.mockResolvedValue({
      rules: [makeRule({
        flow_direction: 'append',
        derived_capabilities: { selection_modes: ['append'], two_level: true, flow_direction: 'append' },
        rule_permissions: { source_read: true, target_create: true, target_update: false, append: true },
        append_available: true,
        append_blocked_reason: '',
        blocked_reason: '',
      })],
      total: 1,
    })
    const wrapper = mountTracked(DocFlowDeriveLauncher, {
      props: {
        showEntry: true,
        direction: 'append',
        objectType: 'sales_order',
        targetId: 5,
        targetSaved: false,
      },
      global: { stubs: { teleport: true } },
    })
    await flushPromises()

    expect(wrapper.find('[data-test="doc-flow-launcher-btn"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="launcher-blocked-reason"]').text()).toContain('未保存')
    wrapper.vm.open()
    await nextTick()
    expect(wrapper.emitted('update:modelValue')).toBeFalsy()
    expect(svc.deriveDocuments).not.toHaveBeenCalled()
  })

  it('append 已保存：打开弹窗，取消只关闭不发送写请求', async () => {
    svc.fetchEffectiveRules.mockResolvedValue({
      rules: [makeRule({
        flow_direction: 'append',
        derived_capabilities: { selection_modes: ['append'], two_level: true, flow_direction: 'append' },
        target_fields: { head: [{ field: 'code', label: '单号' }], line: [] },
        rule_permissions: { source_read: true, target_create: true, target_update: false, append: true },
        append_available: true,
        append_blocked_reason: '',
        blocked_reason: '',
      })],
      total: 1,
    })
    const wrapper = mountTracked(DocFlowDeriveLauncher, {
      props: {
        showEntry: true,
        direction: 'append',
        objectType: 'sales_order',
        targetId: 5,
        targetData: { code: 'SO-5' },
      },
      global: { stubs: { teleport: true } },
    })
    await flushPromises()

    const btn = wrapper.find('[data-test="doc-flow-launcher-btn"]')
    expect(btn.attributes('disabled')).toBeUndefined()
    await btn.trigger('click')
    await nextTick()
    expect(wrapper.emitted('update:modelValue')[0]).toEqual([true])

    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    expect(wrapper.find('[data-test="doc-flow-workbench"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="head-field-code"]').element.value).toBe('SO-5')

    await wrapper.find('[data-test="launcher-close"]').trigger('click')
    expect(wrapper.emitted('update:modelValue').at(-1)).toEqual([false])
    expect(svc.deriveDocuments).not.toHaveBeenCalled()
  })

  it('effective 接口 403 时展示 fix_hint，入口禁用', async () => {
    svc.fetchEffectiveRules.mockRejectedValue({
      message: '无权查看单据流',
      code: 'DOC_FLOW_FORBIDDEN',
      status: 403,
      fixHint: '请联系管理员开通单据流模块权限',
    })
    const wrapper = mountTracked(DocFlowDeriveLauncher, {
      props: { showEntry: true, direction: 'push', objectType: 'sales_order' },
      global: { stubs: { teleport: true } },
    })
    await flushPromises()
    expect(wrapper.find('[data-test="launcher-error"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="fix-hint"]').text()).toBe('请联系管理员开通单据流模块权限')
    expect(wrapper.find('[data-test="doc-flow-launcher-btn"]').attributes('disabled')).toBeDefined()
  })

  it('租户切换后重新拉取 effective 规则（租户隔离）', async () => {
    mountTracked(DocFlowDeriveLauncher, {
      props: { showEntry: true, direction: 'push', objectType: 'sales_order' },
      global: { stubs: { teleport: true } },
    })
    await flushPromises()
    expect(svc.fetchEffectiveRules).toHaveBeenCalledTimes(1)

    tenantState.currentTenantId = 'tenant-b'
    tenantState.bootstrapVersion += 1
    await nextTick()
    await flushPromises()
    expect(svc.fetchEffectiveRules).toHaveBeenCalledTimes(2)
  })
})
