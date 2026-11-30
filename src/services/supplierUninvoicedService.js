/**
 * 供应商待开票台账（只读派生视图）
 *
 * 后端: meta/api/supplier_uninvoiced_api.py
 *   GET /api/supplier_uninvoiced/list
 *   GET /api/supplier_uninvoiced/export
 *   GET /api/supplier_uninvoiced/mode-drift
 *
 * 开票动作（M2）走通用动作端点:
 *   POST /api/v2/action/supplier_uninvoiced.generate_invoice
 *   参数: source_object / source_line_id / qty / unit_price / invoice_date /
 *         supplier_invoice_no / dry_run
 *   由页面对话框通过 useBoAction().call 调用，本文件不重复封装。
 *
 * 视图 v_supplier_uninvoiced_line 为唯一算术真源；前端不做任何余量/金额推导。
 */
import { apiRoot } from '@/utils/httpClient'

const BASE = '/api/supplier_uninvoiced'

/**
 * @param {object} params
 *   org_id(必填) | supplier_account_id | supplier_party_id | date_from | date_to(必填)
 *   basis[] | bucket[] | item_id | min_open_qty | max_open_qty | keyword
 *   as_of(基准日，默认 date_to，不得早于 date_to) | aging[] | aging_edges[]（诊断覆盖）
 *   page | page_size | include_inactive
 * @returns {Promise<{success:boolean, data?:{
 *   items:Array, total:number, page:number, page_size:number,
 *   totals:Array, mode_summary:Array, as_of:string, generated_at:string,
 *   metrics:Array<{supplier_account_id,currency_code,open_line_count,open_qty,
 *     open_amount,amount_missing_count,accrual_open_amount,draft_row_count,
 *     aged_90_plus_count,aged_90_plus_amount}>,
 *   dicts:{bucket:Object,aging:Object}
 * }, message?:string}>}
 *   账龄标签唯一来源为 data.dicts.aging，页面不自行推导。
 */
export function listSupplierUninvoicedLines(params = {}) {
  return apiRoot.get(`${BASE}/list`, { params })
}

/** 匹配模式漂移探查（同一行同时被 billing / ap_match 消耗） */
export function fetchSupplierUninvoicedModeDrift(params = {}) {
  return apiRoot.get(`${BASE}/mode-drift`, { params })
}

/**
 * 导出当前筛选条件下的全量台账（CSV，UTF-8 BOM）。
 * 参数与 list 相同（忽略 page/page_size，后端分页循环取全量）。
 * @returns {Promise<{success:boolean, data?:Blob, message?:string}>}
 */
export function exportSupplierUninvoicedLines(params = {}) {
  return apiRoot.get(`${BASE}/export`, { params, responseType: 'blob' })
}