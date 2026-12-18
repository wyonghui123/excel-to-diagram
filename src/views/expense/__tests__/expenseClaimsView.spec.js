/**
 * ExpenseClaimsView.spec.js — 费用报销管理（财务费控 P0 前端契约）
 * 覆盖: 队列筛选加载、详情/发现处理、审批、审计动作、付款导出/回执、汇总报表。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'

const mocks = vi.hoisted(() => ({
  listClaims: vi.fn(),
  getClaim: vi.fn(),
  approveClaim: vi.fn(),
  returnClaim: vi.fn(),
  rejectClaim: vi.fn(),
  auditClaimAction: vi.fn(),
  recheckClaim: vi.fn(),
  aiReviewClaim: vi.fn(),
  resolveFinding: vi.fn(),
  listPayments: vi.fn(),
  exportPayment: vi.fn(),
  exportPaymentBatch: vi.fn(),
  recordPaymentReceipt: vi.fn(),
  getReportsSummary: vi.fn()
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

import ExpenseClaimsView from '../ExpenseClaimsView.vue'

const CLAIMS = {
  success: true,
  data: {
    items: [
      {
        id: 10, claim_no: 'EXP-202612-00010', title: '北京出差',
        requester_employee_id: 21, status: 'pending_approval',
        total_claimed_amount: 800, total_approved_amount: 800,
        net_payable_amount: 800, audit_required: 1,
        lines: [{ id: 100, line_no: 1, description: '机票', approved_amount: 800 }]
      },
      {
        id: 11, claim_no: 'EXP-202612-00011', title: '办公用品',
        requester_employee_id: 21, status: 'audit_pending',
        total_claimed_amount: 500, total_approved_amount: 500,
        net_payable_amount: 500, audit_required: 1,
        lines: [{ id: 200, line_no: 1, description: '设备', approved_amount: 500 }]
      }
    ],
    total: 2, page: 1, page_size: 20
  }
}

const DETAIL = {
  success: true,
  data: {
    id: 10, claim_no: 'EXP-202612-00010', title: '北京出差',
    status: 'pending_approval', total_claimed_amount: 800,
    total_approved_amount: 800, total_short_paid_amount: 0,
    net_payable_amount: 800,
    policy_snapshot: '{"rule_version":"expense-policy-snapshot/abc"}',
    lines: [{ id: 100, line_no: 1, description: '机票', approved_amount: 800 }],
    findings: [{
      id: 501, finding_type: 'policy_limit', severity: 'warn',
      status: 'open', message: '超出单笔限额'
    }],
    payments: []
  }
}

const PAYMENTS = {
  success: true,
  data: {
    items: [
      {
        id: 50, payment_no: 'PAY-202612-00001', claim_id: 10,
        payee_type: 'employee', payment_amount: 800, status: 'pending'
      },
      {
        id: 51, payment_no: 'PAY-202612-00002', claim_id: 10,
        payee_type: 'employee', payment_amount: 200, status: 'exported',
        export_batch_no: 'PAYEXP-20261218-1'
      }
    ],
    total: 2, page: 1, page_size: 20
  }
}

let wrapper

function findInput(testId) {
  const el = document.querySelector(`[data-testid="${testId}"]`)
  if (!el) return null
  return el.tagName === 'INPUT' ? el : el.querySelector('input')
}

async function mountView(props = {}) {
  wrapper = mount(ExpenseClaimsView, {
    props,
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
  mocks.listClaims.mockReset().mockResolvedValue(CLAIMS)
  mocks.getClaim.mockReset().mockResolvedValue(DETAIL)
  mocks.approveClaim.mockReset().mockResolvedValue({ success: true, data: { status: 'audit_pending' } })
  mocks.returnClaim.mockReset().mockResolvedValue({ success: true, data: { status: 'returned' } })
  mocks.rejectClaim.mockReset().mockResolvedValue({ success: true, data: { status: 'rejected' } })
  mocks.auditClaimAction.mockReset().mockResolvedValue({ success: true, data: { status: 'ready_for_payment' } })
  mocks.recheckClaim.mockReset().mockResolvedValue({ success: true, data: {} })
  mocks.aiReviewClaim.mockReset().mockResolvedValue({ success: true, data: { ai_suggestions: [] } })
  mocks.resolveFinding.mockReset().mockResolvedValue({ success: true, data: { status: 'waived' } })
  mocks.listPayments.mockReset().mockResolvedValue(PAYMENTS)
  mocks.exportPayment.mockReset().mockResolvedValue({ success: true, data: { count: 1, batch_no: 'PAYEXP-20261218-2' } })
  mocks.exportPaymentBatch.mockReset().mockResolvedValue({ success: true, data: { count: 1 } })
  mocks.recordPaymentReceipt.mockReset().mockResolvedValue({
    success: true, data: { status: 'paid' }
  })
  mocks.getReportsSummary.mockReset().mockResolvedValue({
    success: true,
    data: {
      by_status: [{ status: 'paid', claim_count: 1, claimed_amount: 500, approved_amount: 500 }],
      by_category: [{ category_name: '办公用品', line_count: 1, claimed_amount: 500, approved_amount: 500 }]
    }
  })
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
})

describe('ExpenseClaimsView', () => {
  it('加载报销队列并支持状态筛选', async () => {
    await mountView()
    expect(mocks.listClaims).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('EXP-202612-00010')
    expect(wrapper.text()).toContain('待审批')
    expect(wrapper.text()).toContain('待审计')
  })

  it('队列加载失败展示错误提示', async () => {
    mocks.listClaims.mockResolvedValue({
      success: false, code: 'expense_permission_denied', message: '无权查看报销队列'
    })
    await mountView()
    expect(wrapper.text()).toContain('无权查看报销队列')
  })

  it('审批通过调用 approveClaim 并刷新队列', async () => {
    await mountView()
    await wrapper.find('[data-testid="btn-approve"]').trigger('click')
    await flushPromises()
    expect(mocks.approveClaim).toHaveBeenCalledWith(10, { comment: '同意' })
    expect(mocks.listClaims.mock.calls.length).toBeGreaterThanOrEqual(2)
  })

  it('详情展示快照与发现，并可豁免警告级发现', async () => {
    await mountView()
    await wrapper.find('[data-testid="btn-detail"]').trigger('click')
    await flushPromises()
    await nextTick()
    expect(mocks.getClaim).toHaveBeenCalledWith(10)
    expect(document.body.textContent).toContain('policy_limit')
    expect(document.body.textContent).toContain('expense-policy-snapshot/abc')
    const waiveBtn = document.querySelector('[data-testid="btn-resolve-waive"]')
    expect(waiveBtn).toBeTruthy()
    waiveBtn.click()
    await flushPromises()
    expect(mocks.resolveFinding).toHaveBeenCalledWith(501, {
      action: 'waive', reason: '人工豁免'
    })
  })

  it('审计弹窗提交审计动作', async () => {
    await mountView()
    await wrapper.find('[data-testid="btn-audit"]').trigger('click')
    await nextTick()
    const confirm = document.querySelector('[data-testid="btn-audit-confirm"]')
    expect(confirm).toBeTruthy()
    confirm.click()
    await flushPromises()
    expect(mocks.auditClaimAction).toHaveBeenCalledWith(11, {
      action: 'approve', reason: ''
    })
  })

  it('付款指令页签：导出待付款与登记回执', async () => {
    await mountView({ initialTab: 'payments' })
    expect(mocks.listPayments).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('PAY-202612-00001')
    await wrapper.find('[data-testid="btn-export"]').trigger('click')
    await flushPromises()
    expect(mocks.exportPayment).toHaveBeenCalledWith(50, {})

    await wrapper.find('[data-testid="btn-receipt"]').trigger('click')
    await nextTick()
    await flushPromises()
    await nextTick()
    const refInput = findInput('receipt-reference')
    expect(refInput).toBeTruthy()
    refInput.value = 'BANK-7788'
    refInput.dispatchEvent(new Event('input'))
    const confirm = document.querySelector('[data-testid="btn-receipt-confirm"]')
    confirm.click()
    await flushPromises()
    expect(mocks.recordPaymentReceipt).toHaveBeenCalledWith(51, {
      status: 'paid', payment_reference: 'BANK-7788'
    })
  })

  it('汇总报表页签展示按状态与按类别汇总', async () => {
    await mountView({ initialTab: 'reports' })
    expect(mocks.getReportsSummary).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('按状态汇总')
    expect(wrapper.text()).toContain('办公用品')
    expect(wrapper.text()).toContain('paid')
  })
})
