/**
 * ExpenseBudgetsView.spec.js — 费用预算管理（财务费控 P1 前端契约）
 * 覆盖: 预算列表 + 动态用量加载、关闭生效中预算、新建预算提交。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'

const mocks = vi.hoisted(() => ({
  listBudgets: vi.fn(),
  getBudgetUsage: vi.fn(),
  createBudget: vi.fn(),
  updateBudget: vi.fn(),
  deleteBudget: vi.fn(),
  closeBudget: vi.fn()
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

import ExpenseBudgetsView from '../ExpenseBudgetsView.vue'

const BUDGETS = {
  success: true,
  data: {
    items: [
      {
        id: 1, budget_code: 'B2026', name: '2026 年度预算', budget_type: 'global',
        period_start: '2026-01-01', period_end: '2026-12-31', currency_id: 1,
        budget_amount: 10000, warning_threshold_pct: 80, status: 'active'
      }
    ],
    total: 1
  }
}

let wrapper

async function mountView() {
  wrapper = mount(ExpenseBudgetsView, {
    attachTo: document.body,
    global: {
      stubs: {
        PageShell: { template: '<div><slot name="title-bar-actions" /><slot /></div>' },
        AppCard: { template: '<div><slot /></div>' }
      }
    }
  })
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
  mocks.listBudgets.mockResolvedValue(BUDGETS)
  mocks.getBudgetUsage.mockResolvedValue({
    success: true,
    data: {
      budget_id: 1, budget_amount: 10000, used_amount: 2500,
      reserved_amount: 1000, available_amount: 6500
    }
  })
  mocks.createBudget.mockResolvedValue({ success: true, data: { id: 2 } })
  mocks.closeBudget.mockResolvedValue({ success: true, data: { id: 1, status: 'closed' } })
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
})

describe('ExpenseBudgetsView', () => {
  it('加载预算列表并拉取动态用量（不依赖存储的 used 列）', async () => {
    await mountView()
    expect(mocks.listBudgets).toHaveBeenCalledTimes(1)
    expect(mocks.getBudgetUsage).toHaveBeenCalledWith(1)
    expect(wrapper.text()).toContain('B2026')
    expect(wrapper.text()).toContain('2500.00')
    expect(wrapper.text()).toContain('6500.00')
  })

  it('关闭生效中预算调用 closeBudget 并刷新列表', async () => {
    await mountView()
    mocks.closeBudget.mockClear()
    mocks.listBudgets.mockClear()
    const btn = wrapper.find('[data-testid="btn-close-budget"]')
    expect(btn.exists()).toBe(true)
    await btn.trigger('click')
    await flushPromises()
    expect(mocks.closeBudget).toHaveBeenCalledWith(1)
    expect(mocks.listBudgets).toHaveBeenCalledTimes(1)
  })

  it('打开新建弹窗并保存预算', async () => {
    await mountView()
    const newBtn = wrapper.find('[data-testid="btn-new-budget"]')
    await newBtn.trigger('click')
    await nextTick()
    const saveBtn = document.querySelector('[data-testid="btn-save-budget"]')
    expect(saveBtn).toBeTruthy()
    saveBtn.click()
    await flushPromises()
    // 空表单校验：未填编码/名称时不调用 createBudget
    expect(mocks.createBudget).not.toHaveBeenCalled()
  })
})
