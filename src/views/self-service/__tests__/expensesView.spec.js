/**
 * ExpensesView.spec.js — 我的报销（财务费控 P0 前端契约）
 * 覆盖: 选项/列表加载、错误展示、提交、建单草稿、只读助手、票据绑定入口。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const mocks = vi.hoisted(() => ({
  listExpenseOptions: vi.fn(),
  listMyExpenses: vi.fn(),
  createMyExpense: vi.fn(),
  getMyExpense: vi.fn(),
  updateMyExpense: vi.fn(),
  deleteMyExpense: vi.fn(),
  addMyExpenseLine: vi.fn(),
  updateMyExpenseLine: vi.fn(),
  deleteMyExpenseLine: vi.fn(),
  saveMyExpenseAllocation: vi.fn(),
  submitMyExpense: vi.fn(),
  withdrawMyExpense: vi.fn(),
  bindMyExpenseReceipt: vi.fn(),
  createMyExpenseDraft: vi.fn(),
  askExpenseAssistant: vi.fn(),
  listMyExpensePolicies: vi.fn()
}))

vi.mock('@/utils/api', () => ({
  API_BASE: '/api/v1',
  API_BASE_V2: '/api/v2',
  selfServiceApi: mocks,
  expenseApi: {}
}))

vi.mock('@/composables/useMessage', () => ({
  useMessage: () => ({
    success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn()
  })
}))

import ExpensesView from '../ExpensesView.vue'

const OPTIONS = {
  success: true,
  data: {
    employee: { employee_id: 21, org_id: 9, org_unit_id: 9, job_grade: 'P5' },
    base_currency_id: 1,
    categories: [
      { id: 4, code: 'PER_DIEM', name: '差旅补贴' },
      { id: 5, code: 'OFFICE', name: '办公用品' }
    ],
    currencies: [{ id: 1, code: 'CNY', name: '人民币' }],
    enums: {
      expense_funding_source: [
        { code: 'employee_personal', name: '员工个人垫付' },
        { code: 'corporate_paid', name: '企业直付' }
      ]
    },
    projects: [],
    policies: []
  }
}

const CLAIMS = {
  success: true,
  data: {
    items: [
      {
        id: 1, claim_no: 'EXP-202612-00001', title: '北京出差',
        status: 'draft', total_claimed_amount: 300,
        net_payable_amount: 300, created_at: '2026-12-18T10:00:00'
      }
    ],
    total: 1, page: 1, page_size: 20
  }
}

let wrapper

function findInput(testId) {
  const el = document.querySelector(`[data-testid="${testId}"]`)
  if (!el) return null
  return el.tagName === 'INPUT' ? el : el.querySelector('input')
}

function setInput(testId, value) {
  const input = findInput(testId)
  expect(input).toBeTruthy()
  input.value = value
  input.dispatchEvent(new Event('input'))
  return input
}

async function mountView() {
  wrapper = mount(ExpensesView, {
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
  mocks.listExpenseOptions.mockReset().mockResolvedValue(OPTIONS)
  mocks.listMyExpenses.mockReset().mockResolvedValue(CLAIMS)
  mocks.createMyExpense.mockReset().mockResolvedValue({ success: true, data: { id: 2 } })
  mocks.getMyExpense.mockReset().mockResolvedValue({ success: true, data: CLAIMS.data.items[0] })
  mocks.submitMyExpense.mockReset().mockResolvedValue({ success: true, data: { id: 1, status: 'ready_for_payment' } })
  mocks.bindMyExpenseReceipt.mockReset().mockResolvedValue({ success: true, data: {} })
  mocks.askExpenseAssistant.mockReset().mockResolvedValue({
    success: true, data: { read_only: true, answer: '你当前共有 1 张报销单，状态分布：draft=1。' }
  })
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
})

describe('ExpensesView', () => {
  it('首屏加载选项与本人报销列表', async () => {
    await mountView()
    expect(mocks.listExpenseOptions).toHaveBeenCalledTimes(1)
    expect(mocks.listMyExpenses).toHaveBeenCalledWith({})
    expect(wrapper.text()).toContain('EXP-202612-00001')
    expect(wrapper.text()).toContain('北京出差')
    expect(wrapper.text()).toContain('草稿')
  })

  it('列表加载失败时展示错误文案', async () => {
    mocks.listMyExpenses.mockResolvedValue({
      success: false, code: 'expense_claim_not_found', message: '报销单加载失败'
    })
    await mountView()
    expect(wrapper.text()).toContain('报销单加载失败')
  })

  it('草稿单提交调用 submitMyExpense 并刷新列表', async () => {
    await mountView()
    const btn = wrapper.find('[data-testid="btn-submit"]')
    expect(btn.exists()).toBe(true)
    await btn.trigger('click')
    await flushPromises()
    expect(mocks.submitMyExpense).toHaveBeenCalledWith(1)
    expect(mocks.listMyExpenses.mock.calls.length).toBeGreaterThanOrEqual(2)
  })

  it('新建报销弹出表单并在保存时调用 createMyExpense', async () => {
    await mountView()
    await wrapper.find('[data-testid="btn-new-claim"]').trigger('click')
    await flushPromises()
    const titleInput = findInput('claim-title')
    expect(titleInput).toBeTruthy()
    titleInput.value = '上海出差'
    titleInput.dispatchEvent(new Event('input'))
    const confirm = document.querySelector('[data-testid="btn-create-confirm"]')
    expect(confirm).toBeTruthy()
    confirm.click()
    await flushPromises()
    expect(mocks.createMyExpense).toHaveBeenCalledTimes(1)
    const payload = mocks.createMyExpense.mock.calls[0][0]
    expect(payload.title).toBe('上海出差')
    expect(payload.currency_id).toBe(1)
    expect(payload.lines[0].expense_category_id).toBe(4)
    expect(payload.lines[0].funding_source).toBe('employee_personal')
  })

  it('只读助手提问返回回答且不触发写接口', async () => {
    await mountView()
    setInput('assistant-input', '我有几张报销单？')
    await wrapper.find('[data-testid="assistant-ask"]').trigger('click')
    await flushPromises()
    expect(mocks.askExpenseAssistant).toHaveBeenCalledWith('我有几张报销单？')
    expect(wrapper.find('[data-testid="assistant-answer"]').text())
      .toContain('状态分布：draft=1')
    expect(mocks.createMyExpense).not.toHaveBeenCalled()
    expect(mocks.submitMyExpense).not.toHaveBeenCalled()
  })
})
