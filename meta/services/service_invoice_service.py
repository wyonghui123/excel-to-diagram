# -*- coding: utf-8 -*-
"""服务工单开票 —— 工单可计费明细 → 客户发票行（P2-c）。

依据: docs/specs/research-mto-fulfillment-fusion-2026-12-11.md §4.5 / §6:288-292

口径:
  ① 计费事实只认工单终算快照（`work_orders.cost_finalized_at` 非空 +
     `work_order_cost_snapshot`），不在开票侧重算工时/材料成本；
  ② 保修减免只作用于 labor / parts：可计费 = 实际成本 − 覆盖额（P1-c 快照已拆分），
     外协与其他费用不参与覆盖，全额可计费；
  ③ 三笔行金额合计必须等于快照 `billable_actual_amount`，不等即报错（闭环对账）；
  ④ 行来源统一标 `service_confirmation` + `source_doc_id = 工单 id`，用于反查与
     重复开票守卫（同一工单已有非作废发票即拒绝）；
  ⑤ 建单复用 `CustomerInvoiceService.create_manual`，取号 / 税额 / 状态机不复制。
"""

import logging
from decimal import Decimal
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition
from meta.services.customer_invoice_service import CustomerInvoiceService
from meta.core.coercion import is_blank
from meta.core.rounding import round_amount
from meta.core.tolerance import epsilon

logger = logging.getLogger(__name__)

WORK_ORDER_TABLE = 'work_orders'
SNAPSHOT_TABLE = 'work_order_cost_snapshot'
INVOICE_TABLE = 'customer_invoices'
INVOICE_LINE_TABLE = 'customer_invoice_lines'
FREIGHT_TABLE = 'freight_orders'
ACCOUNT_TABLE = 'customer_accounts'
TYPE_TABLE = 'type_definitions'

LINE_TYPE_SCOPE = 'customer_invoice'
LINE_TYPE_SERVICE = 'INV_SERVICE'
LINE_TYPE_FREIGHT = 'FRT'

#: 与 customer_invoice_line.source_doc_type 同值（yaml line_source_policy 已允许）
LINE_SOURCE_SERVICE = 'service_confirmation'
#: 运费单可转收客户的状态（未 rate 的运费单金额未冻结，不参与开票）
FREIGHT_BILLABLE_STATUSES = ('rated', 'invoiced', 'closed')
#: 已作废的发票不占用工单（红冲后允许重新开票）
INVOICE_VOID_STATUSES = ('cancelled', 'reversed')
#: 行金额合计对账容差（2 位金额半档 = 0.005）
AMOUNT_EPSILON = epsilon('amount', 2, half=True)

SVC_INVOICE_SOURCE_INVALID = 'SVC_INVOICE_SOURCE_INVALID'
SVC_INVOICE_WORK_ORDER_NOT_FOUND = 'SVC_INVOICE_WORK_ORDER_NOT_FOUND'
SVC_INVOICE_NOT_FINALIZED = 'SVC_INVOICE_NOT_FINALIZED'
SVC_INVOICE_ALREADY_BILLED = 'SVC_INVOICE_ALREADY_BILLED'
SVC_INVOICE_NOTHING_BILLABLE = 'SVC_INVOICE_NOTHING_BILLABLE'
SVC_INVOICE_AMOUNT_MISMATCH = 'SVC_INVOICE_AMOUNT_MISMATCH'
SVC_INVOICE_TAX_REQUIRED = 'SVC_INVOICE_TAX_REQUIRED'
SVC_INVOICE_FREIGHT_NOT_FOUND = 'SVC_INVOICE_FREIGHT_NOT_FOUND'
SVC_INVOICE_FREIGHT_STATE = 'SVC_INVOICE_FREIGHT_STATE'
SVC_INVOICE_LINE_TYPE_UNKNOWN = 'SVC_INVOICE_LINE_TYPE_UNKNOWN'


def _money(value: Any) -> float:
    """金额按 4 位小数归一（四舍五入），避免浮点累积噪声干扰对账。"""
    if value is None or value == '':
        return 0.0
    return float(round_amount(Decimal(str(value)), 4))


def _dec(value: Any) -> Decimal:
    return Decimal(str(_money(value)))


class ServiceInvoiceError(ValueError):
    """服务开票守卫拒绝。`field_name` / `rule` 供前端定位。"""

    def __init__(self, message: str, field_name: str = '', rule: str = ''):
        super().__init__(message)
        self.message = message
        self.field_name = field_name
        self.rule = rule


class ServiceInvoiceService:
    """服务工单终算 → 客户发票（labor / parts / 外协其他 / 运费行）。"""

    def __init__(self, data_source=None, platform_data_source=None):
        self._ds = data_source
        self._platform_ds = platform_data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    @property
    def platform_ds(self):
        return self._platform_ds or self.ds

    # ------------------------------------------------------------ 读

    def _work_order(self, work_order_id: Any) -> Optional[Dict[str, Any]]:
        sql, params = apply_tenant_scope(
            'SELECT * FROM %s WHERE id = ?' % WORK_ORDER_TABLE,
            [work_order_id], table=WORK_ORDER_TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params)
        return dict(rows[0]) if rows else None

    def _snapshot(self, work_order_id: Any) -> Optional[Dict[str, Any]]:
        sql, params = apply_tenant_scope(
            'SELECT * FROM %s WHERE work_order_id = ? '
            'ORDER BY finalized_at DESC, id DESC' % SNAPSHOT_TABLE,
            [work_order_id], table=SNAPSHOT_TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params)
        return dict(rows[0]) if rows else None

    def _billed_invoice(self, work_order_id: Any) -> Optional[Dict[str, Any]]:
        """同工单已开票守卫：非作废发票存在即拒绝重复开票。"""
        clause, extra = tenant_condition(INVOICE_LINE_TABLE, self.ds)
        sql = (
            'SELECT invoice_id FROM %s WHERE source_doc_type = ? '
            'AND source_doc_id = ?' % INVOICE_LINE_TABLE
        )
        params = [LINE_SOURCE_SERVICE, work_order_id]
        if clause:
            sql += ' AND ' + clause
            params += extra
        rows = self.ds.query(sql, params)
        inv_clause, inv_extra = tenant_condition(INVOICE_TABLE, self.ds)
        for row in rows:
            inv_sql = 'SELECT id, invoice_no, status FROM %s WHERE id = ?' % INVOICE_TABLE
            inv_params = [row['invoice_id']]
            if inv_clause:
                inv_sql += ' AND ' + inv_clause
                inv_params += inv_extra
            invoice = self.ds.query(inv_sql, inv_params)
            if invoice and invoice[0].get('status') not in INVOICE_VOID_STATUSES:
                return dict(invoice[0])
        return None

    def _line_type_id(self, code: str) -> int:
        clause, extra = tenant_condition(TYPE_TABLE, self.ds)
        sql = ('SELECT id FROM %s WHERE scope_bo = ? AND level = ? AND code = ?'
               % TYPE_TABLE)
        params = [LINE_TYPE_SCOPE, 'line', code]
        if clause:
            sql += ' AND ' + clause
            params += extra
        rows = self.ds.query(sql, params)
        if not rows:
            raise ServiceInvoiceError(
                '缺少销售发票行类型 %s，请先执行开票行类型迁移' % code,
                field_name='line_type_id', rule=SVC_INVOICE_LINE_TYPE_UNKNOWN)
        return int(rows[0]['id'])

    def _freight_order(self, freight_order_id: Any) -> Optional[Dict[str, Any]]:
        sql, params = apply_tenant_scope(
            'SELECT * FROM %s WHERE id = ?' % FREIGHT_TABLE,
            [freight_order_id], table=FREIGHT_TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params)
        return dict(rows[0]) if rows else None

    def _party_of_account(self, account_id: Any) -> Optional[int]:
        """工单挂 customer_accounts，发票头挂 parties；跨表取 relation_id。"""
        if is_blank(account_id):
            return None
        clause, extra = tenant_condition(ACCOUNT_TABLE, self.ds)
        sql = 'SELECT relation_id FROM %s WHERE id = ?' % ACCOUNT_TABLE
        params = [account_id]
        if clause:
            sql += ' AND ' + clause
            params += extra
        rows = self.ds.query(sql, params)
        return int(rows[0]['relation_id']) if rows else None

    # ------------------------------------------------------------ 明细

    def _components(self, snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
        """快照 → 三组可计费金额；合计必须等于 billable_actual_amount。"""
        labor = _money(max(0.0, _money(snapshot.get('labor_actual_amount'))
                           - _money(snapshot.get('covered_labor_amount'))))
        parts = _money(max(0.0, _money(snapshot.get('material_actual_amount'))
                           - _money(snapshot.get('covered_parts_amount'))))
        # 覆盖只标 labor / parts，外协与制造费用不参与减免
        other = _money(_money(snapshot.get('outsourced_actual_amount'))
                       + _money(snapshot.get('overhead_actual_amount')))
        billable = _money(snapshot.get('billable_actual_amount'))
        total = _money(labor + parts + other)
        if abs(_dec(total) - _dec(billable)) > AMOUNT_EPSILON:
            raise ServiceInvoiceError(
                '工单可计费拆分与快照可计费额不符（明细 %s / 快照 %s）'
                % (total, billable), field_name='billable_actual_amount',
                rule=SVC_INVOICE_AMOUNT_MISMATCH)
        return [
            {'kind': 'labor', 'label': '人工工时', 'amount': labor},
            {'kind': 'parts', 'label': '备件材料', 'amount': parts},
            {'kind': 'expense', 'label': '外协与其他费用', 'amount': other},
        ]

    def _cost_lines(self, work_order: Dict[str, Any], snapshot: Dict[str, Any],
                    payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        service_type = self._line_type_id(LINE_TYPE_SERVICE)
        defaults = self._line_defaults(payload)
        lines = []
        for item in self._components(snapshot):
            if item['amount'] <= 0:
                continue
            lines.append(dict(defaults, **{
                'line_type_id': service_type,
                'description': '工单 %s %s（保修减免后）' % (
                    work_order.get('work_order_no'), item['label']),
                'qty': 1,
                'unit_price': item['amount'],
                'source_doc_type': LINE_SOURCE_SERVICE,
                'source_doc_id': int(work_order['id']),
                'svc_kind': item['kind'],
            }))
        return lines

    def _freight_line(self, work_order: Dict[str, Any],
                      payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        freight_order_id = payload.get('freight_order_id')
        if is_blank(freight_order_id):
            return None
        freight = self._freight_order(freight_order_id)
        if freight is None:
            raise ServiceInvoiceError(
                '运费单不存在或不可见', field_name='freight_order_id',
                rule=SVC_INVOICE_FREIGHT_NOT_FOUND)
        if freight.get('status') not in FREIGHT_BILLABLE_STATUSES:
            raise ServiceInvoiceError(
                '运费单未计费冻结（当前状态：%s），不能转收客户'
                % freight.get('status'), field_name='freight_order_id',
                rule=SVC_INVOICE_FREIGHT_STATE)
        amount = payload.get('freight_amount')
        amount = _money(freight.get('total_amount') if is_blank(amount) else amount)
        if amount <= 0:
            return None
        line = dict(self._line_defaults(payload), **{
            'line_type_id': self._line_type_id(LINE_TYPE_FREIGHT),
            'description': '运费结算 %s' % freight.get('freight_no'),
            'qty': 1,
            'unit_price': amount,
            'source_doc_type': LINE_SOURCE_SERVICE,
            'source_doc_id': int(work_order['id']),
            'svc_kind': 'freight',
        })
        return line

    def _line_defaults(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """发票行必填口径：计量单位 / 税码 / 税率由调用方显式给出（fail-closed）。"""
        for field in ('uom_id', 'tax_code_id', 'tax_rate_percent'):
            if is_blank(payload.get(field)):
                raise ServiceInvoiceError(
                    '服务开票必须显式给出行默认 %s' % field, field_name=field,
                    rule=SVC_INVOICE_TAX_REQUIRED)
        return {
            'uom_id': payload.get('uom_id'),
            'tax_code_id': payload.get('tax_code_id'),
            'tax_rate_percent': payload.get('tax_rate_percent'),
        }

    # ------------------------------------------------------------ 写

    def create_from_work_order(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """工单终算快照 → 客户发票草稿（含保修减免与可选运费行）。

        必填：`work_order_id`、`org_id`、`currency_id`、`invoice_date`、
        `uom_id`、`tax_code_id`、`tax_rate_percent`；可选：`customer_account_id`
        （缺省取工单）、`project_id`（缺省取工单）、`freight_order_id`、
        `freight_amount`（缺省取运费单合计）、`document_type_id`、`remark`。
        """
        payload = dict(payload or {})
        work_order_id = payload.get('work_order_id')
        if is_blank(work_order_id):
            raise ServiceInvoiceError(
                '缺少工单', field_name='work_order_id',
                rule=SVC_INVOICE_SOURCE_INVALID)
        work_order = self._work_order(work_order_id)
        if work_order is None:
            raise ServiceInvoiceError(
                '工单不存在或不可见（id=%s）' % work_order_id,
                field_name='work_order_id',
                rule=SVC_INVOICE_WORK_ORDER_NOT_FOUND)
        if is_blank(work_order.get('cost_finalized_at')):
            raise ServiceInvoiceError(
                '工单 %s 未终算，不能开票' % work_order.get('work_order_no'),
                field_name='work_order_id',
                rule=SVC_INVOICE_NOT_FINALIZED)
        snapshot = self._snapshot(work_order['id'])
        if snapshot is None:
            raise ServiceInvoiceError(
                '工单 %s 缺少终算成本快照' % work_order.get('work_order_no'),
                field_name='work_order_id',
                rule=SVC_INVOICE_NOT_FINALIZED)
        billed = self._billed_invoice(work_order['id'])
        if billed:
            raise ServiceInvoiceError(
                '工单 %s 已开票（%s，状态 %s）' % (
                    work_order.get('work_order_no'), billed.get('invoice_no'),
                    billed.get('status')),
                field_name='work_order_id',
                rule=SVC_INVOICE_ALREADY_BILLED)

        lines = self._cost_lines(work_order, snapshot, payload)
        freight_line = self._freight_line(work_order, payload)
        if freight_line is not None:
            lines.append(freight_line)
        if not lines:
            raise ServiceInvoiceError(
                '工单 %s 全部成本已由保修覆盖，无可计费金额' % (
                    work_order.get('work_order_no')),
                field_name='lines', rule=SVC_INVOICE_NOTHING_BILLABLE)

        customer_account_id = (payload.get('customer_account_id')
                               or self._party_of_account(
                                   work_order.get('customer_account_id')))
        if is_blank(customer_account_id):
            raise ServiceInvoiceError(
                '工单 %s 缺少可开票客户' % work_order.get('work_order_no'),
                field_name='customer_account_id',
                rule=SVC_INVOICE_SOURCE_INVALID)

        header = {
            'org_id': payload.get('org_id'),
            'currency_id': payload.get('currency_id'),
            'invoice_date': payload.get('invoice_date'),
            'customer_account_id': customer_account_id,
            'project_id': (payload.get('project_id')
                           or work_order.get('project_id')),
            'document_type_id': payload.get('document_type_id'),
            'remark': (payload.get('remark')
                       or '服务工单开票 %s' % work_order.get('work_order_no')),
            'lines': lines,
        }
        created = CustomerInvoiceService(
            self.ds, platform_data_source=self.platform_ds
        ).create_manual(header)

        covered = _money(_money(snapshot.get('covered_labor_amount'))
                         + _money(snapshot.get('covered_parts_amount')))
        logger.info('[service_invoice] work_order=%s invoice=%s no=%s lines=%s',
                    work_order['id'], created['id'], created['invoice_no'],
                    len(created['line_ids']))
        return {
            'invoice_id': created['id'],
            'invoice_no': created['invoice_no'],
            'status': created['status'],
            'line_ids': created['line_ids'],
            'amounts': created['amounts'],
            'work_order_id': int(work_order['id']),
            'work_order_no': work_order.get('work_order_no'),
            'billable_amount': _money(snapshot.get('billable_actual_amount')),
            'covered_amount': covered,
            'lines': [
                {'kind': line['svc_kind'], 'amount': line['unit_price'],
                 'line_id': line_id}
                for line, line_id in zip(lines, created['line_ids'])
            ],
        }