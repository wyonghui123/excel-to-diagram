# -*- coding: utf-8 -*-
"""客户信用实时敞口服务（P0）—— 单据事实源 + 单一 SQL/CTE 派生（不做总账）。

公开入口:
  CustomerCreditExposureService(ds).compute_exposure(
      customer_account_id, sales_org_id, as_of_date, overrides=None, ...)

口径（唯一公式，详见 spec §3.2）:
  · 订单未开票敞口 = 正向标准订单(submitted/confirmed 且 approval_status<>rejected)
      含税 gross_amount − 可解析到该订单的正向标准已过账发票行 gross_amount（按订单向 0 收敛）；
    退货单/贷项凭证/借项/红字/手工发票均不冲减订单。
  · 发票未核销敞口 = posted 且 document_category in (invoice,credit_memo,debit_memo)
      且 reversal_of_invoice_id IS NULL 的期次 open/partial 的带符号 remaining
      （amount − amount_applied，不取 abs；无期次时按带符号 gross_amount 兜底并告警）。
  · 逾期 = direction=+1 且 remaining>0 的期次，按 due_date 与 as_of_date 计算。
  · 所有金额按 currency_rates 折算到信用币种（4 位小数，HALF_UP）；缺汇率 fail-closed。
  · 动作投影（overrides）:
      {'kind': 'order', 'order_id': .., 'action': 'submit'|'confirm'}
      {'kind': 'invoice', 'invoice_id': .., 'action': 'post'}
    同一 SQL 同时产出 current（动作前）与 projected（动作后）两套读数。
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition
from meta.services.customer_credit.common import (
    CustomerCreditError,
    jsonable,
    parse_date_text,
    q4,
    q4_str,
    table_exists,
    to_dec,
)
from meta.services.customer_credit.profile_service import ProfileService
from meta.services.customer_credit.settings import (
    CreditSettings,
    load_settings,
    resolve_as_of_date,
)

ZERO = Decimal('0')


class _SqlParams:
    """顺序收集占位符参数，避免重复片段顺序错位。"""

    def __init__(self) -> None:
        self.values: List[Any] = []

    def bind(self, value: Any) -> str:
        self.values.append(value)
        return '?'

    def extend(self, values: List[Any]) -> str:
        marks = []
        for v in values:
            marks.append('?')
            self.values.append(v)
        return ', '.join(marks)

    def absorb(self, values: Any) -> None:
        """吸收已在 SQL 片段中带 '?' 占位符的参数（保持顺序）。"""
        self.values.extend(list(values or []))


@dataclass
class ExposureContext:
    customer_account_id: int
    sales_org_id: Optional[int]
    as_of_date: str
    credit_currency_id: int
    rate_type: str
    profile: Optional[Dict[str, Any]]
    profile_scope: str
    effective_limit_base: Optional[Decimal]


class CustomerCreditExposureService:
    def __init__(self, ds):
        self.ds = ds

    # ------------------------------------------------------------------ 公开入口
    def compute_exposure(self, customer_account_id: Any, sales_org_id: Any,
                         as_of_date: Any = None,
                         overrides: Optional[Dict[str, Any]] = None,
                         *, profile: Optional[Dict[str, Any]] = None,
                         profile_scope: Optional[str] = None,
                         settings: Optional[CreditSettings] = None,
                         raise_on_missing_rate: bool = True
                         ) -> Dict[str, Any]:
        settings = settings or load_settings(self.ds)
        as_of = resolve_as_of_date(as_of_date, settings)

        resolution = None
        if profile is None:
            resolution = ProfileService(self.ds).resolve_profile(
                customer_account_id, sales_org_id)
            profile = resolution['profile']
            profile_scope = resolution['scope']
        elif profile_scope is None:
            profile_scope = 'SALES_ORG' if profile.get('sales_org_id') else 'GLOBAL'

        cid = int(customer_account_id)
        sid = int(sales_org_id) if sales_org_id not in (None, '') else None
        credit_currency_id = int(profile['credit_currency_id']) if profile \
            else self._fallback_currency_id(cid, sid)

        context = ExposureContext(
            customer_account_id=cid,
            sales_org_id=sid,
            as_of_date=as_of,
            credit_currency_id=credit_currency_id,
            rate_type=settings.rate_type,
            profile=profile,
            profile_scope=profile_scope or 'NONE',
            effective_limit_base=ProfileService.effective_limit(profile),
        )

        ov = overrides or {}
        proj_order_id = None
        proj_invoice_id = None
        kind = ov.get('kind')
        if kind == 'order' or ov.get('action') in ('submit', 'confirm'):
            raw = ov.get('order_id', ov.get('doc_id'))
            if raw not in (None, ''):
                proj_order_id = int(raw)
        elif kind == 'invoice' or ov.get('action') == 'post':
            raw = ov.get('invoice_id', ov.get('doc_id'))
            if raw not in (None, ''):
                proj_invoice_id = int(raw)

        sql, params = self._build_sql(
            cid=cid, sid=sid, as_of=as_of,
            credit_currency_id=credit_currency_id, rate_type=settings.rate_type,
            proj_order_id=proj_order_id, proj_invoice_id=proj_invoice_id,
            doc_info=ov.get('doc_info'))
        rows = self.ds.query(sql, tuple(params))
        result = self._reduce(context, rows, proj_order_id=proj_order_id,
                              proj_invoice_id=proj_invoice_id)

        if result['rate_missing'] and raise_on_missing_rate:
            raise CustomerCreditError(
                'CREDIT_CURRENCY_RATE_MISSING',
                '缺少折算到信用币种 %s 的有效汇率（rate_type=%s, as_of=%s）'
                % (credit_currency_id, settings.rate_type, as_of),
                {'missing_rates': result['missing_rates'],
                 'as_of_date': as_of,
                 'credit_currency_id': credit_currency_id,
                 'rate_type': settings.rate_type})
        return result

    def explain_exposure(self, customer_account_id: Any, sales_org_id: Any = None,
                         as_of_date: Any = None,
                         overrides: Optional[Dict[str, Any]] = None, *,
                         settings: Optional[CreditSettings] = None,
                         raise_on_missing_rate: bool = True
                         ) -> Dict[str, Any]:
        """FR-003：返回敞口分项明细（订单 / 期次逐条最小字段集）。"""
        result = self.compute_exposure(
            customer_account_id, sales_org_id, as_of_date, overrides,
            settings=settings, raise_on_missing_rate=raise_on_missing_rate)
        return {
            'customer_account_id': result['customer_account_id'],
            'sales_org_id': result['sales_org_id'],
            'as_of_date': result['as_of_date'],
            'credit_currency_id': result['credit_currency_id'],
            'rate_type': result['rate_type'],
            'profile_id': result['profile_id'],
            'profile_scope': result['profile_scope'],
            'profile': result['profile'],
            'effective_limit_base': result['effective_limit_base'],
            'order_exposure_base': result['order_exposure_base'],
            'invoice_exposure_base': result['invoice_exposure_base'],
            'manual_exposure_base': result['manual_exposure_base'],
            'total_exposure_base': result['total_exposure_base'],
            'current_order_exposure_base': result['current_order_exposure_base'],
            'current_invoice_exposure_base': result['current_invoice_exposure_base'],
            'current_total_exposure_base': result['current_total_exposure_base'],
            'projected_exposure_base': result['projected_exposure_base'],
            'available_credit_base': result['available_credit_base'],
            'current_available_credit_base': result['current_available_credit_base'],
            'overdue': result['overdue'],
            'orders': result['orders'],
            'invoices': result['invoices'],
            'warnings': result['warnings'],
            'rate_snapshots': result['rate_snapshots'],
            'missing_rates': result['missing_rates'],
            'rate_missing': result['rate_missing'],
            'projected': result['projected'],
        }

    # ------------------------------------------------------------------ SQL
    def _fallback_currency_id(self, customer_account_id: int,
                              sales_org_id: Optional[int]) -> int:
        """无档案时信用币种兜底：客户销售组织币种 → 平台首个币种 → 1。"""
        try:
            if table_exists(self.ds, 'customer_sales_orgs'):
                if sales_org_id is not None:
                    sql, params = apply_tenant_scope(
                        'SELECT currency_id FROM customer_sales_orgs '
                        'WHERE customer_account_id = ? AND sales_org_id = ? '
                        'AND currency_id IS NOT NULL ORDER BY id LIMIT 1',
                        [customer_account_id, sales_org_id],
                        'customer_sales_orgs', data_source=self.ds)
                    rows = self.ds.query(sql, tuple(params))
                    if rows:
                        return int(rows[0]['currency_id'])
                sql, params = apply_tenant_scope(
                    'SELECT currency_id FROM customer_sales_orgs '
                    'WHERE customer_account_id = ? AND currency_id IS NOT NULL '
                    'ORDER BY id LIMIT 1',
                    [customer_account_id], 'customer_sales_orgs',
                    data_source=self.ds)
                rows = self.ds.query(sql, tuple(params))
                if rows:
                    return int(rows[0]['currency_id'])
        except Exception:  # noqa: BLE001
            pass
        try:
            if table_exists(self.ds, 'currencies'):
                sql, params = apply_tenant_scope(
                    'SELECT id FROM currencies ORDER BY id LIMIT 1',
                    [], 'currencies', data_source=self.ds)
                rows = self.ds.query(sql, tuple(params))
                if rows:
                    return int(rows[0]['id'])
        except Exception:  # noqa: BLE001
            pass
        return 1

    def _build_sql(self, *, cid: int, sid: Optional[int], as_of: str,
                   credit_currency_id: int, rate_type: str,
                   proj_order_id: Optional[int],
                   proj_invoice_id: Optional[int],
                   doc_info: Optional[Dict[str, Any]]
                   ) -> Tuple[str, List[Any]]:
        p = _SqlParams()
        as_of_upper = as_of + ' 23:59:59'

        # 各租户表谓词（旧库/最小夹具缺 tenant_id 列时 tenant_condition 返回空）
        ol_clause, ol_params = tenant_condition(
            'sales_order_lines', self.ds, column_prefix='ol.')
        ss_clause, ss_params = tenant_condition(
            'sales_order_schedules', self.ds, column_prefix='ss.')
        ol2_clause, ol2_params = tenant_condition(
            'sales_order_lines', self.ds, column_prefix='ol2.')
        ol3_clause, ol3_params = tenant_condition(
            'sales_order_lines', self.ds, column_prefix='ol3.')
        sl_clause, sl_params = tenant_condition(
            'shipment_lines', self.ds, column_prefix='sl.')
        ss2_clause, ss2_params = tenant_condition(
            'sales_order_schedules', self.ds, column_prefix='ss2.')
        il_clause, il_params = tenant_condition(
            'customer_invoice_lines', self.ds, column_prefix='il.')
        i_clause, i_params = tenant_condition(
            'customer_invoices', self.ds, column_prefix='i.')

        def _and(clause):
            return (' AND ' + clause) if clause else ''

        def _pre(clause):
            return (clause + ' AND ') if clause else ''

        ol_and = _and(ol_clause)
        ss_and = _and(ss_clause)
        ol2_and = _and(ol2_clause)
        ol3_and = _and(ol3_clause)
        sl_and = _and(sl_clause)
        ss2_and = _and(ss2_clause)
        il_pre = _pre(il_clause)
        i_pre = _pre(i_clause)

        # resolved_lines: 正向标准已过账发票行（含投影发票）→ 解析到订单
        p.absorb(ol_params)
        p.absorb(ss_params)
        p.absorb(ol2_params)
        p.absorb(ol3_params)
        p.absorb(sl_params)
        p.absorb(ss2_params)
        p.absorb(il_params)
        p.absorb(i_params)
        rl_cid = p.bind(cid)
        rl_sid_null = p.bind(sid)
        rl_sid_eq = p.bind(sid)
        rl_proj_inv = p.bind(proj_invoice_id)
        resolved_lines = """
resolved_lines AS (
    SELECT il.id AS line_id,
           i.id AS invoice_id,
           i.currency_id AS currency_id,
           i.status AS invoice_status,
           il.gross_amount AS line_gross,
           il.source_doc_type AS source_doc_type,
           CASE
             WHEN il.order_line_id IS NOT NULL THEN
               (SELECT ol.order_id FROM sales_order_lines ol
                 WHERE ol.id = il.order_line_id%s)
             WHEN il.schedule_id IS NOT NULL
                  AND il.source_doc_type IN ('billing_schedule', 'service_confirmation') THEN
               (SELECT ss.order_id FROM sales_order_schedules ss
                 WHERE ss.id = il.schedule_id%s)
             WHEN il.source_doc_type = 'sales_order' THEN
               COALESCE((SELECT ol2.order_id FROM sales_order_lines ol2
                          WHERE ol2.id = il.source_line_id%s), il.source_doc_id)
             WHEN il.source_doc_type = 'shipment' THEN
               (SELECT ol3.order_id FROM shipment_lines sl
                 JOIN sales_order_lines ol3 ON ol3.id = sl.order_line_id%s
                 WHERE sl.id = COALESCE(il.shipment_line_id, il.source_line_id)%s)
             WHEN il.source_doc_type IN ('billing_schedule', 'service_confirmation') THEN
               COALESCE(il.source_doc_id,
                        (SELECT ss2.order_id FROM sales_order_schedules ss2
                          WHERE ss2.id = il.schedule_id%s))
             ELSE NULL
           END AS order_id
      FROM customer_invoice_lines il
      JOIN customer_invoices i ON i.id = il.invoice_id
     WHERE %s%s i.customer_account_id = %s
       AND (%s IS NULL OR i.sales_org_id = %s)
       AND i.document_category = 'invoice'
       AND i.direction = 1
       AND i.reversal_of_invoice_id IS NULL
       AND (i.status = 'posted'
            OR (i.id = %s AND i.status NOT IN ('posted', 'cancelled', 'reversed')))
)""" % (ol_and, ss_and, ol2_and, ol3_and, sl_and, ss2_and,
         il_pre, i_pre, rl_cid, rl_sid_null, rl_sid_eq, rl_proj_inv)

        # orders facts
        o_line_clause, o_line_params = tenant_condition(
            'sales_order_lines', self.ds, column_prefix='ol.')
        o_clause, o_params = tenant_condition(
            'sales_orders', self.ds, column_prefix='o.')
        o_line_and = _and(o_line_clause)
        o_pre = _pre(o_clause)
        p.absorb(o_line_params)
        p.absorb(o_params)
        o_cid = p.bind(cid)
        o_sid_null = p.bind(sid)
        o_sid_eq = p.bind(sid)
        o_proj = p.bind(proj_order_id)
        orders_fact = """
SELECT 'order' AS kind, o.id AS doc_id, o.id AS parent_id,
       o.order_no AS doc_no, NULL AS schedule_id, NULL AS due_date,
       1 AS direction, o.document_category AS document_category,
       o.status AS doc_status, o.currency_id AS currency_id,
       COALESCE(o.gross_amount,
                (SELECT COALESCE(SUM(ol.gross_amount), 0)
                   FROM sales_order_lines ol WHERE ol.order_id = o.id%s),
                0) AS amount,
       CASE WHEN o.status IN ('submitted', 'confirmed')
                 AND COALESCE(o.approval_status, '') <> 'rejected'
            THEN 1 ELSE 0 END AS in_current,
       1 AS in_projected,
       'order' AS source, '' AS source_doc_type
  FROM sales_orders o
 WHERE %s o.customer_account_id = %s
   AND (%s IS NULL OR o.sales_org_id = %s)
   AND o.document_category = 'standard'
   AND ((o.status IN ('submitted', 'confirmed')
         AND COALESCE(o.approval_status, '') <> 'rejected')
        OR o.id = %s)""" % (o_line_and, o_pre, o_cid, o_sid_null, o_sid_eq, o_proj)

        inv_line_fact = """
SELECT 'inv_line' AS kind, rl.order_id AS doc_id, rl.invoice_id AS parent_id,
       '' AS doc_no, rl.line_id AS schedule_id, NULL AS due_date,
       1 AS direction, '' AS document_category, rl.invoice_status AS doc_status,
       rl.currency_id AS currency_id, rl.line_gross AS amount,
       CASE WHEN rl.invoice_status = 'posted' THEN 1 ELSE 0 END AS in_current,
       1 AS in_projected, 'inv_line' AS source,
       COALESCE(rl.source_doc_type, '') AS source_doc_type
  FROM resolved_lines rl"""

        inv_i_clause, inv_i_params = tenant_condition(
            'customer_invoices', self.ds, column_prefix='i.')
        inv_s_clause, inv_s_params = tenant_condition(
            'customer_invoice_schedules', self.ds, column_prefix='s.')
        inv_i_pre = _pre(inv_i_clause)
        inv_s_pre = _pre(inv_s_clause)

        p.absorb(inv_i_params)
        p.absorb(inv_s_params)
        a_sched = p.bind(cid)
        b_sched = p.bind(sid)
        c_sched = p.bind(sid)
        actual_sched = """
SELECT 'invoice' AS kind, i.id AS doc_id, i.id AS parent_id,
       i.invoice_no AS doc_no, s.id AS schedule_id, s.due_date AS due_date,
       i.direction AS direction, i.document_category AS document_category,
       i.status AS doc_status, i.currency_id AS currency_id,
       (COALESCE(s.amount, 0) - COALESCE(s.amount_applied, 0)) AS amount,
       1 AS in_current, 1 AS in_projected, 'schedule' AS source,
       '' AS source_doc_type
  FROM customer_invoices i
  JOIN customer_invoice_schedules s ON s.invoice_id = i.id
 WHERE %s%s i.customer_account_id = %s
   AND (%s IS NULL OR i.sales_org_id = %s)
   AND i.status = 'posted'
   AND i.document_category IN ('invoice', 'credit_memo', 'debit_memo')
   AND i.reversal_of_invoice_id IS NULL
   AND s.status IN ('open', 'partial')
   AND (COALESCE(s.amount, 0) - COALESCE(s.amount_applied, 0)) <> 0""" % (
            inv_i_pre, inv_s_pre, a_sched, b_sched, c_sched)

        p.absorb(inv_i_params)
        a_fb = p.bind(cid)
        b_fb = p.bind(sid)
        c_fb = p.bind(sid)
        actual_fallback = """
SELECT 'invoice' AS kind, i.id AS doc_id, i.id AS parent_id,
       i.invoice_no AS doc_no, NULL AS schedule_id, NULL AS due_date,
       i.direction AS direction, i.document_category AS document_category,
       i.status AS doc_status, i.currency_id AS currency_id,
       COALESCE(i.gross_amount, 0) AS amount,
       1 AS in_current, 1 AS in_projected, 'fallback' AS source,
       '' AS source_doc_type
  FROM customer_invoices i
 WHERE %s i.customer_account_id = %s
   AND (%s IS NULL OR i.sales_org_id = %s)
   AND i.status = 'posted'
   AND i.document_category IN ('invoice', 'credit_memo', 'debit_memo')
   AND i.reversal_of_invoice_id IS NULL
   AND NOT EXISTS (SELECT 1 FROM customer_invoice_schedules s2 WHERE s2.invoice_id = i.id)""" % (
            inv_i_pre, a_fb, b_fb, c_fb)

        p.absorb(inv_i_params)
        p.absorb(inv_s_params)
        a_ps = p.bind(cid)
        b_ps = p.bind(sid)
        c_ps = p.bind(sid)
        p_proj_id = p.bind(proj_invoice_id)
        proj_sched = """
SELECT 'invoice' AS kind, i.id AS doc_id, i.id AS parent_id,
       i.invoice_no AS doc_no, s.id AS schedule_id, s.due_date AS due_date,
       i.direction AS direction, i.document_category AS document_category,
       i.status AS doc_status, i.currency_id AS currency_id,
       (COALESCE(s.amount, 0) - COALESCE(s.amount_applied, 0)) AS amount,
       0 AS in_current, 1 AS in_projected, 'schedule' AS source,
       '' AS source_doc_type
  FROM customer_invoices i
  JOIN customer_invoice_schedules s ON s.invoice_id = i.id
 WHERE %s%s i.customer_account_id = %s
   AND (%s IS NULL OR i.sales_org_id = %s)
   AND i.id = %s AND i.status NOT IN ('posted', 'cancelled', 'reversed')
   AND i.document_category IN ('invoice', 'credit_memo', 'debit_memo')
   AND i.reversal_of_invoice_id IS NULL
   AND (COALESCE(s.amount, 0) - COALESCE(s.amount_applied, 0)) <> 0""" % (
            inv_i_pre, inv_s_pre, a_ps, b_ps, c_ps, p_proj_id)

        p.absorb(inv_i_params)
        a_pf = p.bind(cid)
        b_pf = p.bind(sid)
        c_pf = p.bind(sid)
        p_proj_id2 = p.bind(proj_invoice_id)
        proj_fallback = """
SELECT 'invoice' AS kind, i.id AS doc_id, i.id AS parent_id,
       i.invoice_no AS doc_no, NULL AS schedule_id, NULL AS due_date,
       i.direction AS direction, i.document_category AS document_category,
       i.status AS doc_status, i.currency_id AS currency_id,
       COALESCE(i.gross_amount, 0) AS amount,
       0 AS in_current, 1 AS in_projected, 'fallback' AS source,
       '' AS source_doc_type
  FROM customer_invoices i
 WHERE %s i.customer_account_id = %s
   AND (%s IS NULL OR i.sales_org_id = %s)
   AND i.id = %s AND i.status NOT IN ('posted', 'cancelled', 'reversed')
   AND i.document_category IN ('invoice', 'credit_memo', 'debit_memo')
   AND i.reversal_of_invoice_id IS NULL
   AND NOT EXISTS (SELECT 1 FROM customer_invoice_schedules s2 WHERE s2.invoice_id = i.id)""" % (
            inv_i_pre, a_pf, b_pf, c_pf, p_proj_id2)

        parts = [orders_fact, inv_line_fact, actual_sched, actual_fallback,
                 proj_sched, proj_fallback]

        if doc_info:
            d_kind = p.bind(str(doc_info.get('doc_type') or ''))
            d_id = p.bind(doc_info.get('id'))
            d_cur = p.bind(doc_info.get('currency_id'))
            d_amt = p.bind(doc_info.get('gross_amount') or 0)
            parts.append("""
SELECT 'doc' AS kind, %s AS doc_id, %s AS parent_id,
       '' AS doc_no, NULL AS schedule_id, NULL AS due_date,
       1 AS direction, '' AS document_category, '' AS doc_status,
       %s AS currency_id, %s AS amount,
       0 AS in_current, 0 AS in_projected, 'doc' AS source,
       '' AS source_doc_type""" % (d_id, d_kind, d_cur, d_amt))

        facts_sql = '\nUNION ALL\n'.join(parts)

        # 汇率子查询（直接 + 反向）
        cr1_clause, cr1_params = tenant_condition(
            'currency_rates', self.ds, column_prefix='cr.')
        cr2_clause, cr2_params = tenant_condition(
            'currency_rates', self.ds, column_prefix='cr.')
        cr1_and = _and(cr1_clause)
        cr2_and = _and(cr2_clause)
        f_dc = p.bind(credit_currency_id)
        f_rt = p.bind(rate_type)
        f_asof = p.bind(as_of_upper)
        p.absorb(cr1_params)
        f_cc = p.bind(credit_currency_id)
        f_rt2 = p.bind(rate_type)
        f_asof2 = p.bind(as_of_upper)
        p.absorb(cr2_params)

        sql = "WITH %s,\nfacts AS (\n%s\n)\nSELECT f.kind, f.doc_id, f.parent_id, f.doc_no,\n       f.schedule_id, f.due_date, f.direction, f.document_category,\n       f.doc_status, f.currency_id, f.amount, f.in_current, f.in_projected,\n       f.source, f.source_doc_type,\n       (SELECT cr.rate FROM currency_rates cr\n         WHERE cr.currency_id = f.currency_id\n           AND cr.to_currency_id = %s\n           AND cr.rate_type = %s\n           AND cr.valid_from <= %s%s\n         ORDER BY cr.valid_from DESC, cr.id DESC LIMIT 1) AS direct_rate,\n       (SELECT cr.rate FROM currency_rates cr\n         WHERE cr.currency_id = %s\n           AND cr.to_currency_id = f.currency_id\n           AND cr.rate_type = %s\n           AND cr.valid_from <= %s%s\n         ORDER BY cr.valid_from DESC, cr.id DESC LIMIT 1) AS reverse_rate\n  FROM facts f" % (
            resolved_lines.strip(), facts_sql, f_dc, f_rt, f_asof, cr1_and,
            f_cc, f_rt2, f_asof2, cr2_and)
        return sql, p.values

    # ------------------------------------------------------------------ 聚合
    def _reduce(self, ctx: ExposureContext, rows: List[Dict[str, Any]],
                *, proj_order_id: Optional[int],
                proj_invoice_id: Optional[int]) -> Dict[str, Any]:
        warnings: List[Dict[str, Any]] = []
        missing_map: Dict[Tuple[int, int], Dict[str, Any]] = {}
        rate_map: Dict[Tuple[int, str], Dict[str, Any]] = {}

        def _fx(row: Dict[str, Any]) -> Optional[Decimal]:
            raw_cur = row.get('currency_id')
            if raw_cur in (None, ''):
                return None
            cur = int(raw_cur)
            if cur == ctx.credit_currency_id:
                rate_map.setdefault((cur, 'same'), {
                    'currency_id': cur,
                    'to_currency_id': ctx.credit_currency_id,
                    'pair': '%s->%s' % (cur, ctx.credit_currency_id),
                    'rate_type': ctx.rate_type,
                    'as_of_date': ctx.as_of_date,
                    'mode': 'same',
                    'rate': 1.0,
                })
                return Decimal('1')
            direct = row.get('direct_rate')
            reverse = row.get('reverse_rate')
            if direct is not None and to_dec(direct) > 0:
                rate = to_dec(direct)
                rate_map.setdefault((cur, 'direct'), {
                    'currency_id': cur,
                    'to_currency_id': ctx.credit_currency_id,
                    'pair': '%s->%s' % (cur, ctx.credit_currency_id),
                    'rate_type': ctx.rate_type,
                    'as_of_date': ctx.as_of_date,
                    'mode': 'direct',
                    'rate': float(q4(rate)),
                })
                return rate
            if reverse is not None and to_dec(reverse) > 0:
                rate = Decimal('1') / to_dec(reverse)
                rate_map.setdefault((cur, 'reverse'), {
                    'currency_id': cur,
                    'to_currency_id': ctx.credit_currency_id,
                    'pair': '%s->%s' % (cur, ctx.credit_currency_id),
                    'rate_type': ctx.rate_type,
                    'as_of_date': ctx.as_of_date,
                    'mode': 'reverse',
                    'rate': float(q4(rate)),
                })
                return rate
            key = (cur, ctx.credit_currency_id)
            missing_map.setdefault(key, {
                'currency_id': cur,
                'to_currency_id': ctx.credit_currency_id,
                'pair': '%s->%s' % key,
                'rate_type': ctx.rate_type,
                'as_of_date': ctx.as_of_date,
            })
            return None

        order_rows: Dict[int, Dict[str, Any]] = {}
        inv_line_rows: List[Dict[str, Any]] = []
        invoice_rows: List[Dict[str, Any]] = []
        doc_row: Optional[Dict[str, Any]] = None

        for row in rows:
            kind = row.get('kind')
            if kind == 'order':
                oid = int(row['doc_id'])
                fx = _fx(row)
                gross = to_dec(row.get('amount') or 0)
                order_rows[oid] = {
                    'row': row, 'fx': fx, 'gross': gross,
                    'gross_base': (q4(gross * fx) if fx is not None else None),
                    'billed_current': ZERO, 'billed_projected': ZERO,
                }
            elif kind == 'inv_line':
                fx = _fx(row) if row.get('doc_id') not in (None, '') else None
                inv_line_rows.append({
                    'row': row, 'fx': fx,
                    'amount': to_dec(row.get('amount') or 0),
                    'order_id': (int(row['doc_id'])
                                 if row.get('doc_id') not in (None, '') else None),
                })
            elif kind == 'invoice':
                fx = _fx(row)
                invoice_rows.append({
                    'row': row, 'fx': fx,
                    'amount': to_dec(row.get('amount') or 0),
                })
            elif kind == 'doc':
                doc_row = {'row': row, 'fx': _fx(row),
                           'amount': to_dec(row.get('amount') or 0)}

        # 发票行冲减订单（仅能解析到纳入订单集合的）
        for item in inv_line_rows:
            row = item['row']
            oid = item['order_id']
            in_current = int(row.get('in_current') or 0) == 1
            in_projected = int(row.get('in_projected') or 0) == 1
            if oid is not None and oid in order_rows:
                if item['fx'] is None:
                    if in_current or in_projected:
                        item['base'] = None
                    continue
                base = q4(item['amount'] * item['fx'])
                item['base'] = base
                if in_current:
                    order_rows[oid]['billed_current'] += base
                if in_projected:
                    order_rows[oid]['billed_projected'] += base
                continue
            item['base'] = (q4(item['amount'] * item['fx'])
                            if item['fx'] is not None else None)
            if in_current or in_projected:
                src = str(row.get('source_doc_type') or '')
                warnings.append({
                    'code': 'unexpected_manual_source' if src in ('', 'manual')
                            else 'unlinked_billing_invoice_line',
                    'message': '正向标准发票行无法解析到纳入敞口的销售订单：%s'
                               % (src or '未标注来源'),
                    'invoice_id': row.get('parent_id'),
                    'line_id': row.get('schedule_id'),
                    'source_doc_type': src,
                })

        # 订单敞口（current / projected）
        orders_detail: List[Dict[str, Any]] = []
        order_cur = ZERO
        order_proj = ZERO
        for oid, info in sorted(order_rows.items(), key=lambda kv: kv[0]):
            row = info['row']
            in_cur = int(row.get('in_current') or 0) == 1
            in_proj = int(row.get('in_projected') or 0) == 1
            open_cur = None
            open_proj = None
            if info['gross_base'] is not None:
                if in_cur:
                    open_cur = q4(max(info['gross_base'] - info['billed_current'], ZERO))
                    order_cur += open_cur
                if in_proj:
                    open_proj = q4(max(info['gross_base'] - info['billed_projected'], ZERO))
                    order_proj += open_proj
            orders_detail.append({
                'doc_id': oid,
                'doc_no': row.get('doc_no'),
                'status': row.get('doc_status'),
                'customer_account_id': ctx.customer_account_id,
                'sales_org_id': ctx.sales_org_id,
                'currency_id': row.get('currency_id'),
                'fx_rate': (float(q4(info['fx'])) if info['fx'] is not None else None),
                'gross_amount': q4_str(info['gross']),
                'billed_current_base': q4_str(info['billed_current']),
                'billed_projected_base': q4_str(info['billed_projected']),
                'open_current_base': (q4_str(open_cur) if open_cur is not None else None),
                'open_projected_base': (q4_str(open_proj) if open_proj is not None else None),
                'included_current': in_cur,
                'included_projected': in_proj,
            })

        # 发票敞口 + 逾期（以 projected 为决策口径）
        inv_cur = ZERO
        inv_proj = ZERO
        overdue_amount = ZERO
        max_overdue_days = 0
        as_of_date_obj = parse_date_text(ctx.as_of_date)
        invoices_detail: List[Dict[str, Any]] = []
        for item in sorted(
                invoice_rows,
                key=lambda x: (int(x['row'].get('parent_id') or 0),
                               str(x['row'].get('schedule_id') or ''),
                               str(x['row'].get('source') or ''))):
            row = item['row']
            amount = item['amount']
            if amount == ZERO:
                continue
            fx = item['fx']
            base = q4(amount * fx) if fx is not None else None
            in_cur = int(row.get('in_current') or 0) == 1
            in_proj = int(row.get('in_projected') or 0) == 1
            if base is not None:
                if in_cur:
                    inv_cur += base
                if in_proj:
                    inv_proj += base
            source = str(row.get('source') or 'schedule')
            if in_proj and source == 'fallback':
                warnings.append({
                    'code': 'fallback_invoice_without_schedule',
                    'message': '已过账发票缺少期次记录，按带符号 gross_amount 兜底计入',
                    'invoice_id': row.get('parent_id'),
                    'document_category': row.get('document_category'),
                    'amount': q4_str(amount),
                })
            direction = int(row.get('direction') or 0)
            due = parse_date_text(row.get('due_date'))
            overdue_days = 0
            if (in_proj and source == 'schedule' and direction == 1
                    and amount > ZERO and due is not None and as_of_date_obj):
                overdue_days = max(0, (as_of_date_obj - due).days)
                if overdue_days > 0:
                    max_overdue_days = max(max_overdue_days, overdue_days)
                    if base is not None:
                        overdue_amount += base
            invoices_detail.append({
                'doc_id': int(row['parent_id']),
                'doc_no': row.get('doc_no'),
                'schedule_id': row.get('schedule_id'),
                'document_category': row.get('document_category'),
                'status': row.get('doc_status'),
                'direction': direction,
                'due_date': (str(row.get('due_date')) if row.get('due_date')
                             not in (None, '') else None),
                'currency_id': row.get('currency_id'),
                'fx_rate': float(q4(fx)) if fx is not None else None,
                'remaining_amount': q4_str(amount),
                'remaining_base': q4_str(base) if base is not None else None,
                'overdue_days': overdue_days,
                'source': source,
                'included_current': in_cur,
                'included_projected': in_proj,
            })

        order_cur = q4(order_cur)
        order_proj = q4(order_proj)
        inv_cur = q4(inv_cur)
        inv_proj = q4(inv_proj)
        total_cur = q4(order_cur + inv_cur)
        total_proj = q4(order_proj + inv_proj)
        overdue_amount = q4(overdue_amount)
        if inv_proj == ZERO:
            overdue_ratio = Decimal('0')
        else:
            overdue_ratio = q4(overdue_amount / inv_proj)

        effective = ctx.effective_limit_base
        current_available = (q4(effective - total_cur)
                             if effective is not None else None)
        projected_available = (q4(effective - total_proj)
                               if effective is not None else None)

        doc_amount_base = None
        if doc_row is not None:
            if doc_row['fx'] is not None:
                doc_amount_base = q4(doc_row['amount'] * doc_row['fx'])
            elif doc_row['amount'] != ZERO:
                _ = _fx(doc_row['row'])  # 记录 missing & rate

        rate_missing = bool(missing_map)
        return {
            'customer_account_id': ctx.customer_account_id,
            'sales_org_id': ctx.sales_org_id,
            'as_of_date': ctx.as_of_date,
            'credit_currency_id': ctx.credit_currency_id,
            'rate_type': ctx.rate_type,
            'profile_id': int(ctx.profile['id']) if ctx.profile else None,
            'profile_scope': ctx.profile_scope,
            'profile': ProfileService.snapshot(ctx.profile),
            # 主口径 = 动作投影后（无 overrides 时与 current 相等）
            'order_exposure_base': order_proj,
            'invoice_exposure_base': inv_proj,
            'manual_exposure_base': ZERO,
            'total_exposure_base': total_proj,
            'current_order_exposure_base': order_cur,
            'current_invoice_exposure_base': inv_cur,
            'current_total_exposure_base': total_cur,
            'current_exposure_base': total_cur,
            'projected_exposure_base': total_proj,
            'effective_limit_base': effective,
            'available_credit_base': projected_available,
            'current_available_credit_base': current_available,
            'overdue': {
                'max_overdue_days': int(max_overdue_days),
                'overdue_amount_base': overdue_amount,
                'overdue_ratio': overdue_ratio,
                'overdue_invoice_count': sum(
                    1 for it in invoices_detail if it['overdue_days'] > 0),
            },
            'doc_amount_base': doc_amount_base,
            'orders': orders_detail,
            'invoices': invoices_detail,
            'warnings': warnings,
            'missing_rates': list(missing_map.values()),
            'rate_missing': rate_missing,
            'rate_snapshots': list(rate_map.values()),
            'projected': {
                'doc_type': ('sales_order' if proj_order_id is not None else
                             ('customer_invoice' if proj_invoice_id is not None else None)),
                'doc_id': (proj_order_id if proj_order_id is not None
                           else proj_invoice_id),
            },
        }

    # ------------------------------------------------------------------ 兼容: 数据质量与覆盖率
    def coverage_report(self, customer_account_id: Optional[int] = None,
                        sales_org_id: Optional[int] = None,
                        as_of_date: Any = None) -> Dict[str, Any]:
        """只读覆盖率报告：未关联发票行 / 无期次发票 / 贷项借项红冲 / 检查决策统计。"""
        settings = load_settings(self.ds)
        as_of = resolve_as_of_date(as_of_date, settings)
        report: Dict[str, Any] = {'as_of_date': as_of, 'warnings': []}

        t_clause, t_params = tenant_condition(
            'customer_invoices', self.ds, column_prefix='i.')
        base_conds: List[str] = []
        base_params: List[Any] = []
        if t_clause:
            base_conds.append(t_clause)
            base_params.extend(t_params)
        if customer_account_id not in (None, ''):
            base_conds.append('i.customer_account_id = ?')
            base_params.append(int(customer_account_id))
        if sales_org_id not in (None, ''):
            base_conds.append('i.sales_org_id = ?')
            base_params.append(int(sales_org_id))
        cond_sql = (' WHERE ' + ' AND '.join(base_conds)) if base_conds else ''
        and_or_where = ' AND ' if base_conds else ' WHERE '

        # 未关联正向标准发票行
        try:
            sql = """
SELECT COUNT(*) AS cnt, COALESCE(SUM(i.gross_amount), 0) AS gross
  FROM customer_invoices i%s%s
""" % (cond_sql, and_or_where)
            rows = self.ds.query(
                sql + "i.status = 'posted' AND i.document_category = 'invoice' "
                      "AND i.direction = 1 AND i.reversal_of_invoice_id IS NULL "
                      "AND EXISTS (SELECT 1 FROM customer_invoice_lines il "
                      "  WHERE il.invoice_id = i.id "
                      "    AND (il.source_doc_type IS NULL OR il.source_doc_type = 'manual'))",
                tuple(base_params))
            report['manual_or_unlinked_invoice_lines'] = {
                'invoices': int((rows[0] or {}).get('cnt') or 0) if rows else 0,
                'amount': q4_str((rows[0] or {}).get('gross') or 0) if rows else '0.0000',
            }
        except Exception as exc:  # noqa: BLE001
            report['warnings'].append('coverage_manual_query_failed: %s' % exc)

        # 无期次已过账发票
        try:
            sql2 = """
SELECT COUNT(*) AS cnt, COALESCE(SUM(i.gross_amount), 0) AS gross
  FROM customer_invoices i%s%s
""" % (cond_sql, and_or_where)
            rows = self.ds.query(
                sql2 + "i.status = 'posted' "
                       "AND i.document_category IN ('invoice', 'credit_memo', 'debit_memo') "
                       "AND i.reversal_of_invoice_id IS NULL "
                       "AND NOT EXISTS (SELECT 1 FROM customer_invoice_schedules s "
                       "  WHERE s.invoice_id = i.id)",
                tuple(base_params))
            report['posted_invoices_without_schedule'] = {
                'invoices': int((rows[0] or {}).get('cnt') or 0) if rows else 0,
                'amount': q4_str((rows[0] or {}).get('gross') or 0) if rows else '0.0000',
            }
        except Exception as exc:  # noqa: BLE001
            report['warnings'].append('coverage_fallback_query_failed: %s' % exc)

        # 贷项/借项/红冲计数
        try:
            sql3 = """
SELECT i.document_category AS category, i.status AS status,
       COUNT(*) AS cnt, COALESCE(SUM(i.gross_amount), 0) AS gross
  FROM customer_invoices i%s%s
""" % (cond_sql, and_or_where)
            rows = self.ds.query(
                sql3 + "(i.document_category IN ('invoice', 'credit_memo', 'debit_memo', 'cancellation') "
                       "OR i.reversal_of_invoice_id IS NOT NULL) "
                       "GROUP BY i.document_category, i.status",
                tuple(base_params))
            report['invoice_distribution'] = [
                {'document_category': r.get('category'), 'status': r.get('status'),
                 'count': int(r.get('cnt') or 0),
                 'gross_amount': q4_str(r.get('gross') or 0)}
                for r in (rows or [])
            ]
        except Exception as exc:  # noqa: BLE001
            report['warnings'].append('coverage_distribution_query_failed: %s' % exc)

        # FR-009 检查日志决策 / 阻断原因统计
        try:
            if table_exists(self.ds, 'customer_credit_check_logs'):
                log_t_clause, log_t_params = tenant_condition(
                    'customer_credit_check_logs', self.ds)
                log_conds: List[str] = []
                log_params: List[Any] = []
                if log_t_clause:
                    log_conds.append(log_t_clause)
                    log_params.extend(log_t_params)
                if customer_account_id not in (None, ''):
                    log_conds.append('customer_account_id = ?')
                    log_params.append(int(customer_account_id))
                if sales_org_id not in (None, ''):
                    log_conds.append('sales_org_id = ?')
                    log_params.append(int(sales_org_id))
                log_where = (' WHERE ' + ' AND '.join(log_conds)) if log_conds else ''
                rows = self.ds.query(
                    'SELECT decision, reason_code, COUNT(*) AS cnt '
                    'FROM customer_credit_check_logs' + log_where +
                    ' GROUP BY decision, reason_code', tuple(log_params))
                by_decision: Dict[str, int] = {}
                by_reason: Dict[str, int] = {}
                total = 0
                for r in rows or []:
                    cnt = int(r.get('cnt') or 0)
                    total += cnt
                    dec = str(r.get('decision') or '')
                    reason = str(r.get('reason_code') or '')
                    by_decision[dec] = by_decision.get(dec, 0) + cnt
                    by_reason[reason] = by_reason.get(reason, 0) + cnt
                report['check_log_decisions'] = {
                    'total': total,
                    'by_decision': by_decision,
                    'by_reason': by_reason,
                }
        except Exception as exc:  # noqa: BLE001
            report['warnings'].append('coverage_check_log_query_failed: %s' % exc)
        return report


def exposure_to_jsonable(result: Dict[str, Any]) -> Dict[str, Any]:
    return jsonable(result)


__all__ = ['CustomerCreditExposureService', 'exposure_to_jsonable',
           'ExposureContext']
