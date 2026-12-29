# -*- coding: utf-8 -*-
"""零售 D11 · R5 退货换货服务（§4.4.7 / §12.7.13，D-R80–D-R90）。

口径:
  · **状态机单表**：``TRANSITIONS`` + 唯一 ``_transition()``（D-R35）：
    draft → pending_approval/approved；pending_approval → approved/rejected；
    approved → posted；posted → reversed；
  · **可退量单一真源**：只读投影 ``v_retail_returnable_lines``（D-R81），
    过账事务内二次校验；行表不存「已退量」列；
  · **行退款额唯一计算**：``compute_lines``（D-R88）；头 ``refund_total`` 与行
    ``line_refund_amount`` / ``tax_code_id`` / ``tax_amount`` 只读；
  · **退款 tender 唯一真源**：``retail_payments(direction='out', retail_return_id)``
    （D-R82）；头只留 ``refund_tender_mode``；
  · **需审批集合**：``needs_approval`` 显式 7 条（D-R80/85/86/87/89），
    不散落在端点；
  · **跨店三归属**（D-R85）：资金归本店班次、库存回本店、税务按原行税码快照；
  · **处置映射**在 ``retail_return_posting``（D-R84），本服务不直改余额、不写成本（D-R90）。
"""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from typing import Any, Dict, Iterable, List, Optional, Sequence

from meta.core.child_task import ensure_task
from meta.core.coercion import as_int, as_bool
from meta.core.guard_support import as_decimal_or_raise
from meta.core.parameter_reader import parameter_data_source, read_parameter
from meta.core.sql_predicates import in_clause
from meta.services import retail_return_posting as posting
from meta.services.retail_audit import log_retail_event
from meta.services.retail_offline_policy import RetailOfflinePolicy
from meta.services.retail_common import (
    RetailError, date_key, now, resolve_business_date, scoped_rows,
    tenant_id, transaction_scope,
)

RETURN_TABLE = 'retail_returns'
LINE_TABLE = 'retail_return_lines'
PAYMENT_TABLE = 'retail_payments'
TXN_TABLE = 'retail_transactions'
TXN_LINE_TABLE = 'retail_transaction_lines'
ITEM_TABLE = 'items'
PROFILE_TABLE = 'store_profiles'
SHIFT_TABLE = 'store_shifts'
REGISTER_TABLE = 'store_cash_registers'
DAY_CLOSE_TABLE = 'store_day_closes'
PARAM_DEF_TABLE = 'control_parameter_defs'
PARAM_VALUE_TABLE = 'control_parameter_values'

STATUS_DRAFT = 'draft'
STATUS_PENDING = 'pending_approval'
STATUS_APPROVED = 'approved'
STATUS_POSTED = 'posted'
STATUS_REJECTED = 'rejected'
STATUS_REVERSED = 'reversed'

STATUSES = frozenset({
    STATUS_DRAFT, STATUS_PENDING, STATUS_APPROVED, STATUS_POSTED,
    STATUS_REJECTED, STATUS_REVERSED,
})

# [B8a 2026-12-16] 状态迁移单一边界：真实边声明于 meta/schemas/retail_returns.yaml `transitions`，
# 本服务只按声明校验目标状态（不再维护本地迁移表）。
RETURN_TYPES = frozenset({'customer', 'price_adjust', 'damage'})
TENDER_MODES = frozenset({'same_as_original', 'override'})
DISPOSITIONS = frozenset({
    'restock', 'repair', 'scrap', 'return_to_vendor',
    'return_to_customer', 'none',
})
NO_RECEIPT_REASONS = frozenset({'no_receipt'})

SHIFT_ACTIVE_STATUSES = frozenset({'open', 'suspended'})

AMOUNT_EPS = Decimal('0.005')
CENT = Decimal('0.01')
_ZERO = Decimal('0')

#: 权限码（V4 / V9 / V6）
PERM_CROSS_STORE = 'retail:return_cross_store'
PERM_OVERRIDE_TENDER = 'retail:override_return_tender'
PERM_NONRETURNABLE = 'retail:return_nonreturnable'

DEFAULT_TENDER_MATRIX = {'no_receipt': ['cash', 'stored_value']}

#: 审批原因码（显式 7 条集合）
REASON_NO_RECEIPT = 'no_receipt'
REASON_CROSS_STORE = 'cross_store'
REASON_OVERRIDE = 'override'
REASON_WINDOW = 'window'
REASON_ITEM_NOT_RETURNABLE = 'item_not_returnable'
REASON_OFFLINE = 'offline'
REASON_TENDER_MATRIX = 'tender_matrix'


class _ReturnAmountError(RetailError):
    """把 guard_support 信封字段映射回 RetailError 既有签名。"""

    def __init__(self, message: str, *, code: str = '', rule: str = '',
                 field_name: Optional[str] = None, details: Any = None):
        merged = dict(details or {})
        if field_name is not None:
            merged.setdefault('field_name', field_name)
        super().__init__(code or 'RETAIL_RETURN_INVALID', message, merged)


def _dec(value: Any, field: str = 'amount') -> Decimal:
    return as_decimal_or_raise(
        value, default=_ZERO, error_cls=_ReturnAmountError,
        message='金额 / 数量格式非法 %s: %r' % (field, value),
        field_name=field, rule='RETAIL_RETURN_INVALID',
        code='RETAIL_RETURN_INVALID')


def _trunc2(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_DOWN)


def _f(value: Decimal) -> float:
    return float(value.quantize(CENT, rounding=ROUND_DOWN))


def _rows(ds: Any, sql: str, params: Sequence[Any],
          table: str) -> List[Dict[str, Any]]:
    return scoped_rows(ds, sql, list(params), table)


def _row(ds: Any, sql: str, params: Sequence[Any],
         table: str) -> Optional[Dict[str, Any]]:
    rows = _rows(ds, sql, params, table)
    return rows[0] if rows else None


def _param_raw(ds: Any, store_id: Any, code: str) -> Optional[str]:
    """读控制参数原值（org / store 作用域优先，缺值回落 default_value）。"""
    raw = read_parameter(
        parameter_data_source(ds), code, None,
        org_id=store_id, empty_as_default=False)
    if raw is None or raw == '':
        return None
    return str(raw)


def _param_bool(ds: Any, store_id: Any, code: str, default: bool = False) -> bool:
    raw = _param_raw(ds, store_id, code)
    if raw is None:
        return default
    return bool(as_bool(raw))


def _param_decimal(ds: Any, store_id: Any, code: str,
                   default: Decimal = _ZERO) -> Decimal:
    raw = _param_raw(ds, store_id, code)
    if raw is None:
        return default
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return default


def _has_permission(code: str, permissions: Optional[Iterable[str]] = None) -> bool:
    """权限判定：显式 permissions 优先；否则读请求上下文用户（含通配 ``*``）。"""
    if permissions is not None:
        codes = set(permissions or [])
        return code in codes or '*' in codes
    try:
        from meta.core.user_context import current_user
        from meta.services.auth_middleware import evaluate_code

        user = current_user() or {}
    except Exception:  # noqa: BLE001 - 无请求上下文
        return False
    if not user:
        return False
    try:
        return bool(evaluate_code(user, code))
    except Exception:  # noqa: BLE001 - 权限实现缺省回落原始列表
        codes = set(user.get('permissions') or [])
        return code in codes or '*' in codes


# ------------------------------------------------------------------ 只读投影
def query_returnable_lines(data_source: Any, store_id: Any = None,
                           original_line_ids: Optional[Sequence[Any]] = None,
                           original_transaction_id: Any = None,
                           transaction_no: Any = None) -> List[Dict[str, Any]]:
    """读可退量投影（D-R81 单一真源）；缺视图返回空列表。"""
    sql = 'SELECT * FROM v_retail_returnable_lines WHERE tenant_id = ?'
    params: List[Any] = [tenant_id()]
    if store_id not in (None, ''):
        sql += ' AND store_id = ?'
        params.append(as_int(store_id))
    if original_transaction_id not in (None, ''):
        sql += ' AND original_transaction_id = ?'
        params.append(as_int(original_transaction_id))
    if transaction_no:
        sql += ' AND receipt_no = ?'
        params.append(str(transaction_no))
    if original_line_ids:
        ids = [as_int(item) for item in original_line_ids if as_int(item)]
        if ids:
            sql += ' AND ' + in_clause('original_line_id', ids)
            params.extend(ids)
    sql += ' ORDER BY original_transaction_id, line_no, original_line_id'
    try:
        rows = data_source.query(sql, params)
    except Exception:  # noqa: BLE001 - 精简夹具缺视图
        return []
    return [dict(row) for row in rows]


def resolve_refund_matrix(data_source: Any, store_id: Any) -> Dict[str, Any]:
    """读 ``retail.refund_tender_matrix`` → 允许集（唯一读处，D-R82）。"""
    raw = _param_raw(data_source, store_id, 'retail.refund_tender_matrix')
    matrix: Dict[str, Any] = dict(DEFAULT_TENDER_MATRIX)
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                matrix = parsed
        except (TypeError, ValueError):
            matrix = dict(DEFAULT_TENDER_MATRIX)
    allowed = matrix.get('no_receipt') or DEFAULT_TENDER_MATRIX['no_receipt']
    return {
        'raw': matrix,
        'no_receipt': [str(item) for item in allowed],
    }


# ------------------------------------------------------------------ 行退款额
def compute_lines(return_type: str, raw_lines: Sequence[Dict[str, Any]],
                  ctx: Dict[str, Any]) -> List[Dict[str, Any]]:
    """行退款额唯一计算（D-R88）；返回含 ``line_refund_amount`` / ``tax_amount`` 的行。

    · 有原单行：常规 = 原行净额 × 本次数量 / 原行数量（尾差随最后清空可退量的
      退货行结清）；``price_adjust`` = 差额（新价 < 原成交价才可退）；
    · 无原单行：``unit_price × quantity``；整单 ≤ ``retail.no_receipt_return_limit``；
    · 税额：按原行税额占净额比例折算，无原单行 0。
    """
    return_type = str(return_type or 'customer').strip()
    returnable = ctx.get('returnable') or {}
    computed: List[Dict[str, Any]] = []
    for index, raw in enumerate(raw_lines or [], start=1):
        raw = dict(raw or {})
        quantity = _dec(raw.get('quantity'), 'quantity')
        if quantity <= _ZERO:
            raise RetailError('RETAIL_RETURN_INVALID', '退货数量必须大于 0',
                              {'line_no': index, 'field_name': 'quantity'})
        original_line_id = as_int(raw.get('original_line_id')) or None
        disposition = str(raw.get('inventory_disposition') or 'restock').strip()
        if disposition not in DISPOSITIONS:
            raise RetailError(
                'RETAIL_RETURN_INVALID', '库存处置非法: %r' % disposition,
                {'line_no': index, 'field_name': 'inventory_disposition'})
        reason_code = str(raw.get('reason_code') or 'other').strip()
        loyalty_ref = raw.get('loyalty_reversal_ref')

        if original_line_id:
            source = returnable.get(original_line_id)
            if not source:
                raise RetailError(
                    'RETAIL_RETURN_INVALID',
                    '原交易行 %s 不在可退投影中' % original_line_id,
                    {'line_no': index, 'original_line_id': original_line_id})
            sold_qty = _dec(source.get('sold_qty'), 'sold_qty')
            returnable_qty = _dec(source.get('returnable_qty'), 'returnable_qty')
            remaining_net = _dec(source.get('remaining_net'), 'remaining_net')
            line_net = _dec(source.get('line_net'), 'line_net')
            if quantity > returnable_qty + AMOUNT_EPS:
                raise RetailError(
                    'RETAIL_RETURN_OVER_RETURN',
                    '原交易行 %s 超退：本次 %s > 可退 %s'
                    % (original_line_id, quantity, returnable_qty),
                    {'line_no': index, 'original_line_id': original_line_id,
                     'quantity': float(quantity),
                     'returnable_qty': float(returnable_qty)})
            original_price = _dec(source.get('unit_price'), 'unit_price')
            if return_type == 'price_adjust':
                new_price = raw.get('unit_price')
                if new_price in (None, ''):
                    new_price = original_price
                diff_unit = original_price - _dec(new_price, 'unit_price')
                if diff_unit <= _ZERO:
                    raise RetailError(
                        'RETAIL_RETURN_INVALID',
                        '改价补单新单价必须低于原成交单价',
                        {'line_no': index, 'field_name': 'unit_price'})
                amount = _trunc2(diff_unit * quantity)
                if amount > remaining_net + AMOUNT_EPS:
                    raise RetailError(
                        'RETAIL_RETURN_OVER_RETURN',
                        '改价补差 %s 超过剩余可退净额 %s' % (amount, remaining_net),
                        {'line_no': index,
                         'original_line_id': original_line_id})
            elif abs(quantity - returnable_qty) <= AMOUNT_EPS:
                amount = _trunc2(remaining_net)
            else:
                if sold_qty <= _ZERO:
                    amount = _trunc2(remaining_net)
                else:
                    amount = _trunc2(line_net * quantity / sold_qty)
                if amount > remaining_net + AMOUNT_EPS:
                    amount = _trunc2(remaining_net)
            if amount < _ZERO:
                amount = _ZERO
            tax_code_id = source.get('tax_code_id')
            tax_amount = _ZERO
            src_tax = _dec(source.get('tax_amount')
                           if source.get('tax_amount') is not None else 0)
            if src_tax and line_net > _ZERO:
                tax_amount = _trunc2(src_tax * amount / line_net)
            item_id = as_int(raw.get('item_id')) or as_int(source.get('item_id'))
            uom_id = as_int(raw.get('uom_id')) or as_int(source.get('uom_id'))
            unit_price = None  # 有原单行不落价快照（D-R81）
        else:
            if return_type != 'damage' and reason_code not in NO_RECEIPT_REASONS:
                if ctx.get('require_original'):
                    raise RetailError(
                        'RETAIL_RETURN_INVALID',
                        '有原单退货每行都必须引用原交易行',
                        {'line_no': index, 'field_name': 'original_line_id'})
            unit_price = _dec(raw.get('unit_price'), 'unit_price')
            if unit_price <= _ZERO:
                raise RetailError(
                    'RETAIL_RETURN_INVALID',
                    '无原单退货行必须提供大于 0 的 unit_price',
                    {'line_no': index, 'field_name': 'unit_price'})
            amount = _trunc2(unit_price * quantity)
            tax_code_id = as_int(raw.get('tax_code_id')) or None
            tax_amount = _ZERO
            item_id = as_int(raw.get('item_id'))
            uom_id = as_int(raw.get('uom_id'))
            if not item_id or not uom_id:
                raise RetailError(
                    'RETAIL_RETURN_INVALID',
                    '退货行缺少商品或单位（item_id / uom_id）',
                    {'line_no': index})
        computed.append({
            'line_no': index,
            'original_line_id': original_line_id,
            'item_id': item_id,
            'uom_id': uom_id,
            'quantity': float(quantity),
            'unit_price': (None if unit_price is None else float(unit_price)),
            'line_refund_amount': _f(amount),
            'tax_code_id': tax_code_id,
            'tax_amount': _f(tax_amount),
            'reason_code': reason_code,
            'inventory_disposition': disposition,
            'loyalty_reversal_ref': loyalty_ref,
        })
    return computed


def needs_approval(return_data: Dict[str, Any], lines: Sequence[Dict[str, Any]],
                   ctx: Dict[str, Any]) -> Dict[str, Any]:
    """需审批集合（显式 7 条，D-R80–D-R89）；不散落在端点。"""
    reasons: List[Dict[str, str]] = []

    def add(code: str, message: str) -> None:
        reasons.append({'code': code, 'message': message})

    if ctx.get('no_receipt'):
        add(REASON_NO_RECEIPT, '无原单退货')
    if ctx.get('cross_store'):
        add(REASON_CROSS_STORE, '跨店退货')
    if str(return_data.get('refund_tender_mode') or '') == 'override':
        add(REASON_OVERRIDE, '指定退款方式（override）')
    if not ctx.get('window_ok', True):
        add(REASON_WINDOW, '超出退货 / 价保期限')
    nonreturnable = ctx.get('nonreturnable_items') or []
    if nonreturnable:
        add(REASON_ITEM_NOT_RETURNABLE,
            '商品不可退: %s' % ','.join(str(i) for i in nonreturnable))
    if ctx.get('is_offline'):
        add(REASON_OFFLINE, '离线退货')
    if ctx.get('tender_matrix_violation'):
        add(REASON_TENDER_MATRIX, '退款支付方式超出允许集')
    return {'required': bool(reasons), 'reasons': reasons}


# ------------------------------------------------------------------ 服务
class RetailReturnService:
    """POS 退货：建单 / 审批 / 过账 / 冲正（只写退货两表 + 支付退款行）。"""

    def __init__(self, data_source: Any, permissions: Optional[Iterable[str]] = None):
        self.ds = data_source
        self.permissions = permissions

    # ------------------------------------------------------------ 读 / 辅助
    def get_return(self, return_id: Any) -> Optional[Dict[str, Any]]:
        return _row(self.ds, 'SELECT * FROM %s WHERE id = ? AND tenant_id = ?'
                    % RETURN_TABLE, [return_id, tenant_id()], RETURN_TABLE)

    def require_return(self, return_id: Any) -> Dict[str, Any]:
        row = self.get_return(return_id)
        if row is None:
            raise RetailError('RETAIL_RETURN_NOT_FOUND',
                              'POS 退货单不存在: %s' % return_id,
                              {'return_id': return_id})
        return row

    def find_by_offline_key(self, store_id: Any, device_id: Any,
                            local_seq: Any) -> Optional[Dict[str, Any]]:
        return _row(
            self.ds,
            'SELECT * FROM %s WHERE store_id = ? AND device_id = ? '
            'AND local_seq = ? AND tenant_id = ?' % RETURN_TABLE,
            [as_int(store_id), str(device_id or ''), as_int(local_seq),
             tenant_id()], RETURN_TABLE)

    def list_lines(self, return_id: Any) -> List[Dict[str, Any]]:
        return _rows(
            self.ds,
            'SELECT * FROM %s WHERE retail_return_id = ? AND tenant_id = ? '
            'ORDER BY line_no, id' % LINE_TABLE,
            [return_id, tenant_id()], LINE_TABLE)

    def payment_summary(self, return_id: Any) -> List[Dict[str, Any]]:
        """逐 tender 退款汇总（只读视图 ``v_retail_return_payment_summary``）。"""
        sql = ('SELECT * FROM v_retail_return_payment_summary '
               'WHERE retail_return_id = ? AND tenant_id = ? '
               'ORDER BY tender_type')
        try:
            rows = self.ds.query(sql, [return_id, tenant_id()])
        except Exception:  # noqa: BLE001 - 精简夹具缺视图
            rows = _rows(
                self.ds,
                "SELECT retail_return_id, tender_type, COUNT(*) AS payment_count, "
                "SUM(amount) AS refund_amount, tenant_id FROM %s "
                "WHERE retail_return_id = ? AND direction = 'out' "
                "AND status = 'registered' AND tenant_id = ? "
                "GROUP BY retail_return_id, tender_type, tenant_id"
                % PAYMENT_TABLE,
                [return_id, tenant_id()], PAYMENT_TABLE)
        return [dict(row) for row in rows]

    def list_out_payments(self, return_id: Any) -> List[Dict[str, Any]]:
        return posting.find_existing_payments(self.ds, return_id)

    def _has(self, code: str) -> bool:
        return _has_permission(code, self.permissions)

    def _transition(self, return_id: Any, to_status: str,
                    actor: Optional[str] = None) -> Dict[str, Any]:
        """按 YAML `transitions` 声明校验状态迁移；CAS 语义不变。"""
        from meta.core.transition_engine import load_transitions

        row = self.require_return(return_id)
        current = str(row.get('status') or '').strip()
        if current == to_status:
            return row
        declared = load_transitions().get('retail_return', ())
        allowed = any(
            str(current) in tuple(t.from_states)
            and str(t.to_state) == str(to_status)
            for t in declared)
        if not allowed:
            raise RetailError(
                'RETAIL_RETURN_STATE_INVALID',
                '退货单 %s 处于 %s，不能转为 %s' % (return_id, current, to_status),
                {'return_id': return_id, 'status': current,
                 'target_status': to_status})
        self.ds.update(RETURN_TABLE, return_id,
                       {'status': to_status, 'updated_by': actor})
        return self.require_return(return_id)

    def _content_key(self, header: Dict[str, Any],
                     lines: Sequence[Dict[str, Any]],
                     payments: Sequence[Dict[str, Any]]) -> str:
        """幂等键内容指纹（重复键内容比对，A 类 CONFLICT 判定）。"""
        payload = {
            'original_transaction_id':
                as_int(header.get('original_transaction_id')) or None,
            'return_type': str(header.get('return_type') or 'customer'),
            'refund_tender_mode':
                str(header.get('refund_tender_mode') or 'same_as_original'),
            'is_offline': bool(as_bool(header.get('is_offline'))),
            'refund_total': round(float(header.get('refund_total') or 0), 2),
            'lines': sorted([
                {
                    'original_line_id': as_int(line.get('original_line_id')) or None,
                    'item_id': as_int(line.get('item_id')),
                    'quantity': round(float(line.get('quantity') or 0), 4),
                    'reason_code': str(line.get('reason_code') or 'other'),
                    'inventory_disposition':
                        str(line.get('inventory_disposition') or 'restock'),
                    'unit_price': (None if line.get('unit_price') in (None, '')
                                   else round(float(line.get('unit_price')), 2)),
                    'line_refund_amount':
                        round(float(line.get('line_refund_amount') or 0), 2),
                } for line in lines or []],
                key=lambda item: (item['original_line_id'] or 0,
                                  item['item_id'], item['quantity'])),
        }
        return json.dumps(payload, sort_keys=True, ensure_ascii=False)

    def _stored_content_key(self, row: Dict[str, Any]) -> str:
        header = row
        if row.get('refund_total') in (None, ''):
            lines = self.list_lines(row.get('id'))
            header = dict(row)
            header['refund_total'] = sum(
                float(line.get('line_refund_amount') or 0) for line in lines)
        lines = self.list_lines(row.get('id'))
        return self._content_key(header, lines, [])

    # ------------------------------------------------------------ 校验辅助
    def _profile(self, store_id: Any) -> Dict[str, Any]:
        row = _row(self.ds,
                   'SELECT * FROM %s WHERE location_id = ? AND tenant_id = ?'
                   % PROFILE_TABLE, [as_int(store_id), tenant_id()], PROFILE_TABLE)
        if row is None:
            raise RetailError('STORE_PROFILE_MISSING',
                              '门店 %s 未配置经营属性' % store_id,
                              {'store_id': store_id})
        return row

    def _shift(self, shift_id: Any, store_id: Any, is_offline: bool,
               allow_offline: bool) -> Dict[str, Any]:
        row = _row(self.ds,
                   'SELECT * FROM %s WHERE id = ? AND tenant_id = ?'
                   % SHIFT_TABLE, [as_int(shift_id), tenant_id()], SHIFT_TABLE)
        if row is None:
            raise RetailError('RETAIL_RETURN_SHIFT_NOT_FOUND',
                              '班次不存在: %s' % shift_id,
                              {'shift_id': shift_id})
        if as_int(row.get('store_id')) != as_int(store_id):
            raise RetailError('RETAIL_RETURN_SHIFT_MISMATCH',
                              '班次 %s 不属于门店 %s' % (shift_id, store_id),
                              {'shift_id': shift_id, 'store_id': store_id})
        status = str(row.get('status') or '').strip()
        if status not in SHIFT_ACTIVE_STATUSES:
            if not (is_offline and allow_offline):
                raise RetailError(
                    'RETAIL_RETURN_SHIFT_CLOSED',
                    '班次 %s 状态为 %s，不能退货' % (shift_id, status),
                    {'shift_id': shift_id, 'status': status})
        return row

    def _register(self, register_id: Any, store_id: Any) -> None:
        try:
            rows = self.ds.query(
                'SELECT id, store_id FROM %s WHERE id = ? AND tenant_id = ?'
                % REGISTER_TABLE, [as_int(register_id), tenant_id()])
        except Exception:  # noqa: BLE001 - 精简夹具缺表
            return
        if rows and as_int(rows[0].get('store_id')) != as_int(store_id):
            raise RetailError(
                'RETAIL_RETURN_REGISTER_MISMATCH',
                '收银台 %s 不属于门店 %s' % (register_id, store_id),
                {'register_id': register_id, 'store_id': store_id})

    def _original_transaction(self, transaction_id: Any) -> Dict[str, Any]:
        row = _row(self.ds,
                   'SELECT * FROM %s WHERE id = ? AND tenant_id = ?'
                   % TXN_TABLE, [as_int(transaction_id), tenant_id()], TXN_TABLE)
        if row is None:
            raise RetailError('RETAIL_RETURN_ORIGINAL_NOT_FOUND',
                              '原交易不存在: %s' % transaction_id,
                              {'original_transaction_id': transaction_id})
        if str(row.get('status') or '').strip() != 'posted':
            raise RetailError(
                'RETAIL_RETURN_ORIGINAL_NOT_POSTED',
                '原交易 %s 状态为 %s，仅 posted 可退货'
                % (transaction_id, row.get('status')),
                {'original_transaction_id': transaction_id,
                 'status': row.get('status')})
        return row

    def _nonreturnable_items(self, item_ids: Sequence[Any]) -> List[int]:
        ids = sorted({as_int(i) for i in item_ids if as_int(i)})
        if not ids:
            return []
        sql = ('SELECT id, is_returnable FROM %s WHERE tenant_id = ? AND %s'
               % (ITEM_TABLE, in_clause('id', ids)))
        try:
            rows = self.ds.query(sql, [tenant_id()] + ids)
        except Exception:  # noqa: BLE001 - 夹具缺 is_returnable 列
            return []
        bad: List[int] = []
        for row in rows:
            value = row.get('is_returnable')
            if value is not None and not bool(as_bool(value)):
                bad.append(as_int(row.get('id')))
        return bad

    def _original_payments(self, transaction_id: Any) -> List[Dict[str, Any]]:
        if not transaction_id:
            return []
        return _rows(
            self.ds,
            'SELECT * FROM %s WHERE transaction_id = ? AND direction = ? '
            'AND status = ? AND tenant_id = ? ORDER BY line_no, id'
            % PAYMENT_TABLE,
            [as_int(transaction_id), 'in', 'registered', tenant_id()],
            PAYMENT_TABLE)

    def _refunded_for_payment(self, original_payment_id: Any) -> Decimal:
        rows = _rows(
            self.ds,
            "SELECT amount FROM %s WHERE original_payment_id = ? "
            "AND direction = 'out' AND status = 'registered' AND tenant_id = ?"
            % PAYMENT_TABLE, [as_int(original_payment_id), tenant_id()],
            PAYMENT_TABLE)
        return sum((_dec(row.get('amount')) for row in rows), _ZERO)

    def _validate_payments(self, mode: str, raw_payments: Sequence[Any],
                           refund_total: Decimal,
                           original_txn_id: Optional[Any],
                           matrix: Dict[str, Any],
                           is_no_receipt: bool) -> Dict[str, Any]:
        """V9 退款矩阵 + 三账相等；返回 ``{payments, tender_violation}``。"""
        original_payments = {as_int(p.get('id')): p
                             for p in self._original_payments(original_txn_id)}
        normalized: List[Dict[str, Any]] = []
        if not raw_payments and mode == 'same_as_original':
            if not original_txn_id:
                raise RetailError(
                    'RETAIL_RETURN_TENDER_REQUIRED',
                    '无原单退货必须显式提供退款支付行',
                    {'field_name': 'payments'})
            remaining = refund_total
            for oid in sorted(original_payments):
                orig = original_payments[oid]
                orig_amount = _dec(orig.get('amount'))
                refunded = self._refunded_for_payment(oid)
                capacity = orig_amount - refunded
                if capacity <= _ZERO:
                    continue
                take = min(capacity, remaining)
                if take > _ZERO:
                    normalized.append({
                        'original_payment_id': oid,
                        'tender_type': str(orig.get('tender_type') or ''),
                        'amount': _f(take),
                    })
                    remaining -= take
                if remaining <= AMOUNT_EPS:
                    break
            if remaining > AMOUNT_EPS:
                raise RetailError(
                    'RETAIL_RETURN_REFUND_EXCEEDS_ORIGINAL',
                    '退款额超过原支付可退金额：剩余 %s' % remaining,
                    {'field_name': 'refund_total'})
        else:
            for index, raw in enumerate(raw_payments or [], start=1):
                raw = dict(raw or {})
                amount = _dec(raw.get('amount'), 'payments[%s].amount' % index)
                if amount <= _ZERO:
                    raise RetailError('RETAIL_RETURN_INVALID',
                                      '退款支付金额必须大于 0',
                                      {'field_name': 'payments'})
                normalized.append({
                    'original_payment_id':
                        as_int(raw.get('original_payment_id')) or None,
                    'tender_type': str(raw.get('tender_type') or '').strip(),
                    'amount': _f(amount),
                })
            total = sum((_dec(p['amount']) for p in normalized), _ZERO)
            if abs(total - refund_total) > AMOUNT_EPS:
                raise RetailError(
                    'RETAIL_RETURN_AMOUNT_MISMATCH',
                    '头 / 行 / 支付三账不等：refund_total=%s ≠ Σ支付=%s'
                    % (refund_total, total),
                    {'refund_total': float(refund_total),
                     'payment_total': float(total)})

        if mode == 'same_as_original':
            for payment in normalized:
                oid = payment.get('original_payment_id')
                if not oid or oid not in original_payments:
                    raise RetailError(
                        'RETAIL_RETURN_TENDER_MISMATCH',
                        '原路退款必须引用原交易支付行: %r' % oid,
                        {'original_payment_id': oid})
                orig = original_payments[oid]
                if str(orig.get('tender_type') or '') != payment['tender_type']:
                    raise RetailError(
                        'RETAIL_RETURN_TENDER_MISMATCH',
                        '原路退款支付方式必须与原支付行一致',
                        {'original_payment_id': oid})
                orig_amount = _dec(orig.get('amount'))
                refunded = self._refunded_for_payment(oid)
                if (_dec(payment['amount']) + refunded
                        > orig_amount + AMOUNT_EPS):
                    raise RetailError(
                        'RETAIL_RETURN_REFUND_EXCEEDS_ORIGINAL',
                        '原支付行 %s 累计退款超过原支付金额' % oid,
                        {'original_payment_id': oid})
        elif mode == 'override':
            if not self._has(PERM_OVERRIDE_TENDER):
                raise RetailError(
                    'RETAIL_RETURN_FORBIDDEN',
                    '指定退款方式需要权限 %s' % PERM_OVERRIDE_TENDER,
                    {'required_permission': PERM_OVERRIDE_TENDER})
            for payment in normalized:
                if not payment.get('tender_type'):
                    raise RetailError('RETAIL_RETURN_INVALID',
                                      'override 退款行必须给出 tender_type',
                                      {'field_name': 'payments'})
        else:
            raise RetailError('RETAIL_RETURN_INVALID',
                              '退款方式非法: %r' % mode,
                              {'field_name': 'refund_tender_mode'})

        tender_violation = False
        if is_no_receipt:
            allowed = set(matrix.get('no_receipt') or [])
            for payment in normalized:
                if payment.get('original_payment_id'):
                    raise RetailError(
                        'RETAIL_RETURN_INVALID',
                        '无原单退货退款行不得引用原支付行',
                        {'field_name': 'payments'})
                if payment.get('tender_type') not in allowed:
                    tender_violation = True
        return {'payments': normalized, 'tender_violation': tender_violation}

    def _signature(self, original_txn_id: Any, return_type: Any,
                   mode: Any, is_offline: Any,
                   lines: Sequence[Dict[str, Any]]) -> str:
        payload = {
            'original_transaction_id': as_int(original_txn_id) or None,
            'return_type': str(return_type or 'customer'),
            'refund_tender_mode': str(mode or 'same_as_original'),
            'is_offline': bool(as_bool(is_offline)),
            'lines': sorted([
                {
                    'original_line_id': as_int(line.get('original_line_id')) or None,
                    'item_id': as_int(line.get('item_id')),
                    'quantity': round(float(line.get('quantity') or 0), 4),
                } for line in lines or []],
                key=lambda item: (item['original_line_id'] or 0,
                                  item['item_id'], item['quantity'])),
        }
        return json.dumps(payload, sort_keys=True, ensure_ascii=False)

    def _receipt(self, row: Dict[str, Any], duplicate: bool,
                 approval_required: Optional[bool] = None,
                 reasons: Optional[List[Dict[str, str]]] = None,
                 returnable_lines: Optional[List[Dict[str, Any]]] = None
                 ) -> Dict[str, Any]:
        info = {
            'return_id': row.get('id'),
            'return_no': row.get('return_no'),
            'status': row.get('status'),
            'approval_required': (approval_required
                                  if approval_required is not None else False),
            'approval_task_id': row.get('approval_request_id'),
            'approval_request_id': row.get('approval_request_id'),
            'reasons': reasons or [],
            'refund_total': float(row.get('refund_total') or 0),
            'returnable_lines': returnable_lines or [],
            'duplicate': duplicate,
            'return': row,
        }
        return info

    # ------------------------------------------------------------ 建单
    def create_return(self, payload: Dict[str, Any],
                      actor: Optional[str] = None) -> Dict[str, Any]:
        """建单：V1–V11 校验 + ``compute_lines`` + ``needs_approval``。"""
        payload = dict(payload or {})
        store_id = as_int(payload.get('store_id'))
        register_id = as_int(payload.get('register_id'))
        shift_id = as_int(payload.get('shift_id'))
        local_seq = as_int(payload.get('local_seq'))
        device_id = str(payload.get('device_id') or '').strip()
        is_offline = bool(as_bool(payload.get('is_offline')))
        for field_name, value in (
                ('store_id', store_id), ('register_id', register_id),
                ('shift_id', shift_id), ('local_seq', local_seq)):
            if not value:
                raise RetailError('RETAIL_RETURN_REQUIRED_FIELD',
                                  '缺少必填字段: %s' % field_name,
                                  {'field_name': field_name})

        # 设备号可回填自收银台
        if not device_id:
            try:
                rows = self.ds.query(
                    'SELECT device_id FROM %s WHERE id = ? AND tenant_id = ?'
                    % REGISTER_TABLE, [register_id, tenant_id()])
            except Exception:  # noqa: BLE001 - 夹具缺表
                rows = []
            if rows:
                device_id = str(rows[0].get('device_id') or '').strip()
        if not device_id:
            raise RetailError('RETAIL_RETURN_REQUIRED_FIELD',
                              '缺少必填字段: device_id',
                              {'field_name': 'device_id'})

        raw_lines = list(payload.get('lines') or [])
        if not raw_lines:
            raise RetailError('RETAIL_RETURN_REQUIRED_FIELD',
                              '退货单至少需要一行',
                              {'field_name': 'lines'})
        return_type = str(payload.get('return_type') or 'customer').strip()
        if return_type not in RETURN_TYPES:
            raise RetailError('RETAIL_RETURN_INVALID',
                              '退货类型非法: %r' % return_type,
                              {'field_name': 'return_type'})
        mode = str(payload.get('refund_tender_mode')
                   or 'same_as_original').strip()
        if mode not in TENDER_MODES:
            raise RetailError('RETAIL_RETURN_INVALID',
                              '退款方式非法: %r' % mode,
                              {'field_name': 'refund_tender_mode'})
        original_txn_id = as_int(payload.get('original_transaction_id')) or None

        # V2 幂等：唯一键命中 → 内容一致回放原单，不一致 CONFLICT
        existing = self.find_by_offline_key(store_id, device_id, local_seq)
        if existing is not None:
            stored_lines = self.list_lines(existing.get('id'))
            new_sig = self._signature(original_txn_id, return_type, mode,
                                      is_offline, raw_lines)
            old_sig = self._signature(
                existing.get('original_transaction_id'),
                existing.get('return_type'),
                existing.get('refund_tender_mode'),
                existing.get('is_offline'), stored_lines)
            if new_sig != old_sig:
                raise RetailError(
                    'RETAIL_RETURN_IDEMPOTENCY_CONFLICT',
                    '幂等键 (%s, %s, %s) 已存在但内容不一致'
                    % (store_id, device_id, local_seq),
                    {'store_id': store_id, 'device_id': device_id,
                     'local_seq': local_seq})
            return self._receipt(existing, duplicate=True)

        # 离线动作白名单矩阵：先于离线总开关门禁（矩阵外即拒，顺序固定）
        if is_offline:
            original_context = None
            if original_txn_id:
                try:
                    original_context = _row(
                        self.ds,
                        'SELECT id, store_id, status FROM %s '
                        'WHERE id = ? AND tenant_id = ?' % TXN_TABLE,
                        [original_txn_id, tenant_id()], TXN_TABLE)
                except Exception:  # noqa: BLE001 - 夹具缺表按无原单上下文
                    original_context = None
            RetailOfflinePolicy.assert_return(
                self.ds,
                dict(payload, return_type=return_type, refund_tender_mode=mode),
                store_id=store_id, original_transaction=original_context,
                actor=actor)

        # V1 上下文：门店属性 / 班次归属 / 营业日（不读入参）
        profile = self._profile(store_id)
        allow_offline = _param_bool(
            self.ds, store_id, 'retail.allow_offline_return', False)
        if is_offline and not allow_offline:
            raise RetailError(
                'RETAIL_RETURN_OFFLINE_FORBIDDEN',
                '门店 %s 未开启离线退货（retail.allow_offline_return=false）'
                % store_id, {'store_id': store_id})
        self._register(register_id, store_id)
        self._shift(shift_id, store_id, is_offline, allow_offline)
        occurred_at = str(payload.get('occurred_at') or '').strip() or now()
        business_date = resolve_business_date(
            occurred_at, profile.get('day_cutoff_time'))
        operated_by = as_int(payload.get('operated_by_employee_id'))

        # V3 原单
        original_store_id = None
        original_txn = None
        if original_txn_id:
            original_txn = self._original_transaction(original_txn_id)
            original_store_id = as_int(original_txn.get('store_id'))
        is_no_receipt = original_txn_id is None

        # V4 跨店：开关 + 权限 + 审计（审计由 action_executor 落）
        cross_store = bool(original_store_id
                           and original_store_id != store_id)
        if cross_store:
            if not _param_bool(self.ds, store_id,
                               'retail.return.cross_store', False):
                raise RetailError(
                    'RETAIL_RETURN_CROSS_STORE_DISABLED',
                    '门店 %s 未开启跨店退货（retail.return.cross_store=false）'
                    % store_id,
                    {'store_id': store_id, 'original_store_id': original_store_id})
            if not self._has(PERM_CROSS_STORE):
                raise RetailError(
                    'RETAIL_RETURN_FORBIDDEN',
                    '跨店退货需要权限 %s' % PERM_CROSS_STORE,
                    {'required_permission': PERM_CROSS_STORE})

        # V7 可退量投影（D-R81）
        returnable_rows = []
        returnable_map: Dict[int, Dict[str, Any]] = {}
        if original_txn_id:
            returnable_rows = query_returnable_lines(
                self.ds, original_transaction_id=original_txn_id)
            returnable_map = {as_int(row.get('original_line_id')): row
                              for row in returnable_rows}
            for index, raw in enumerate(raw_lines, start=1):
                if not as_int((raw or {}).get('original_line_id')):
                    raise RetailError(
                        'RETAIL_RETURN_INVALID',
                        '有原单退货每行都必须引用原交易行（第 %s 行）' % index,
                        {'line_no': index, 'field_name': 'original_line_id'})
        else:
            for index, raw in enumerate(raw_lines, start=1):
                raw = dict(raw or {})
                if as_int(raw.get('original_line_id')):
                    raise RetailError(
                        'RETAIL_RETURN_INVALID',
                        '无原单退货不得引用原交易行（第 %s 行）' % index,
                        {'line_no': index, 'field_name': 'original_line_id'})
                if str(raw.get('reason_code') or '') not in NO_RECEIPT_REASONS:
                    raise RetailError(
                        'RETAIL_RETURN_INVALID',
                        '无原单退货每行 reason_code 必须为 no_receipt（第 %s 行）'
                        % index,
                        {'line_no': index, 'field_name': 'reason_code'})

        # V8 行金额唯一计算
        lines = compute_lines(return_type, raw_lines, {
            'returnable': returnable_map,
            'require_original': bool(original_txn_id),
        })
        refund_total = sum((_dec(line['line_refund_amount']) for line in lines),
                           _ZERO)
        # 同一原行多行合计也不得超可退量
        per_origin: Dict[int, Decimal] = {}
        for line in lines:
            oid = line.get('original_line_id')
            if not oid:
                continue
            per_origin[oid] = per_origin.get(oid, _ZERO) + _dec(line['quantity'])
        for oid, qty in per_origin.items():
            source = returnable_map.get(oid) or {}
            returnable_qty = _dec(source.get('returnable_qty'))
            if qty > returnable_qty + AMOUNT_EPS:
                raise RetailError(
                    'RETAIL_RETURN_OVER_RETURN',
                    '原交易行 %s 超退：本次合计 %s > 可退 %s'
                    % (oid, qty, returnable_qty),
                    {'original_line_id': oid})

        # V10 无单例外：额度上限
        if is_no_receipt:
            limit = _param_decimal(
                self.ds, store_id, 'retail.no_receipt_return_limit', _ZERO)
            if limit <= _ZERO:
                raise RetailError(
                    'RETAIL_RETURN_NO_RECEIPT_FORBIDDEN',
                    '门店 %s 禁止无原单退货（retail.no_receipt_return_limit=0）'
                    % store_id, {'store_id': store_id})
            if refund_total > limit + AMOUNT_EPS:
                raise RetailError(
                    'RETAIL_RETURN_NO_RECEIPT_LIMIT',
                    '无原单退货金额 %s 超过上限 %s'
                    % (refund_total, limit),
                    {'refund_total': float(refund_total),
                     'limit': float(limit)})

        # V9 退款矩阵
        matrix = resolve_refund_matrix(self.ds, store_id)
        payment_check = self._validate_payments(
            mode, payload.get('payments') or [], refund_total,
            original_txn_id, matrix, is_no_receipt)

        # V5 期限 / 价保（超窗进审批集合，不直接拒；D-R94 单源：
        # 直接读 v_retail_returnable_lines 的 window_ok / price_adjust_window_ok）
        window_ok = True
        if original_txn_id and returnable_map:
            sample = next(iter(returnable_map.values()))
            flag_key = ('price_adjust_window_ok'
                        if return_type == 'price_adjust' else 'window_ok')
            flag = sample.get(flag_key)
            if flag is not None:
                window_ok = bool(as_int(flag))

        # V6 商品可退
        nonreturnable = self._nonreturnable_items(
            [line.get('item_id') for line in lines])

        # V11 处置 + 需审批集合（显式 7 条）
        exchange_txn_id = as_int(payload.get('exchange_transaction_id')) or None
        if exchange_txn_id:
            taken = _row(
                self.ds,
                'SELECT id FROM %s WHERE exchange_transaction_id = ? '
                'AND tenant_id = ?' % RETURN_TABLE,
                [exchange_txn_id, tenant_id()], RETURN_TABLE)
            if taken:
                raise RetailError(
                    'RETAIL_RETURN_EXCHANGE_CONFLICT',
                    '换货新交易 %s 已被退货单 %s 占用'
                    % (exchange_txn_id, taken.get('id')),
                    {'exchange_transaction_id': exchange_txn_id})

        header_for_approval = {'refund_tender_mode': mode}
        decision = needs_approval(header_for_approval, lines, {
            'no_receipt': is_no_receipt,
            'cross_store': cross_store,
            'window_ok': window_ok,
            'nonreturnable_items': nonreturnable,
            'is_offline': is_offline,
            'tender_matrix_violation': payment_check['tender_violation'],
        })
        approval_required = bool(decision['required']) or is_offline
        status = STATUS_PENDING if approval_required else STATUS_APPROVED

        stamp = now()
        return_no = str(payload.get('return_no') or '').strip() or (
            'RT-%s-%s-%s' % (store_id, date_key(business_date).replace('-', ''),
                             local_seq))
        header_values = {
            'store_id': store_id,
            'original_store_id': original_store_id,
            'register_id': register_id,
            'shift_id': shift_id,
            'business_date': business_date,
            'return_no': return_no,
            'device_id': device_id,
            'local_seq': local_seq,
            'original_transaction_id': original_txn_id,
            'return_type': return_type,
            'status': status,
            'refund_tender_mode': mode,
            'refund_total': _f(refund_total),
            'approval_request_id': None,
            'exchange_transaction_id': exchange_txn_id,
            'reversal_of_return_id': None,
            'is_offline': 1 if is_offline else 0,
            'occurred_at': occurred_at,
            'submitted_at': stamp,
            'operated_by_employee_id': operated_by,
            'created_at': stamp,
            'created_by': actor,
            'tenant_id': tenant_id(),
        }
        with transaction_scope(self.ds):
            return_id = self.ds.insert(RETURN_TABLE, header_values)
            for line in lines:
                self.ds.insert(LINE_TABLE, dict(
                    line, retail_return_id=return_id, created_at=stamp,
                    created_by=actor, tenant_id=tenant_id()))
            if approval_required:
                self._ensure_approval_task(
                    return_id, actor,
                    policy_snapshot=self._policy_snapshot_for(return_id),
                    strict=True)
        row = self.require_return(return_id)
        log_retail_event(
            self.ds, object_type='retail_return', object_id=return_id,
            action='create', actor=actor, device_id=device_id,
            register_id=register_id, store_id=store_id,
            after={'status': row.get('status'),
                   'refund_total': _f(refund_total),
                   'return_type': return_type,
                   'approval_required': approval_required},
            reason_code=(decision['reasons'][0]
                         if decision.get('reasons') else None),
            approval_ref=row.get('approval_request_id'),
            extra={'reasons': decision.get('reasons') or [],
                   'original_transaction_id': original_txn_id})
        receipt = self._receipt(
            row, duplicate=False, approval_required=approval_required,
            reasons=decision['reasons'], returnable_lines=returnable_rows)
        receipt['payments'] = payment_check['payments']
        return receipt

    # ------------------------------------------------------------ 审批任务（D-R103）
    def _policy_snapshot_for(self, return_id: Any) -> Optional[Dict[str, Any]]:
        try:
            from meta.services.document_approval_gate import (
                resolve_submit_policy,
            )
            outcome = resolve_submit_policy(
                self.ds, 'retail_return', return_id)
            return (outcome.get('policy_snapshot')
                    if outcome.get('required') else None)
        except Exception:  # noqa: BLE001 - 业务规则需审时不依赖策略配置
            return None

    def _ensure_approval_task(self, return_id: Any, actor: Optional[str],
                              *, policy_snapshot: Optional[Dict[str, Any]] = None,
                              strict: bool = True) -> Optional[str]:
        """同事务创建审批任务并回写 ``approval_request_id=tasks.id``（幂等）。"""
        row = self.require_return(return_id)
        existing = row.get('approval_request_id')
        if existing not in (None, ''):
            return str(existing)
        from meta.services.approval_task_service import ApprovalTaskService
        try:
            task_id = ApprovalTaskService(self.ds).create_task(
                'retail_return', return_id, policy_snapshot=policy_snapshot,
                actor=str(actor or ''),
                origin_key='retail_return:%s:approval' % return_id)
        except Exception as error:  # noqa: BLE001 - 建任务失败须回滚业务事务
            if strict:
                raise RetailError(
                    'RETAIL_RETURN_APPROVAL_TASK_FAILED',
                    '退货单 %s 审批任务创建失败: %s' % (return_id, error),
                    {'return_id': return_id}) from error
            return None
        if not task_id:
            if strict:
                raise RetailError(
                    'RETAIL_RETURN_APPROVAL_TASK_FAILED',
                    '退货单 %s 审批任务创建失败（D-R103）' % return_id,
                    {'return_id': return_id})
            return None
        task_id = str(task_id)
        self.ds.update(RETURN_TABLE, return_id, {
            'approval_request_id': task_id,
            'updated_by': actor,
        })
        return task_id

    def _close_approval_tasks(self, return_id: Any, status: str,
                              actor: Optional[str]) -> None:
        """审批决策后关闭未结审批任务（同事务；重复调用幂等）。"""
        from meta.services.approval_task_service import ApprovalTaskService
        ApprovalTaskService(self.ds).close_open_tasks(
            'retail_return', return_id, status=status,
            actor=str(actor or ''))

    # ------------------------------------------------------------ 审批通道
    def submit_approval(self, return_id: Any,
                        payload: Dict[str, Any] = None,
                        actor: Optional[str] = None) -> Dict[str, Any]:
        """提交审批：``draft → pending_approval``（命中策略建待办，同 promotion 范式）。"""
        payload = dict(payload or {})
        row = self.require_return(return_id)
        status = str(row.get('status') or '').strip()
        if status in (STATUS_PENDING, STATUS_APPROVED, STATUS_POSTED):
            existing_task_id = row.get('approval_request_id')
            task_id = (str(existing_task_id)
                       if existing_task_id not in (None, '') else None)
            if status == STATUS_PENDING and not task_id:
                with transaction_scope(self.ds):
                    task_id = self._ensure_approval_task(
                        return_id, actor,
                        policy_snapshot=self._policy_snapshot_for(return_id),
                        strict=True)
                row = self.require_return(return_id)
            return {'return': row, 'required': status == STATUS_PENDING,
                    'task_id': task_id,
                    'already_approved':
                        status in (STATUS_APPROVED, STATUS_POSTED)}
        if status != STATUS_DRAFT:
            raise RetailError(
                'RETAIL_RETURN_STATE_INVALID',
                '退货单 %s 处于 %s，不能提交审批' % (return_id, status),
                {'return_id': return_id, 'status': status})
        task_id = None
        with transaction_scope(self.ds):
            row = self._transition(return_id, STATUS_PENDING, actor=actor)
            try:
                from meta.services.document_approval_gate import (
                    DocumentApprovalGateError, resolve_submit_policy,
                )
                try:
                    outcome = resolve_submit_policy(self.ds, 'retail_return',
                                                    return_id)
                except DocumentApprovalGateError as error:
                    raise RetailError(
                        'RETAIL_RETURN_APPROVAL_RESOLVE_FAILED', str(error),
                        {'return_id': return_id}) from error
                if outcome.get('required'):
                    task_id = self._ensure_approval_task(
                        return_id, actor,
                        policy_snapshot=outcome.get('policy_snapshot'),
                        strict=True)
                else:
                    row = self._transition(return_id, STATUS_APPROVED,
                                           actor=actor)
            except RetailError:
                raise
            except Exception as error:  # noqa: BLE001 - 审批任务失败整体回滚
                raise RetailError(
                    'RETAIL_RETURN_APPROVAL_TASK_FAILED',
                    '退货单 %s 审批任务创建失败: %s' % (return_id, error),
                    {'return_id': return_id}) from error
        log_retail_event(
            self.ds, object_type='retail_return', object_id=return_id,
            action='submit_approval', actor=actor,
            device_id=row.get('device_id'), register_id=row.get('register_id'),
            store_id=row.get('store_id'), before={'status': status},
            after={'status': row.get('status')}, approval_ref=task_id,
            reason_code='submit_approval')
        return {'return': row,
                'required': str(row.get('status')) == STATUS_PENDING,
                'task_id': task_id,
                'already_approved': str(row.get('status')) == STATUS_APPROVED}

    def approve(self, return_id: Any, payload: Dict[str, Any] = None,
                actor: Optional[str] = None) -> Dict[str, Any]:
        """审批通过：``pending_approval → approved``。"""
        payload = dict(payload or {})
        row = self.require_return(return_id)
        status = str(row.get('status') or '').strip()
        if status in (STATUS_APPROVED, STATUS_POSTED):
            return {'return': row, 'already_approved': True}
        if status != STATUS_PENDING:
            raise RetailError(
                'RETAIL_RETURN_STATE_INVALID',
                '退货单 %s 处于 %s，不能审批通过' % (return_id, status),
                {'return_id': return_id, 'status': status})
        lines = self.list_lines(return_id)
        bad_items = self._nonreturnable_items(
            [line.get('item_id') for line in lines])
        if bad_items and not self._has(PERM_NONRETURNABLE):
            raise RetailError(
                'RETAIL_RETURN_FORBIDDEN',
                '不可退商品退货审批需要权限 %s' % PERM_NONRETURNABLE,
                {'required_permission': PERM_NONRETURNABLE})
        raw_request_id = payload.get('approval_request_id')
        approval_request_id = (str(raw_request_id)
                               if raw_request_id not in (None, '') else None)
        with transaction_scope(self.ds):
            if approval_request_id:
                self.ds.update(RETURN_TABLE, return_id, {
                    'approval_request_id': approval_request_id,
                    'updated_by': actor,
                })
            row = self._transition(return_id, STATUS_APPROVED, actor=actor)
            self._close_approval_tasks(return_id, 'done', actor)
        log_retail_event(
            self.ds, object_type='retail_return', object_id=return_id,
            action='approve', actor=actor,
            device_id=row.get('device_id'),
            register_id=row.get('register_id'), store_id=row.get('store_id'),
            before={'status': status}, after={'status': STATUS_APPROVED},
            reason_code='approval',
            approval_ref=row.get('approval_request_id'))
        return {'return': row, 'already_approved': False}

    def reject(self, return_id: Any, payload: Dict[str, Any] = None,
               actor: Optional[str] = None) -> Dict[str, Any]:
        """审批驳回：``pending_approval → rejected``（驳回后不可过账）。"""
        row = self.require_return(return_id)
        status = str(row.get('status') or '').strip()
        if status == STATUS_REJECTED:
            return {'return': row, 'duplicate': True}
        if status != STATUS_PENDING:
            raise RetailError(
                'RETAIL_RETURN_STATE_INVALID',
                '退货单 %s 处于 %s，不能驳回' % (return_id, status),
                {'return_id': return_id, 'status': status})
        reason_code = str((payload or {}).get('reason')
                          or (payload or {}).get('reason_code')
                          or 'rejected')
        with transaction_scope(self.ds):
            row = self._transition(return_id, STATUS_REJECTED, actor=actor)
            self._close_approval_tasks(return_id, 'cancelled', actor)
        log_retail_event(
            self.ds, object_type='retail_return', object_id=return_id,
            action='reject', actor=actor,
            device_id=row.get('device_id'),
            register_id=row.get('register_id'), store_id=row.get('store_id'),
            before={'status': status}, after={'status': STATUS_REJECTED},
            reason_code=reason_code,
            approval_ref=row.get('approval_request_id'))
        return {'return': row, 'duplicate': False}

    # ------------------------------------------------------------ 过账 / 冲正
    def _recheck_returnable(self, row: Dict[str, Any],
                            lines: Sequence[Dict[str, Any]]) -> None:
        """V7 过账事务内二次校验可退量（防并发超退，D-R81）。"""
        original_txn_id = as_int(row.get('original_transaction_id')) or None
        if not original_txn_id:
            return
        snapshot = query_returnable_lines(
            self.ds, original_transaction_id=original_txn_id)
        rmap = {as_int(item.get('original_line_id')): item
                for item in snapshot}
        per_origin: Dict[int, Decimal] = {}
        for line in lines:
            oid = as_int(line.get('original_line_id'))
            if not oid:
                continue
            per_origin[oid] = (per_origin.get(oid, _ZERO)
                               + _dec(line.get('quantity')))
        for oid, qty in per_origin.items():
            source = rmap.get(oid)
            if not source:
                raise RetailError(
                    'RETAIL_RETURN_INVALID',
                    '原交易行 %s 不在可退投影中' % oid,
                    {'original_line_id': oid})
            returnable_qty = _dec(source.get('returnable_qty'))
            if qty > returnable_qty + AMOUNT_EPS:
                raise RetailError(
                    'RETAIL_RETURN_OVER_RETURN',
                    '过账二次校验失败：原行 %s 超退（本次 %s > 可退 %s）'
                    % (oid, qty, returnable_qty),
                    {'original_line_id': oid, 'quantity': float(qty),
                     'returnable_qty': float(returnable_qty)})

    def _payments_for_post(self, row: Dict[str, Any],
                           payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        raw_payments = list(payload.get('payments') or [])
        if row.get('reversal_of_return_id'):
            original_out = self.list_out_payments(
                row.get('reversal_of_return_id'))
            return [{
                'original_payment_id': pay.get('id'),
                'tender_type': pay.get('tender_type'),
                'amount': -abs(float(pay.get('amount') or 0)),
            } for pay in original_out]
        refund_total = _dec(row.get('refund_total'))
        if raw_payments:
            matrix = resolve_refund_matrix(self.ds, row.get('store_id'))
            check = self._validate_payments(
                str(row.get('refund_tender_mode') or 'same_as_original'),
                raw_payments, refund_total,
                as_int(row.get('original_transaction_id')) or None,
                matrix, not row.get('original_transaction_id'))
            return check['payments']
        mode = str(row.get('refund_tender_mode') or 'same_as_original')
        if mode == 'override':
            raise RetailError(
                'RETAIL_RETURN_TENDER_REQUIRED',
                'override 退款方式过账必须提供退款支付行',
                {'field_name': 'payments'})
        matrix = resolve_refund_matrix(self.ds, row.get('store_id'))
        check = self._validate_payments(
            mode, [], refund_total,
            as_int(row.get('original_transaction_id')) or None,
            matrix, not row.get('original_transaction_id'))
        return check['payments']

    def _ensure_adjustment_task(self, row: Dict[str, Any],
                                actor: Optional[str]) -> Optional[str]:
        """原交易门店该营业日已日结 ⇒ 生成调整任务，不回写原店快照（D-R85）。"""
        original_store = as_int(row.get('original_store_id')) or as_int(
            row.get('store_id'))
        original_txn_id = as_int(row.get('original_transaction_id')) or None
        if not original_txn_id:
            return None
        txn = _row(self.ds,
                   'SELECT * FROM %s WHERE id = ? AND tenant_id = ?'
                   % TXN_TABLE, [original_txn_id, tenant_id()], TXN_TABLE)
        if not txn:
            return None
        try:
            rows = self.ds.query(
                'SELECT id, status FROM %s WHERE store_id = ? AND tenant_id = ? '
                'AND date(business_date) = date(?) AND status = ?'
                % DAY_CLOSE_TABLE,
                [original_store, tenant_id(), txn.get('business_date'),
                 'closed'])
        except Exception:  # noqa: BLE001 - 夹具缺表
            return None
        if not rows:
            return None
        origin_key = 'retail_return:%s:adjustment' % row.get('id')
        task_inputs = {
            'return_id': row.get('id'),
            'return_no': row.get('return_no'),
            'original_transaction_id': original_txn_id,
            'store_id': row.get('store_id'),
            'total': float(row.get('refund_total') or 0),
        }

        def factory() -> Dict[str, Any]:
            return {
                'title': '退货跨日调整：退货单 %s' % row.get('return_no'),
                'description': ('退货单归属门店 / 营业日与原交易日结不一致，'
                                '原店原营业日已关账；须由调整凭证处理，'
                                '不得回写已冻结日结快照'),
                'type': 'story',
                'status': 'pending',
                'priority': 'P1',
                'executor_type': 'human',
                'assign_policy': 'claim',
                'inputs': json.dumps(task_inputs, ensure_ascii=False),
                'doc_ref': str(row.get('id')),
                'doc_ref_type': 'retail_return',
                'doc_ref_id': str(row.get('id')),
                'created_by': actor,
                'created_at': now(),
                'tenant_id': tenant_id(),
            }

        task_id, _created = ensure_task(
            self.ds, key={'origin_key': origin_key}, factory=factory)
        return task_id

    def _post_receipt(self, row: Dict[str, Any], duplicate: bool,
                      refund_payment_ids: Optional[List[int]] = None,
                      stock_doc_refs: Optional[List[Dict[str, Any]]] = None,
                      adjustment_task_id: Optional[str] = None) -> Dict[str, Any]:
        return {
            'return_id': row.get('id'),
            'return_no': row.get('return_no'),
            'status': row.get('status'),
            'refund_payment_ids': refund_payment_ids or [],
            'stock_doc_refs': stock_doc_refs or [],
            'adjustment_task_id': adjustment_task_id,
            'duplicate': duplicate,
            'return': row,
        }

    def post_return(self, return_id: Any, payload: Dict[str, Any] = None,
                    actor: Optional[str] = None) -> Dict[str, Any]:
        """过账：V7 二次校验 + 三账相等 + 处置映射 + 退款支付行（1:N）。"""
        payload = dict(payload or {})
        row = self.require_return(return_id)
        status = str(row.get('status') or '').strip()
        if status == STATUS_POSTED:
            return self._post_receipt(
                row, duplicate=True,
                refund_payment_ids=[pay.get('id')
                                    for pay in self.list_out_payments(return_id)])
        if status != STATUS_APPROVED:
            raise RetailError(
                'RETAIL_RETURN_STATE_INVALID',
                '只有 approved 退货单可过账（当前 %s）' % status,
                {'return_id': return_id, 'status': status})

        lines = self.list_lines(return_id)
        self._recheck_returnable(row, lines)
        payments = self._payments_for_post(row, payload)
        header_total = _dec(row.get('refund_total'))
        line_total = sum((_dec(line.get('line_refund_amount'))
                          for line in lines), _ZERO)
        pay_total = sum((_dec(pay.get('amount')) for pay in payments), _ZERO)
        if abs(line_total - header_total) > AMOUNT_EPS:
            raise RetailError(
                'RETAIL_RETURN_AMOUNT_MISMATCH',
                '退款头行不相等：refund_total=%s ≠ Σ行=%s'
                % (header_total, line_total),
                {'refund_total': float(header_total),
                 'line_total': float(line_total)})
        if abs(pay_total - header_total) > AMOUNT_EPS:
            raise RetailError(
                'RETAIL_RETURN_AMOUNT_MISMATCH',
                '退款头 / 支付不相等：refund_total=%s ≠ Σ支付=%s'
                % (header_total, pay_total),
                {'refund_total': float(header_total),
                 'payment_total': float(pay_total)})

        stock_refs: List[Dict[str, Any]] = []
        with transaction_scope(self.ds):
            if row.get('reversal_of_return_id'):
                stock_refs = posting.reverse_disposition(
                    self.ds, row.get('reversal_of_return_id'), row,
                    actor=actor)
            else:
                for line in lines:
                    ref = posting.post_disposition(self.ds, row, line,
                                                   actor=actor)
                    if not ref.get('skipped'):
                        stock_refs.append(ref)
            payment_ids = posting.record_refund_payments(
                self.ds, row, payments, actor=actor)
            row = self._transition(return_id, STATUS_POSTED, actor=actor)
        task_id = self._ensure_adjustment_task(row, actor)
        log_retail_event(
            self.ds, object_type='retail_return', object_id=return_id,
            action='post', actor=actor, device_id=row.get('device_id'),
            register_id=row.get('register_id'), store_id=row.get('store_id'),
            before={'status': STATUS_APPROVED},
            after={'status': STATUS_POSTED,
                   'refund_total': float(header_total)},
            reason_code='post',
            approval_ref=row.get('approval_request_id'),
            extra={'stock_doc_refs': stock_refs,
                   'refund_payment_ids': payment_ids,
                   'reversal_of_return_id': row.get('reversal_of_return_id')})
        self._reverse_member_points(row, actor=actor)
        return self._post_receipt(
            row, duplicate=False, refund_payment_ids=payment_ids,
            stock_doc_refs=stock_refs, adjustment_task_id=task_id)

    # -------------------------------------------------------- M2 积分冲正（MP-T2）
    def _reverse_member_points(self, row: Dict[str, Any],
                               actor: Optional[str] = None) -> None:
        """退货过账后按累计退款比例冲正原单积分（best-effort 不阻断过账）。"""
        if row.get('reversal_of_return_id'):
            return
        original_id = as_int(row.get('original_transaction_id'))
        if not original_id:
            return
        from meta.core.repository_support import table_exists
        if not table_exists(self.ds, 'member_growth_ledgers'):
            return
        try:
            from meta.services.member_growth_service import MemberGrowthService
            originals = scoped_rows(
                self.ds,
                'SELECT net_amount FROM %s WHERE id = ?' % TXN_TABLE,
                [original_id], TXN_TABLE)
            if not originals:
                return
            original_paid = float(originals[0].get('net_amount') or 0)
            refunded_rows = scoped_rows(
                self.ds,
                'SELECT refund_total FROM %s WHERE original_transaction_id = ? '
                "AND status = 'posted' AND reversal_of_return_id IS NULL"
                % RETURN_TABLE,
                [original_id], RETURN_TABLE)
            refund_cum = sum(float(item.get('refund_total') or 0)
                             for item in refunded_rows)
            if refund_cum <= 0:
                refund_cum = float(row.get('refund_total') or 0)
            MemberGrowthService(self.ds).reverse_for_return({
                'original_source_doc_type': 'retail_transaction',
                'original_source_doc_id': original_id,
                'return_type': 'retail_return',
                'return_id': as_int(row.get('id')),
                'reason': 'POS 退货冲正',
                'refund_amount': refund_cum,
                'original_paid_amount': original_paid,
            }, actor=actor)
        except Exception as exc:  # noqa: BLE001 - 冲正失败不阻断退货过账
            self._audit_member_reverse_failed(row, original_id, exc, actor)
            self._task_member_reverse_failed(row, original_id, exc)

    def _audit_member_reverse_failed(self, row: Dict[str, Any],
                                     original_id: int, exc: Exception,
                                     actor: Optional[str] = None) -> None:
        try:
            from meta.core.audit_service import write_business_audit
            write_business_audit(
                self.ds, 'retail_return', row.get('id'),
                'omni.member.points_reverse_failed',
                user_id=actor,
                extra={'original_transaction_id': original_id,
                       'return_id': row.get('id'),
                       'error': '%s: %s' % (type(exc).__name__, exc)})
        except Exception:  # noqa: BLE001
            pass

    def _task_member_reverse_failed(self, row: Dict[str, Any],
                                    original_id: int, exc: Exception) -> None:
        try:
            from meta.services.member_growth_service import MemberGrowthService
            MemberGrowthService(self.ds)._task(
                'member_points_reverse_failed',
                'member_points_reverse_failed:retail_return:%s'
                % row.get('id'),
                'POS 退货单 %s 会员积分冲正失败' % row.get('id'),
                {'return_id': row.get('id'),
                 'original_transaction_id': original_id,
                 'reason': str(exc)})
        except Exception:  # noqa: BLE001
            pass

    def reverse_return(self, return_id: Any, payload: Dict[str, Any] = None,
                       actor: Optional[str] = None) -> Dict[str, Any]:
        """冲正：仅 posted；建冲正单 + 冲正过账 + 原单 reversed 原子提交。

        D-R100：失败整体回滚（原单保持 posted、无半成品冲正单）；
        冲正单已存在时 posted 直接回执、approved 续过账（幂等重放）。
        """
        payload = dict(payload or {})
        reason = str(payload.get('reason') or '').strip()
        if not reason:
            raise RetailError('RETAIL_RETURN_REQUIRED_FIELD',
                              '冲正必须填写 reason',
                              {'field_name': 'reason'})
        original = self.require_return(return_id)
        status = str(original.get('status') or '').strip()
        existing = _row(
            self.ds,
            'SELECT * FROM %s WHERE reversal_of_return_id = ? AND tenant_id = ?'
            % RETURN_TABLE, [return_id, tenant_id()], RETURN_TABLE)
        if status == STATUS_REVERSED:
            out_ids = ([pay.get('id') for pay in
                        self.list_out_payments(existing.get('id'))]
                       if existing else [])
            return {'return_id': (existing or {}).get('id'),
                    'original_id': return_id,
                    'original_status': STATUS_REVERSED,
                    'status': (existing or {}).get('status'),
                    'refund_payment_ids': out_ids,
                    'stock_doc_refs': [],
                    'adjustment_task_id': None,
                    'duplicate': True, 'return': existing,
                    'reason': reason}
        if status != STATUS_POSTED:
            raise RetailError(
                'RETAIL_RETURN_STATE_INVALID',
                '只有 posted 退货单可冲正（当前 %s）' % status,
                {'return_id': return_id, 'status': status})
        if existing:
            existing_status = str(existing.get('status') or '').strip()
            if existing_status == STATUS_POSTED:
                with transaction_scope(self.ds):
                    self._transition(return_id, STATUS_REVERSED, actor=actor)
                existing = self.require_return(existing.get('id'))
                out_ids = [pay.get('id') for pay in
                           self.list_out_payments(existing.get('id'))]
                log_retail_event(
                    self.ds, object_type='retail_return',
                    object_id=existing.get('id'), action='reverse',
                    actor=actor, device_id=original.get('device_id'),
                    register_id=original.get('register_id'),
                    store_id=original.get('store_id'),
                    before={'status': STATUS_POSTED},
                    after={'status': STATUS_POSTED,
                           'original_status': STATUS_REVERSED},
                    reason_code='reverse_replay',
                    extra={'original_return_id': return_id})
                return {'return_id': existing.get('id'),
                        'original_id': return_id,
                        'original_status': STATUS_REVERSED,
                        'status': existing.get('status'),
                        'refund_payment_ids': out_ids,
                        'stock_doc_refs': [],
                        'adjustment_task_id': None,
                        'duplicate': True, 'resumed': False,
                        'reason': reason}
            if existing_status == STATUS_APPROVED:
                with transaction_scope(self.ds):
                    posted = self.post_return(
                        existing.get('id'),
                        {'payments': [], 'reason': reason}, actor=actor)
                    self._transition(return_id, STATUS_REVERSED, actor=actor)
                log_retail_event(
                    self.ds, object_type='retail_return',
                    object_id=existing.get('id'), action='reverse',
                    actor=actor, device_id=original.get('device_id'),
                    register_id=original.get('register_id'),
                    store_id=original.get('store_id'),
                    before={'status': STATUS_APPROVED},
                    after={'status': posted.get('status'),
                           'original_status': STATUS_REVERSED},
                    reason_code='reverse_resume',
                    extra={'original_return_id': return_id,
                           'reason_text': reason})
                return {'return_id': existing.get('id'),
                        'original_id': return_id,
                        'original_status': STATUS_REVERSED,
                        'status': posted.get('status'),
                        'refund_payment_ids': posted.get(
                            'refund_payment_ids'),
                        'stock_doc_refs': posted.get('stock_doc_refs'),
                        'adjustment_task_id': posted.get(
                            'adjustment_task_id'),
                        'duplicate': False, 'resumed': True,
                        'reason': reason}
            raise RetailError(
                'RETAIL_RETURN_REVERSAL_CONFLICT',
                '退货单 %s 已存在状态为 %s 的冲正单 %s'
                % (return_id, existing_status, existing.get('id')),
                {'return_id': return_id,
                 'reversal_return_id': existing.get('id'),
                 'reversal_status': existing_status})

        profile = self._profile(original.get('store_id'))
        stamp = now()
        business_date = resolve_business_date(
            stamp, profile.get('day_cutoff_time'))
        device_id = str(payload.get('device_id')
                        or original.get('device_id') or '')
        if payload.get('local_seq') not in (None, ''):
            local_seq = as_int(payload.get('local_seq'))
        else:
            row_max = _row(
                self.ds,
                'SELECT COALESCE(MAX(local_seq), 0) AS max_seq FROM %s '
                'WHERE store_id = ? AND device_id = ? AND tenant_id = ?'
                % RETURN_TABLE,
                [as_int(original.get('store_id')), device_id, tenant_id()],
                RETURN_TABLE)
            local_seq = as_int((row_max or {}).get('max_seq')) + 1
        return_no = 'RT-%s-%s-RV%s' % (
            original.get('store_id'),
            date_key(business_date).replace('-', ''), local_seq)
        operated_by = as_int(payload.get('operated_by_employee_id')) \
            or as_int(original.get('operated_by_employee_id'))
        original_lines = self.list_lines(return_id)
        reversal_total = -abs(_dec(original.get('refund_total')))
        header = {
            'store_id': original.get('store_id'),
            'original_store_id': original.get('original_store_id'),
            'register_id': as_int(payload.get('register_id'))
                           or original.get('register_id'),
            'shift_id': as_int(payload.get('shift_id'))
                        or original.get('shift_id'),
            'business_date': business_date,
            'return_no': return_no,
            'device_id': device_id,
            'local_seq': local_seq,
            'original_transaction_id': original.get('original_transaction_id'),
            'return_type': original.get('return_type') or 'customer',
            'status': STATUS_APPROVED,
            'refund_tender_mode':
                original.get('refund_tender_mode') or 'same_as_original',
            'refund_total': _f(reversal_total),
            'approval_request_id': None,
            'exchange_transaction_id': None,
            'reversal_of_return_id': original.get('id'),
            'is_offline': 0,
            'occurred_at': stamp,
            'submitted_at': stamp,
            'operated_by_employee_id': operated_by,
            'created_at': stamp,
            'created_by': actor,
            'tenant_id': tenant_id(),
        }
        # D-R100：建冲正单 + 冲正过账 + 原单 reversed 单一事务；
        # 库存域冲正失败（如回库单已 posted）整体回滚，绝不留半成品冲正单。
        with transaction_scope(self.ds):
            reversal_id = self.ds.insert(RETURN_TABLE, header)
            for line in original_lines:
                self.ds.insert(LINE_TABLE, {
                    'retail_return_id': reversal_id,
                    'line_no': line.get('line_no'),
                    'original_line_id': line.get('original_line_id'),
                    'item_id': line.get('item_id'),
                    'uom_id': line.get('uom_id'),
                    'quantity': -abs(float(line.get('quantity') or 0)),
                    'unit_price': None,
                    'line_refund_amount': -abs(
                        float(line.get('line_refund_amount') or 0)),
                    'tax_code_id': line.get('tax_code_id'),
                    'tax_amount': -abs(float(line.get('tax_amount') or 0)),
                    'reason_code': line.get('reason_code') or 'other',
                    'inventory_disposition':
                        line.get('inventory_disposition') or 'restock',
                    'loyalty_reversal_ref': line.get('loyalty_reversal_ref'),
                    'created_at': stamp,
                    'created_by': actor,
                    'tenant_id': tenant_id(),
                })
            posted = self.post_return(
                reversal_id, {'payments': [], 'reason': reason}, actor=actor)
            self._transition(return_id, STATUS_REVERSED, actor=actor)
        log_retail_event(
            self.ds, object_type='retail_return', object_id=reversal_id,
            action='reverse', actor=actor, device_id=device_id,
            register_id=header.get('register_id'),
            store_id=header.get('store_id'),
            before={'status': STATUS_POSTED},
            after={'status': posted.get('status'),
                   'original_status': STATUS_REVERSED},
            reason_code='reverse', approval_ref=None,
            extra={'original_return_id': return_id,
                   'reason_text': reason})
        return {'return_id': reversal_id,
                'original_id': return_id,
                'original_status': STATUS_REVERSED,
                'status': posted.get('status'),
                'refund_payment_ids': posted.get('refund_payment_ids'),
                'stock_doc_refs': posted.get('stock_doc_refs'),
                'adjustment_task_id': posted.get('adjustment_task_id'),
                'duplicate': False,
                'reason': reason}

    def snapshot(self, return_id: Any) -> Dict[str, Any]:
        """读端点：头 + 行 + 逐 tender 退款汇总（只读）。"""
        row = self.require_return(return_id)
        return {
            'return': row,
            'lines': self.list_lines(return_id),
            'payments': self.payment_summary(return_id),
        }
