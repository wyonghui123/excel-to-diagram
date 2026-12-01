import { describe, expect, it } from 'vitest'
import {
  activeBasisOf,
  analyticsFilters,
  round6,
  toKpiRow,
  toTotalRow
} from '../supplierUninvoicedLedgerModel'

function baseFilters(overrides = {}) {
  return {
    orgId: 10,
    supplierAccountId: 8001,
    includeInactive: false,
    keyword: '',
    buckets: [],
    aging: [],
    dateRange: ['2026-11-01', '2026-11-30'],
    ...overrides
  }
}

describe('round6', () => {
  it('保留 6 位小数并归一非数值', () => {
    expect(round6(1.23456789)).toBe(1.234568)
    expect(round6('2.5')).toBe(2.5)
    expect(round6(null)).toBe(0)
    expect(round6(undefined)).toBe(0)
    expect(round6('abc')).toBe(0)
  })
})

describe('activeBasisOf', () => {
  const summary = [
    { supplier_account_id: 8002, active_basis: 'po' },
    { supplier_account_id: 8001, active_basis: 'receipt' }
  ]

  it('按供应商账户取当前口径', () => {
    expect(activeBasisOf(summary, 8001)).toBe('receipt')
    expect(activeBasisOf(summary, '8002')).toBe('po')
  })

  it('未匹配时回退首行，空集合返回空串', () => {
    expect(activeBasisOf(summary, 9999)).toBe('po')
    expect(activeBasisOf([], 8001)).toBe('')
  })
})

describe('analyticsFilters', () => {
  const summary = [{ supplier_account_id: 8001, active_basis: 'receipt' }]

  it('基础过滤：组织、供应商、日期与 as_of', () => {
    expect(analyticsFilters(baseFilters(), summary)).toEqual({
      org_id: 10,
      supplier_account_id: 8001,
      ledger_date: { gte: '2026-11-01', lte: '2026-11-30' },
      as_of: '2026-11-30',
      basis: 'receipt'
    })
  })

  it('桶 / 账龄用 in 语法，关键字 trim 后作为 search', () => {
    const result = analyticsFilters(
      baseFilters({ buckets: ['ordered_unreceived'], aging: ['90+'], keyword: '  PO-001  ' }),
      summary
    )
    expect(result.bucket).toEqual({ in: ['ordered_unreceived'] })
    expect(result.aging_bucket).toEqual({ in: ['90+'] })
    expect(result.search).toBe('PO-001')
  })

  it('include_inactive=true 时不下推 basis，且空筛选不带可选键', () => {
    const result = analyticsFilters(
      baseFilters({ includeInactive: true, keyword: '   ' }),
      summary
    )
    expect(result.basis).toBeUndefined()
    expect(result.bucket).toBeUndefined()
    expect(result.aging_bucket).toBeUndefined()
    expect(result.search).toBeUndefined()
  })
})

describe('toKpiRow', () => {
  it('映射 KPI 字段并归一数值', () => {
    const row = toKpiRow({
      supplier_account_id: 8001,
      currency_code: 'CNY',
      line_count: '3',
      open_amount: 160.0000001,
      accrual_open_amount: null,
      amount_missing_count: 1,
      draft_row_count: 0,
      aged_90_plus_count: 2,
      aged_90_plus_amount: 60
    })
    expect(row).toEqual({
      supplier_account_id: 8001,
      currency_code: 'CNY',
      open_line_count: 3,
      open_amount: 160,
      accrual_open_amount: 0,
      amount_missing_count: 1,
      draft_row_count: 0,
      aged_90_plus_count: 2,
      aged_90_plus_amount: 60
    })
  })
})

describe('toTotalRow', () => {
  it('映射合计字段并归一数值', () => {
    const row = toTotalRow({
      basis: 'po',
      bucket: 'ordered_unreceived',
      currency_code: 'CNY',
      line_count: 2,
      open_qty: 20.0000001,
      open_amount: '200',
      amount_missing_count: null
    })
    expect(row).toEqual({
      basis: 'po',
      bucket: 'ordered_unreceived',
      currency_code: 'CNY',
      row_count: 2,
      open_qty: 20,
      open_amount: 200,
      amount_missing_count: 0
    })
  })
})