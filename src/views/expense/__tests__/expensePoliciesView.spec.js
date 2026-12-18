/**
 * ExpensePoliciesView.spec.js — 费用政策管理（财务费控 P0 前端契约）
 * 覆盖: 政策/类别列表加载、激活政策、打开规则抽屉并加载规则。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'

const mocks = vi.hoisted(() => ({
  listPolicies: vi.fn(),
  listCategories: vi.fn(),
  createPolicy: vi.fn(),
  updatePolicy: vi.fn(),
  deletePolicy: vi.fn(),
  activatePolicy: vi.fn(),
  retirePolicy: vi.fn(),
  listPolicyRules: vi.fn(),
  createPolicyRule: vi.fn(),
  deletePolicyRule: vi.fn(),
  createCategory: vi.fn(),
  updateCategory: vi.fn(),
  deleteCategory: vi.fn()
}))

vi.mock('@/utils/api', () => ({
  API_BASE: '/api/v1',
  API_BASE_V2: '/api/v2',
  expenseApi: mocks,
  selfServiceApi: {}
}))

vi.mock('@/composables/useMessage', () => ({
  useMessage: () => ({
    success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn()
  })
}))

import ExpensePoliciesView from '../ExpensePoliciesView.vue'

const POLICIES = {
  success: true,
  data: {
    items: [
      {
        id: 1, code: 'P_API', name: '差旅政策', scope_type: 'global',
        scope_id: null, effective_from: '2026-01-01', effective_to: null,
        audit_required: 1, status: 'draft',
        rules: [{ id: 11, rule_code: 'R_LIMIT', rule_type: 'limit_per_item', severity: 'warn', status: 'active' }]
      }
    ],
    total: 1
  }
}

const CATEGORIES = {
  success: true,
  data: {
    items: [
      {
        id: 4, code: 'PER_DIEM', name: '差旅补贴', category_group: 'meal',
        receipt_required: 0, allow_personal_expense: 1, status: 'active'
      }
    ],
    total: 1
  }
}

let wrapper

function findInput(testId) {
  const el = document.querySelector(`[data-testid="${testId}"]`)
  if (!el) return null
  return el.tagName === 'INPUT' ? el : el.querySelector('input')
}

async function mountView() {
  wrapper = mount(ExpensePoliciesView, {
    attachTo: document.body,
    global: {
      stubs: {
        PageShell: {
          template: '<div><slot name="title-bar-actions" /><slot /></div>'
        },
        AppCard: { template: '<div><slot /></div>' }
      }
    }
  })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  mocks.listPolicies.mockReset().mockResolvedValue(POLICIES)
  mocks.listCategories.mockReset().mockResolvedValue(CATEGORIES)
  mocks.activatePolicy.mockReset().mockResolvedValue({ success: true, data: { status: 'active' } })
  mocks.retirePolicy.mockReset().mockResolvedValue({ success: true, data: { status: 'retired' } })
  mocks.deletePolicy.mockReset().mockResolvedValue({ success: true, data: {} })
  mocks.createPolicy.mockReset().mockResolvedValue({ success: true, data: { id: 2 } })
  mocks.listPolicyRules.mockReset().mockResolvedValue({
    success: true, data: { items: POLICIES.data.items[0].rules }
  })
  mocks.createPolicyRule.mockReset().mockResolvedValue({ success: true, data: { id: 12 } })
  mocks.deletePolicyRule.mockReset().mockResolvedValue({ success: true, data: {} })
  mocks.deleteCategory.mockReset().mockResolvedValue({ success: true, data: { status: 'inactive' } })
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
})

describe('ExpensePoliciesView', () => {
  it('加载政策与类别列表', async () => {
    await mountView()
    expect(mocks.listPolicies).toHaveBeenCalledWith({ with_rules: 1 })
    expect(mocks.listCategories).toHaveBeenCalledWith({ include_inactive: 1 })
    expect(wrapper.text()).toContain('P_API')
    expect(wrapper.text()).toContain('差旅政策')
    expect(wrapper.text()).toContain('草稿')
  })

  it('草稿政策激活调用 activatePolicy', async () => {
    await mountView()
    const btn = wrapper.find('[data-testid="btn-activate"]')
    expect(btn.exists()).toBe(true)
    await btn.trigger('click')
    await flushPromises()
    expect(mocks.activatePolicy).toHaveBeenCalledWith(1)
  })

  it('打开规则抽屉展示规则并可添加规则', async () => {
    await mountView()
    await wrapper.find('[data-testid="btn-rules"]').trigger('click')
    await nextTick()
    const ruleCodeInput = document.querySelector('.el-drawer input')
    expect(ruleCodeInput).toBeTruthy()
    ruleCodeInput.value = 'R_NEW'
    ruleCodeInput.dispatchEvent(new Event('input'))
    const add = document.querySelector('[data-testid="btn-add-rule"]')
    expect(add).toBeTruthy()
    add.click()
    await flushPromises()
    expect(mocks.createPolicyRule).toHaveBeenCalledTimes(1)
    const [policyId, payload] = mocks.createPolicyRule.mock.calls[0]
    expect(policyId).toBe(1)
    expect(payload.rule_code).toBe('R_NEW')
    expect(payload.rule_type).toBe('limit_per_item')
  })

  it('新建政策弹窗保存调用 createPolicy', async () => {
    await mountView()
    await wrapper.find('[data-testid="btn-new-policy"]').trigger('click')
    await nextTick()
    const codeInput = findInput('policy-code')
    const nameInput = findInput('policy-name')
    expect(codeInput).toBeTruthy()
    expect(nameInput).toBeTruthy()
    codeInput.value = 'P_NEW'
    codeInput.dispatchEvent(new Event('input'))
    nameInput.value = '新政策'
    nameInput.dispatchEvent(new Event('input'))
    const save = document.querySelector('[data-testid="btn-save-policy"]')
    save.click()
    await flushPromises()
    expect(mocks.createPolicy).toHaveBeenCalledTimes(1)
    expect(mocks.createPolicy.mock.calls[0][0].code).toBe('P_NEW')
    expect(mocks.createPolicy.mock.calls[0][0].name).toBe('新政策')
  })
})
