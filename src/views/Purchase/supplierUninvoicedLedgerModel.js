/**
 * supplierUninvoicedLedgerModel — 台账页 KPI / 合计映射与分析过滤的纯函数
 *
 * 背景
 *   台账页 KPI 与合计改由分析接口（/stats/olap/supplier_uninvoiced_open_line）
 *   聚合后，字段拼写与过滤下推只在本文件出现一次；页面组件只负责取数与渲染。
 *   纯函数便于 Vitest 直接覆盖后端对账覆盖不到的字段拼写（M4-T3）。
 *
 * 契约
 *   · analyticsFilters 输出分析接口过滤文法：标量 = eq，对象 = { op: value }；
 *   · include_inactive=false 时以 summary 里该供应商的 active_basis 下推 basis，
 *     与 /list 明细保持同口径；
 *   · toKpiRow / toTotalRow 只做字段改名与数值归一（不重算业务口径）。
 */

/** 统一保留 6 位小数，非数值归零（与后端 round6 口径一致）。 */
export function round6(value) {
  const num = Number(value)
  if (!Number.isFinite(num)) return 0
  return Math.round(num * 1e6) / 1e6
}

/** include_inactive=false 时，后端只保留供应商当前口径行（MODE_BASIS 映射）。 */
export function activeBasisOf(summary = [], supplierAccountId = null) {
  const accountId = String(supplierAccountId ?? '')
  const entry = summary.find(
    (item) => String(item.supplier_account_id ?? '') === accountId
  ) || summary[0]
  return entry?.active_basis || ''
}

/** 台账筛选 → 分析接口过滤文法（Spec §6.2）。 */
export function analyticsFilters(filters, summary = []) {
  const buckets = filters.buckets || []
  const aging = filters.aging || []
  const dateRange = filters.dateRange || []
  const result = {
    org_id: filters.orgId,
    supplier_account_id: filters.supplierAccountId,
    ledger_date: { gte: dateRange[0], lte: dateRange[1] },
    as_of: dateRange[1]
  }
  if (buckets.length) result.bucket = { in: [...buckets] }
  if (aging.length) result.aging_bucket = { in: [...aging] }
  const keyword = String(filters.keyword ?? '').trim()
  if (keyword) result.search = keyword
  const basis = filters.includeInactive
    ? ''
    : activeBasisOf(summary, filters.supplierAccountId)
  if (basis) result.basis = basis
  return result
}

/** OLAP KPI 行 → 页面 KPI 卡片字段。 */
export function toKpiRow(row) {
  return {
    supplier_account_id: row.supplier_account_id,
    currency_code: row.currency_code,
    open_line_count: Number(row.line_count || 0),
    open_amount: round6(row.open_amount),
    accrual_open_amount: round6(row.accrual_open_amount),
    amount_missing_count: Number(row.amount_missing_count || 0),
    draft_row_count: Number(row.draft_row_count || 0),
    aged_90_plus_count: Number(row.aged_90_plus_count || 0),
    aged_90_plus_amount: round6(row.aged_90_plus_amount)
  }
}

/** OLAP 分组行 → 页面合计块字段。 */
export function toTotalRow(row) {
  return {
    basis: row.basis,
    bucket: row.bucket,
    currency_code: row.currency_code,
    row_count: Number(row.line_count || 0),
    open_qty: round6(row.open_qty),
    open_amount: round6(row.open_amount),
    amount_missing_count: Number(row.amount_missing_count || 0)
  }
}