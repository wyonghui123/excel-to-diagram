# -*- coding: utf-8 -*-
"""[MODULE] 销售发票服务 —— 单据/行/期次/类型元数据加载

[DESCRIPTION] 从 customer_invoice_service.py 抽离（P1-③ 拆分），供 CustomerInvoiceService 继承。
方法体为原样搬迁，逻辑零变更。
"""
import logging
from decimal import Decimal
from typing import Any, Dict, List, Optional

from meta.core.billing_readiness import evaluate, first, state_check
from meta.core.doc_transform import transform
from meta.core.feature_flags import is_enabled
from meta.core.line_matcher import available as line_available
from meta.core.tenant_sql_guard import tenant_condition
from meta.services.internal_trade_policy import (
    ar_quantity_basis,
    resolve_title_transfer_point_from_param,
)
from meta.services.customer_invoice.constants import (
    HEADER_TABLE,
    LINE_TABLE,
    SHIPMENT_TABLE,
    SHIPMENT_LINE_TABLE,
    ORDER_TABLE,
    ORDER_LINE_TABLE,
    ORDER_SCHEDULE_TABLE,
    BILLING_PLAN_TABLE,
    PAYMENT_TERM_TABLE,
    PAYMENT_TERM_LINE_TABLE,
    TYPE_TABLE,
    SCOPE_BO,
    STATUS_CANCELLED,
    DOCUMENT_CATEGORIES,
    SOURCE_RETURN_SHIPMENT,
    SHIPMENT_BILLABLE_STATUSES,
    SCHEDULE_BILLING_KIND,
    SCHEDULE_BILLABLE_STATUSES,
    ORDER_BILLABLE_STATUSES
)
from meta.services.customer_invoice.common import (
    CustomerInvoiceError,
    _to_decimal,
    _blank
)

logger = logging.getLogger('meta.services.customer_invoice_service')


#: [OMS T13] 开票计划新表读写切换开关
SPLIT_BILLING_FLAG = 'oms_split_billing'


class InvoiceLookupMixin:
    """单据/行/期次/类型元数据加载。"""

    def _require_header(self, invoice_id: Any) -> Dict[str, Any]:
        if _blank(invoice_id):
            raise CustomerInvoiceError('发票 ID 不能为空', field_name='id',
                                       rule='INVOICE_STATE_INVALID')
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % HEADER_TABLE, [invoice_id])
        if not rows:
            raise CustomerInvoiceError('销售发票不存在', field_name='id',
                                       rule='INVOICE_STATE_INVALID')
        return rows[0]

    def _load_invoice_lines(self, invoice_id: Any) -> List[Dict[str, Any]]:
        return self.ds.query(
            'SELECT * FROM %s WHERE invoice_id = ? ORDER BY line_no, id'
            % LINE_TABLE, [invoice_id])

    def _load_shipment_lines(self, shipment_id: Any) -> List[Dict[str, Any]]:
        return self.ds.query(
            'SELECT * FROM %s WHERE delivery_id = ? ORDER BY id'
            % SHIPMENT_LINE_TABLE, [shipment_id])

    def _require_shipment(self, shipment_id: Any) -> Dict[str, Any]:
        if _blank(shipment_id):
            raise CustomerInvoiceError('发货单 ID 不能为空', field_name='shipment_id',
                                       rule='INVOICE_SHIPMENT_STATE_INVALID')
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % SHIPMENT_TABLE, [shipment_id])
        if not rows:
            raise CustomerInvoiceError('发货单不存在', field_name='shipment_id',
                                       rule='INVOICE_SHIPMENT_STATE_INVALID')
        return rows[0]

    def _require_shipment_line(self, line_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % SHIPMENT_LINE_TABLE, [line_id])
        if not rows:
            raise CustomerInvoiceError('发货行不存在', field_name='shipment_line_id',
                                       rule='INVOICE_SOURCE_MISMATCH')
        return rows[0]

    # ------------------------------------------------ 退货贷项（Wave C C3）

    def _shipment_document_category(self, shipment: Dict[str, Any]) -> str:
        """发货单业务类别：优先直读列，否则 document_type_id → 类型定义。"""
        category = shipment.get('document_category')
        if _blank(category) and not _blank(shipment.get('document_type_id')):
            rows = self.ds.query(
                'SELECT document_category FROM type_definitions WHERE id = ?',
                [shipment['document_type_id']])
            category = (rows[0].get('document_category') if rows else '') or ''
        return str(category or '').strip().lower()

    def _require_return_shipment(self, shipment_id: Any) -> Dict[str, Any]:
        shipment = self._require_shipment(shipment_id)
        if self._shipment_document_category(shipment) != 'return':
            raise CustomerInvoiceError(
                '发货单不是退货发货单，不能生成退货贷项',
                field_name='return_shipment_id',
                rule='INVOICE_RETURN_ORIGIN_MISSING')
        if shipment.get('status') not in SHIPMENT_BILLABLE_STATUSES:
            raise CustomerInvoiceError(
                '退货发货单状态 %s 不可生成贷项' % shipment.get('status'),
                field_name='return_shipment_id',
                rule='INVOICE_RETURN_ORIGIN_MISSING')
        return shipment

    def _load_return_lines(self, shipment: Dict[str, Any],
                           line_ids: Any = None) -> List[Dict[str, Any]]:
        rows = self._load_shipment_lines(shipment['id'])
        wanted = {str(item) for item in (line_ids or []) if not _blank(item)}
        if wanted:
            selected = [row for row in rows if str(row.get('id')) in wanted]
            if len(selected) != len(wanted):
                raise CustomerInvoiceError(
                    '退货行不属于该发货单', field_name='return_line_ids',
                    rule='INVOICE_SOURCE_MISMATCH')
            rows = selected
        if not rows:
            raise CustomerInvoiceError(
                '退货发货单没有可贷行', field_name='return_line_ids',
                rule='INVOICE_RETURN_ORIGIN_MISSING')
        return rows

    def _assert_return_lines_not_credited(self,
                                          return_lines: List[Dict[str, Any]]) -> None:
        ids = [row['id'] for row in return_lines]
        if not ids:
            return
        placeholders = ','.join('?' for _ in ids)
        rows = self.ds.query(
            'SELECT DISTINCT l.source_line_id FROM %s l '
            'JOIN %s h ON h.id = l.invoice_id '
            'WHERE h.status <> ? AND l.source_doc_type = ? '
            'AND l.source_line_id IN (%s)' % (LINE_TABLE, HEADER_TABLE,
                                              placeholders),
            [STATUS_CANCELLED, SOURCE_RETURN_SHIPMENT] + ids)
        if rows:
            raise CustomerInvoiceError(
                '退货行已生成贷项，不能重复提交', field_name='return_line_ids',
                rule='INVOICE_CREDIT_EXCEEDED')

    def _require_order(self, order_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % ORDER_TABLE, [order_id])
        if not rows:
            raise CustomerInvoiceError('销售订单不存在', field_name='order_id',
                                       rule='INVOICE_SOURCE_MISMATCH')
        return rows[0]

    def _load_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(order_id):
            return None
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % ORDER_TABLE, [order_id])
        return rows[0] if rows else None

    def _require_order_line(self, line_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % ORDER_LINE_TABLE, [line_id])
        if not rows:
            raise CustomerInvoiceError('订单行不存在', field_name='order_line_id',
                                       rule='INVOICE_SOURCE_MISMATCH')
        return rows[0]

    def _load_order_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(line_id):
            return None
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % ORDER_LINE_TABLE, [line_id])
        return rows[0] if rows else None

    def _load_source_schedule(self, schedule_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(schedule_id):
            return None
        # [OMS T13] 切读后原 id 穿透：flag 关闭时仍以旧表为准，避免复制后旧表回写导致新表陈旧
        if is_enabled(SPLIT_BILLING_FLAG):
            plan = self._load_billing_plan(schedule_id)
            if plan is not None:
                return plan
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % ORDER_SCHEDULE_TABLE, [schedule_id])
        return rows[0] if rows else None

    def _load_billing_plan(self, plan_id: Any) -> Optional[Dict[str, Any]]:
        """[OMS T13] 新表行归一为旧 schedule 形状；未迁移/不存在返回 None。"""
        scope, scope_params = tenant_condition(
            BILLING_PLAN_TABLE, self.ds, column_prefix='p.')
        where = 'p.id = ?'
        if scope:
            where += ' AND %s' % scope
        try:
            rows = self.ds.query(
                'SELECT p.id, p.order_line_id, p.plan_no, p.milestone_code, '
                '       p.billing_percent, p.billing_fixed_amount, '
                '       p.billing_amount, p.due_date, p.billing_status, '
                '       p.billed_amount, p.created_at, p.updated_at, '
                '       p.tenant_id, l.order_id '
                'FROM %s p LEFT JOIN %s l ON l.id = p.order_line_id '
                'WHERE %s' % (BILLING_PLAN_TABLE, ORDER_LINE_TABLE, where),
                [plan_id] + scope_params)
        except Exception:  # 新表缺失（未执行 v478）→ 回落旧表
            return None
        if not rows:
            return None
        row = rows[0]
        billing_status = str(row.get('billing_status') or '')
        return {
            'id': row.get('id'),
            'order_id': row.get('order_id'),
            'line_id': row.get('order_line_id'),
            'schedule_no': row.get('plan_no'),
            'schedule_kind': SCHEDULE_BILLING_KIND,
            'promised_date': row.get('due_date'),
            'promised_qty': None,
            'plant_location_id': None,
            'milestone_code': row.get('milestone_code'),
            'service_visit_no': None,
            'billing_percent': row.get('billing_percent'),
            'billing_fixed_amount': row.get('billing_fixed_amount'),
            'billing_amount': row.get('billing_amount'),
            'billing_status': 'full' if billing_status == 'billed' else 'none',
            'billed_amount': row.get('billed_amount'),
            'status': 'cancelled' if billing_status == 'cancelled'
            else 'planned',
            'created_at': row.get('created_at'),
            'updated_at': row.get('updated_at'),
            'tenant_id': row.get('tenant_id'),
        }

    # ------------------------------------------------------ Wave B 计划期次

    def _require_billing_schedule(self, schedule_id: Any) -> Dict[str, Any]:
        schedule = self._load_source_schedule(schedule_id)
        if not schedule:
            raise CustomerInvoiceError(
                '开票计划期次不存在（id=%s）' % schedule_id,
                field_name='schedule_id', rule='INVOICE_SOURCE_INVALID')
        reason = first(evaluate([
            state_check('INVOICE_PLAN_STATE_INVALID',
                        '计划行不是开票计划（kind=%s）'
                        % schedule.get('schedule_kind'),
                        schedule.get('schedule_kind'),
                        (SCHEDULE_BILLING_KIND,), field='schedule_id'),
            state_check('INVOICE_PLAN_STATE_INVALID',
                        '开票计划期次状态 %s 不允许开票' % schedule.get('status'),
                        schedule.get('status'), SCHEDULE_BILLABLE_STATUSES,
                        field='schedule_id'),
        ]))
        if reason:
            raise CustomerInvoiceError(reason['message'],
                                       field_name=reason['field'],
                                       rule=reason['code'])
        return schedule

    def _require_billable_order(self, order_id: Any) -> Dict[str, Any]:
        order = self._require_order(order_id)
        reason = first(evaluate([state_check(
            'INVOICE_ORDER_STATE_INVALID',
            '销售订单状态 %s 不允许按计划开票' % order.get('status'),
            order.get('status'), ORDER_BILLABLE_STATUSES,
            field='schedule_id')]))
        if reason:
            raise CustomerInvoiceError(reason['message'],
                                       field_name=reason['field'],
                                       rule=reason['code'])
        return order

    def _load_payment_term(self, term_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?' % PAYMENT_TERM_TABLE, [term_id])
        return rows[0] if rows else None

    def _load_payment_term_lines(self, term_id: Any) -> List[Dict[str, Any]]:
        return self.ds.query(
            'SELECT * FROM %s WHERE payment_term_id = ? ORDER BY seq'
            % PAYMENT_TERM_LINE_TABLE, [term_id])

    def _find_red_invoice(self, invoice_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, invoice_no, status FROM %s '
            'WHERE reversal_of_invoice_id = ? AND direction < 0 AND status != ?'
            % HEADER_TABLE, [invoice_id, STATUS_CANCELLED])
        return rows[0] if rows else None

    def _default_type_id(self, code: str, level: str) -> int:
        rows = self.ds.query(
            'SELECT id FROM %s WHERE scope_bo = ? AND level = ? AND code = ?'
            % TYPE_TABLE, ['customer_invoice', level, code])
        if not rows:
            raise CustomerInvoiceError(
                '缺少单据类型 %s（请先执行 v236 迁移）' % code,
                field_name='document_type_id', rule='INVOICE_TYPE_MISSING')
        return int(rows[0]['id'])

    def _default_type_by_role(self, role: str,
                              level: str = 'header') -> int:
        """按平台角色取默认类型（is_default=1），缺失 fail-closed。"""
        rows = self.ds.query(
            'SELECT id FROM %s WHERE scope_bo = ? AND level = ? '
            'AND document_role = ? AND is_default = 1 AND status = ? '
            'ORDER BY id LIMIT 1' % TYPE_TABLE,
            ['customer_invoice', level, role, 'active'])
        if not rows:
            raise CustomerInvoiceError(
                '缺少角色 %s 的默认单据类型' % role,
                field_name='document_type_id', rule='INVOICE_TYPE_UNKNOWN')
        return int(rows[0]['id'])

    def _resolve_document_meta(self, document_type_id: Any) -> Dict[str, Any]:
        """由单据类型解析身份元数据：角色 / 方向 / 红冲类型 / 是否默认。

        fail-closed：类型不存在、非 active、document_role 缺失或非法、
        direction 非 ±1 时一律报 INVOICE_TYPE_UNKNOWN，不做任何兜底猜测。
        """
        key = str(document_type_id)
        cached = self._document_meta_cache.get(key)
        if cached is not None:
            return cached
        rows = self.ds.query(
            'SELECT id, code, document_role, direction, reversal_type_id, '
            'is_default, status FROM %s WHERE id = ? AND scope_bo = ?'
            % TYPE_TABLE, [document_type_id, SCOPE_BO])
        if not rows:
            raise CustomerInvoiceError(
                '单据类型 %s 不存在' % document_type_id,
                field_name='document_type_id', rule='INVOICE_TYPE_UNKNOWN')
        row = rows[0]
        role = str(row.get('document_role') or '').strip().lower()
        direction = int(row.get('direction') or 0)
        if (str(row.get('status') or '') != 'active'
                or role not in DOCUMENT_CATEGORIES
                or direction not in (1, -1)):
            raise CustomerInvoiceError(
                '单据类型 %s 身份元数据不合法（role=%s direction=%s）'
                % (row.get('code') or document_type_id,
                   row.get('document_role'), row.get('direction')),
                field_name='document_type_id', rule='INVOICE_TYPE_UNKNOWN')
        meta = {
            'id': row.get('id'),
            'code': row.get('code'),
            'document_role': role,
            'direction': direction,
            'reversal_type_id': row.get('reversal_type_id'),
            'is_default': bool(row.get('is_default')),
        }
        self._document_meta_cache[key] = meta
        return meta

    def _available_shipment_qty(self, shipment_line: Dict[str, Any]) -> Decimal:
        return line_available(shipment_line.get('qty'),
                              shipment_line.get('billed_qty'),
                              floor_zero=False)

    def _uses_arrival_basis(self, order: Dict[str, Any]) -> bool:
        """内部 SO 且时点为 arrival 时，AR 取收货量（P2-3 T-3-4）。"""
        if _blank(order.get('source_purchase_order_id')):
            return False
        point = resolve_title_transfer_point_from_param(
            self.ds, org_id=order.get('org_id'))
        return ar_quantity_basis(point) == 'received'

    def _received_qty_available(self, so_line_id: Any) -> Decimal:
        """可开票收货量 = 已过账收货量 − 已开票量（含草稿，防重复开票）。"""
        if _blank(so_line_id):
            return Decimal('0')
        rows = self.ds.query(
            'SELECT COALESCE(SUM(rl.qty_received), 0) AS qty '
            'FROM receipt_lines rl '
            'JOIN receipts r ON r.id = rl.receipt_id '
            'JOIN purchase_order_schedules ps ON ps.id = rl.schedule_id '
            'JOIN sales_order_lines sl ON sl.source_purchase_order_line_id = ps.line_id '
            "WHERE sl.id = ? AND r.status = 'posted'", [so_line_id])
        received = _to_decimal(rows[0].get('qty')) if rows else Decimal('0')
        invoiced = self._invoiced_qty_for_order_line(so_line_id)
        return line_available(received, invoiced)

    def _available_order_qty(self, order_line: Dict[str, Any]) -> Decimal:
        return line_available(order_line.get('qty'),
                              order_line.get('billed_qty'),
                              floor_zero=False)

    def _header_snapshot_from_order(self, order: Dict[str, Any]) -> Dict[str, Any]:
        return transform(order, (
            'customer_account_id',
            'bill_to_account_id',
            'payer_account_id',
            'bill_to_address_text',
            'tax_registration_no',
            'currency_id',
            'exchange_rate',
            'exchange_rate_type',
            'exchange_rate_date',
            'payment_term_id',
            'incoterm_code',
            'org_id',
            'sales_org_id',
            'project_id',
        ))

    @staticmethod
    def _pick(row: Dict[str, Any], field: str, default: Any = None) -> Any:
        value = row.get(field)
        return default if _blank(value) else value

    @staticmethod
    def _is_red(header: Dict[str, Any]) -> bool:
        """红字口径：仅由头 direction 决定（direction < 0 即逆向单据）。"""
        try:
            return int(header.get('direction')) < 0
        except (TypeError, ValueError):
            return False

    def _table_exists(self, table: str) -> bool:
        try:
            self.ds.query(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                [table])
        except Exception:  # pragma: no cover - 非 sqlite 数据源
            return False
        rows = self.ds.query(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            [table])
        return bool(rows)
