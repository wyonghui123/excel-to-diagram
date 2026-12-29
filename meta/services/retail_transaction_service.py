# -*- coding: utf-8 -*-
"""零售 D11 · R4 POS 交易服务（提交 / 过账 / 作废）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.8 / §12.7.9 / §12.7.10

口径:
  · **交易事实唯一记录**：``retail_transactions`` + 行 / 支付 / 折扣四表（D-R42）；
    不写 ``sales_order``、不直改 ``inventory_balance``、不写日结快照；
  · **幂等键唯一判定**：``(store_id, device_id, local_seq)`` 唯一索引 + 本服务
    「查到即返回原单 ``duplicate=true``」，守卫不重复判定（D-R54）；
  · **折扣明细唯一真源**：行 ``discount_allocated`` / 头 ``discount_amount``
    由本服务写前计算、落库后只读（D-R53）；头级折扣按行金额分摊，尾差入末行
    并写 ``source='rounding'``（D-R51）；
  · **金额校验单点**：``_assert_amounts`` 是 V7–V11 的唯一实现（D-R44）；
  · **状态机单表**：``status`` 4 态 + ``posting_state`` 3 态正交（D-R49）；
    作废仅当日且未日结，跨日走 R5 退货（D-R50）；
  · **过账失败隔离**：``retail_posting`` 失败只落 ``posting_state='failed'`` +
    ``posting_error`` + ``tasks``，交易不回滚（D-R48 / D-R49）。
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
from typing import Any, Dict, Iterable, List, Optional, Sequence

from meta.core.child_task import ensure_task
from meta.core.coercion import as_bool, as_float, as_int
from meta.core.document_lifecycle import ConfirmationSpec, DocumentLifecycleService
from meta.core.guard_support import as_decimal_or_raise
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services import alert_event_service, retail_posting
from meta.services.retail_audit import log_retail_event
from meta.services.retail_common import (
    RetailError, date_key, now, resolve_business_date, scoped_rows,
    tenant_id, transaction_scope,
)
from meta.services.retail_offline_policy import (
    RetailOfflinePolicy, load_matrix, max_hours as offline_max_hours,
    price_diff_threshold,
)
from meta.services.retail_price_quote import quote_lines
from meta.services.store_profile_service import StoreProfileService

logger = logging.getLogger(__name__)

TXN_TABLE = 'retail_transactions'
LINE_TABLE = 'retail_transaction_lines'
PAYMENT_TABLE = 'retail_payments'
DISCOUNT_TABLE = 'retail_transaction_discounts'

SHIFT_TABLE = 'store_shifts'
REGISTER_TABLE = 'store_cash_registers'
ITEM_TABLE = 'items'
LISTING_TABLE = 'item_listings'
BARCODE_TABLE = 'item_barcodes'
RULE_TABLE = 'promotion_rules'
DAY_CLOSE_TABLE = 'store_day_closes'

STATUS_DRAFT = 'draft'
STATUS_SUSPENDED = 'suspended'
STATUS_POSTED = 'posted'
STATUS_VOIDED = 'voided'
STATUSES = frozenset({STATUS_DRAFT, STATUS_SUSPENDED, STATUS_POSTED, STATUS_VOIDED})

POSTING_PENDING = 'pending'
POSTING_POSTED = 'posted'
POSTING_FAILED = 'failed'

SHIFT_ACTIVE_STATUSES = frozenset({'open', 'suspended'})

DISCOUNT_SOURCES = frozenset({
    'promotion', 'manual', 'coupon', 'rounding', 'adjustment',
})
MANUAL_PRICE_SOURCE = 'manual'

AMOUNT_EPS = Decimal('0.005')
CENT = Decimal('0.01')
_ZERO = Decimal('0')


class _TxnAmountError(RetailError):
    """把 guard_support 信封字段映射回 RetailError 既有签名。"""

    def __init__(self, message: str, *, code: str = '', rule: str = '',
                 field_name: Optional[str] = None, details: Any = None):
        merged = dict(details or {})
        if field_name is not None:
            merged.setdefault('field_name', field_name)
        super().__init__(code or 'RETAIL_TXN_AMOUNT_INVALID', message, merged)


def _dec(value: Any, field: str = 'amount') -> Decimal:
    return as_decimal_or_raise(
        value, default=_ZERO, error_cls=_TxnAmountError,
        message='金额必须是数字: %s=%r' % (field, value),
        field_name=field, rule='RETAIL_TXN_AMOUNT_INVALID',
        code='RETAIL_TXN_AMOUNT_INVALID')


def _trunc2(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_DOWN)


def _round2(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _is_payable_discount(row: Dict[str, Any]) -> bool:
    """A5：``affects_total=0`` 为只读派生调整行（离线价差），不计入应付合计。"""
    value = row.get('affects_total', 1)
    if value is None:
        return True
    try:
        return bool(int(value))
    except (TypeError, ValueError):
        return True


def _payable_discount_total(discounts: Iterable[Dict[str, Any]]) -> Decimal:
    """A5 唯一过滤入口：仅汇总 ``affects_total=1`` 的折扣行。"""
    return sum((_dec(row['amount']) for row in discounts
                if _is_payable_discount(row)), _ZERO)


def _parse_ts(value: Any) -> Optional[datetime]:
    text = str(value or '').strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        pass
    for fmt in ('%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S',
                '%Y-%m-%dT%H:%M:%S'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _f(value: Decimal) -> float:
    return float(value.quantize(Decimal('0.0001'), rounding=ROUND_DOWN))


def allocate(total: Any, weights: Sequence[Any]) -> List[Decimal]:
    """按行金额比例分摊头级折扣：逐行截断到分，尾差入最后一行（D-R51）。

    唯一实现；``Σ out == total`` 由断言保证。
    """
    amount = _dec(total, 'discount')
    rows = [_dec(weight, 'weight') for weight in weights]
    base = sum(rows, _ZERO)
    if not rows:
        return []
    if base <= 0:
        # 无有效权重：全部落在最后一行，避免除零
        return [_ZERO for _ in rows[:-1]] + [amount]
    out: List[Decimal] = []
    accumulated = _ZERO
    for index, weight in enumerate(rows):
        if index == len(rows) - 1:
            share = amount - accumulated
        else:
            share = _trunc2(amount * weight / base)
            accumulated += share
        out.append(share)
    return out


def _json_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if not value:
        return []
    try:
        loaded = json.loads(value)
    except (TypeError, ValueError):
        return []
    return loaded if isinstance(loaded, list) else []


class RetailTransactionService:
    """POS 交易：提交（V1–V12）/ 库存过账 / 当日作废。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读
    def get_transaction(self, transaction_id: Any) -> Optional[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds, 'SELECT * FROM %s WHERE id = ?' % TXN_TABLE,
            [transaction_id], TXN_TABLE)
        return rows[0] if rows else None

    def require_transaction(self, transaction_id: Any) -> Dict[str, Any]:
        row = self.get_transaction(transaction_id)
        if row is None:
            raise RetailError('RETAIL_TXN_NOT_FOUND',
                              'POS 交易不存在: %s' % transaction_id,
                              {'transaction_id': transaction_id})
        return row

    def find_by_offline_key(self, store_id: Any, device_id: Any,
                            local_seq: Any) -> Optional[Dict[str, Any]]:
        """离单幂等键命中（D-R46 / D-R54）。"""
        rows = scoped_rows(
            self.ds,
            'SELECT * FROM %s WHERE store_id = ? AND device_id = ? '
            'AND local_seq = ?' % TXN_TABLE,
            [as_int(store_id), str(device_id or ''), as_int(local_seq)],
            TXN_TABLE)
        return rows[0] if rows else None

    def list_lines(self, transaction_id: Any) -> List[Dict[str, Any]]:
        return scoped_rows(
            self.ds, 'SELECT * FROM %s WHERE transaction_id = ? '
            'ORDER BY line_no, id' % LINE_TABLE,
            [transaction_id], LINE_TABLE)

    def list_payments(self, transaction_id: Any) -> List[Dict[str, Any]]:
        return scoped_rows(
            self.ds, 'SELECT * FROM %s WHERE transaction_id = ? '
            'ORDER BY line_no, id' % PAYMENT_TABLE,
            [transaction_id], PAYMENT_TABLE)

    def list_discounts(self, transaction_id: Any) -> List[Dict[str, Any]]:
        return scoped_rows(
            self.ds, 'SELECT * FROM %s WHERE transaction_id = ? '
            'ORDER BY line_no, id' % DISCOUNT_TABLE,
            [transaction_id], DISCOUNT_TABLE)

    def list_by_member(self, member_ref: Any, store_id: Any = None,
                       limit: int = 50) -> List[Dict[str, Any]]:
        """按会员标识反查原单（只读；R-14 / D-R98 外部引用不改写交易）。"""
        ref = str(member_ref or '').strip()
        if not ref:
            raise RetailError('RETAIL_TXN_MEMBER_REF_REQUIRED',
                              '必须指定 member_ref',
                              {'field_name': 'member_ref'})
        params: List[Any] = [ref]
        sql = 'SELECT * FROM %s WHERE member_ref = ?' % TXN_TABLE
        if store_id is not None and as_int(store_id) is not None:
            sql += ' AND store_id = ?'
            params.append(as_int(store_id))
        sql += ' ORDER BY business_date DESC, id DESC'
        rows = scoped_rows(self.ds, sql, params, TXN_TABLE)
        return rows[:max(1, min(as_int(limit) or 50, 200))]

    # ------------------------------------------------------------------ 提交
    def submit(self, payload: Dict[str, Any],
               actor: Optional[str] = None) -> Dict[str, Any]:
        """提交 / 离线补传：幂等命中返回原单，否则 V1–V12 + 四表落库。"""
        payload = dict(payload or {})
        store_id = as_int(payload.get('store_id'))
        device_id = str(payload.get('device_id') or '').strip()
        local_seq = as_int(payload.get('local_seq'))
        for field_name, value in (
                ('store_id', store_id), ('device_id', device_id),
                ('local_seq', local_seq)):
            if value in (None, '', 0):
                raise RetailError('RETAIL_TXN_REQUIRED_FIELD',
                                  '缺少必填字段: %s' % field_name,
                                  {'field_name': field_name})

        # V1 幂等键：命中即返回原单（不重复扣库）
        existing = self.find_by_offline_key(store_id, device_id, local_seq)
        if existing is not None:
            return self._receipt(existing, duplicate=True)

        receipt_no = str(payload.get('receipt_no') or '').strip()
        occurred_at = str(payload.get('occurred_at') or '').strip() or now()
        operated_by = as_int(payload.get('operated_by_employee_id'))
        raw_lines = payload.get('lines') or []
        if not receipt_no:
            raise RetailError('RETAIL_TXN_REQUIRED_FIELD', '缺少小票号 receipt_no',
                              {'field_name': 'receipt_no'})
        if not operated_by:
            raise RetailError('RETAIL_TXN_REQUIRED_FIELD', '缺少收银员',
                              {'field_name': 'operated_by_employee_id'})
        if not raw_lines:
            raise RetailError('RETAIL_TXN_REQUIRED_FIELD', '交易至少需要一行',
                              {'field_name': 'lines'})

        is_offline = bool(as_bool(payload.get('is_offline')))
        if is_offline:
            RetailOfflinePolicy.assert_transaction(
                self.ds, payload, store_id=store_id, actor=actor)

        profile = StoreProfileService(self.ds).find_by_location(store_id)
        if profile is None:
            raise RetailError(
                'RETAIL_TXN_STORE_CLOSED',
                '门店 %s 未配置经营属性，不能建交易' % store_id,
                {'store_id': store_id, 'reason': 'profile_missing'})

        # V2 可营业：只调 R1 唯一判定
        verdict = StoreProfileService(self.ds).is_store_open(
            store_id, at=occurred_at)
        if not verdict.get('open'):
            raise RetailError(
                'RETAIL_TXN_STORE_CLOSED',
                '门店 %s 当前不可开单（%s）' % (store_id, verdict.get('reason')),
                {'store_id': store_id, 'reason': verdict.get('reason')})

        # 收银台：未传时按设备绑定回填
        register_id = as_int(payload.get('register_id')) or self._device_register(
            store_id, device_id)
        if not register_id:
            raise RetailError(
                'RETAIL_TXN_REGISTER_REQUIRED',
                '设备 %s 未绑定收银台且未传 register_id' % device_id,
                {'store_id': store_id, 'device_id': device_id})

        # V3 班次归属：归属错报错；已关不阻塞（迟到交易）
        shift = self._require_shift(payload.get('shift_id'))
        if as_int(shift.get('store_id')) != store_id:
            raise RetailError(
                'RETAIL_TXN_SHIFT_MISMATCH',
                '班次 %s 不属于门店 %s' % (shift.get('id'), store_id),
                {'shift_id': shift.get('id'), 'store_id': store_id})
        shift_closed = str(shift.get('status') or '') not in SHIFT_ACTIVE_STATUSES

        # V4 营业日：只调唯一换算；客户端值仅比对告警
        business_date = resolve_business_date(
            occurred_at, profile.get('day_cutoff_time'))
        warnings: List[Dict[str, Any]] = []
        client_date = date_key(payload.get('business_date'))
        if client_date and client_date != business_date:
            warnings.append({
                'code': 'RETAIL_TXN_BUSINESS_DATE_OVERRIDDEN',
                'message': '客户端营业日 %s 与服务端推导 %s 不一致，以服务端为准'
                           % (client_date, business_date),
            })

        lines = self._prepare_lines(raw_lines, store_id, business_date)
        discounts = self._prepare_discounts(
            payload.get('discounts') or [], lines)
        self._allocate_discounts(discounts, lines)
        payments = self._prepare_payments(payload.get('payments') or [],
                                          lines)
        header = self._prepare_header(
            payload, lines, discounts, payments, store_id, register_id, shift,
            business_date, occurred_at, operated_by)

        # V7–V12 单点校验
        self._assert_amounts(header, lines, payments, discounts)

        stamp = now()
        txn_values = {
            'store_id': store_id,
            'register_id': register_id,
            'shift_id': shift.get('id'),
            'business_date': business_date,
            'receipt_no': receipt_no,
            'device_id': device_id,
            'local_seq': local_seq,
            'is_offline': 1 if is_offline else 0,
            'occurred_at': occurred_at,
            'submitted_at': stamp,
            'channel': str(payload.get('channel') or 'pos'),
            'external_order_ref': payload.get('external_order_ref'),
            'currency': str(payload.get('currency') or 'CNY'),
            'gross_amount': _f(header['gross_amount']),
            'discount_amount': _f(header['discount_amount']),
            'net_amount': _f(header['net_amount']),
            'tax_amount': _f(header['tax_amount']),
            'rounding_amount': _f(header['rounding_amount']),
            'paid_amount': _f(header['paid_amount']),
            'change_amount': _f(header['change_amount']),
            'member_ref': payload.get('member_ref'),
            'status': STATUS_POSTED,
            'posting_state': POSTING_PENDING,
            'posting_error': None,
            'operated_by_employee_id': operated_by,
            'reversal_of_transaction_id': None,
            'created_at': stamp,
            'created_by': actor,
            'tenant_id': tenant_id(),
        }
        if (str(payload.get('member_ref') or '').strip()
                and self._member_ref_strict(store_id)):
            self._precheck_member_ref(payload.get('member_ref'), store_id, actor)
        try:
            with transaction_scope(self.ds):
                transaction_id = self.ds.insert(TXN_TABLE, txn_values)
                for line in lines:
                    self.ds.insert(LINE_TABLE, dict(line, transaction_id=transaction_id,
                                                    created_at=stamp, created_by=actor,
                                                    tenant_id=tenant_id()))
                for discount in discounts:
                    self.ds.insert(DISCOUNT_TABLE, dict(
                        discount, transaction_id=transaction_id, created_at=stamp,
                        created_by=actor, tenant_id=tenant_id()))
                for payment in payments:
                    self.ds.insert(PAYMENT_TABLE, dict(
                        payment, transaction_id=transaction_id, created_at=stamp,
                        created_by=actor, tenant_id=tenant_id()))
        except sqlite3.IntegrityError:
            # 并发同 (store_id, device_id, local_seq)：回读原单保持幂等
            existing = self.find_by_offline_key(store_id, device_id, local_seq)
            if existing is not None:
                return self._receipt(existing, duplicate=True)
            raise

        transaction = self.require_transaction(transaction_id)
        self._log_submit_audit(transaction, actor, lines, discounts)
        receipt = self._receipt(transaction, duplicate=False)
        receipt['warnings'] = warnings
        member_ctx = self._apply_member_ref_check(transaction, receipt, actor)
        self._post_member_points(transaction, member_ctx, actor)
        if not receipt['settlement_posted']:
            self._ensure_late_task(transaction, actor)
        if is_offline:
            try:
                receipt['offline'] = self._evaluate_offline_settlement(
                    transaction, actor)
            except Exception as error:  # noqa: BLE001 - 离线评估失败不回滚交易
                logger.warning(
                    '[retail_offline] 提交后离线评估失败 txn=%s: %s',
                    transaction_id, error)
                self._audit_offline_eval_failed(transaction, actor, error)
        return receipt

    # -------------------------------------------------- M1 会员识别（§3.10）
    def _member_ref_strict(self, store_id: Any) -> bool:
        """控制参数 retail.member_ref_strict，缺省 false（不拒单）。"""
        try:
            from meta.services.retail_return_service import _param_bool
            return bool(_param_bool(
                self.ds, store_id, 'retail.member_ref_strict', False))
        except Exception:  # noqa: BLE001 - 参数缺失按默认非严格处理
            return False

    def _audit_member_ref(self, transaction: Dict[str, Any], member_ref: str,
                          action: str, extra: Dict[str, Any],
                          actor: Optional[str] = None) -> None:
        try:
            from meta.core.audit_service import write_business_audit
            payload = {
                'transaction_id': transaction.get('id'),
                'store_id': transaction.get('store_id'),
                'member_ref': member_ref,
            }
            payload.update(extra or {})
            write_business_audit(
                self.ds, 'retail_transaction', transaction.get('id'), action,
                user_id=actor, extra=payload)
        except Exception:  # noqa: BLE001 - 审计失败不阻断交易
            pass

    def _precheck_member_ref(self, member_ref: Any, store_id: Any,
                             actor: Optional[str] = None) -> None:
        """严格模式预检：会员标识未通过时直接拒绝，不落交易。"""
        from meta.services.member_resolve_service import MemberResolveService
        from meta.services.omni_common import OmniError
        ref = str(member_ref or '').strip()
        try:
            MemberResolveService(self.ds).resolve(
                'member_no', ref, channel='pos', shop_id=store_id, actor=actor)
        except OmniError as exc:
            self._audit_member_ref(
                {'id': None, 'store_id': store_id}, ref,
                'omni.member.member_ref_invalid',
                {'reason_code': exc.code}, actor)
            code = ('MEMBER_REF_NOT_ACTIVE'
                    if exc.code == 'MEMBER_ACCOUNT_NOT_ACTIVE'
                    else 'MEMBER_REF_NOT_FOUND')
            raise RetailError(
                code, '会员标识 %s 校验未通过（%s）' % (ref, exc.code),
                {'member_ref': ref, 'reason_code': exc.code})
        except Exception:  # noqa: BLE001 - 校验异常不阻断交易
            return

    def _apply_member_ref_check(self, transaction: Dict[str, Any],
                                receipt: Dict[str, Any],
                                actor: Optional[str] = None) -> Dict[str, Any]:
        """POS 交易带 member_ref 时校验会员并尝试自动 bind（默认不拒单）。"""
        member_ref = str(transaction.get('member_ref') or '').strip()
        ctx = {'member_ref': member_ref, 'member_id': None,
               'usable': False, 'reason': 'member_ref_missing',
               'member_no': None}
        if not member_ref:
            return ctx
        store_id = transaction.get('store_id')
        from meta.services.member_attribution_service import (
            MemberAttributionService)
        from meta.services.member_resolve_service import MemberResolveService
        from meta.services.omni_common import OmniError
        receipt['member_ref_valid'] = False
        receipt['member_usable'] = False
        receipt['member_normalized_to'] = None
        try:
            resolved = MemberResolveService(self.ds).resolve(
                'member_no', member_ref, channel='pos', shop_id=store_id,
                actor=actor)
        except OmniError as exc:
            self._audit_member_ref(
                transaction, member_ref, 'omni.member.member_ref_invalid',
                {'reason_code': exc.code}, actor)
            warning_code = ('MEMBER_REF_NOT_ACTIVE'
                            if exc.code == 'MEMBER_ACCOUNT_NOT_ACTIVE'
                            else 'MEMBER_REF_NOT_FOUND')
            receipt['warnings'].append({
                'code': warning_code,
                'message': '会员标识 %s 校验未通过（%s），按默认策略继续过账'
                           % (member_ref, exc.code),
            })
            ctx['reason'] = exc.code
            return ctx
        except Exception as exc:  # noqa: BLE001 - 校验异常不阻断交易
            self._audit_member_ref(
                transaction, member_ref, 'omni.member.member_ref_check_failed',
                {'reason_code': type(exc).__name__}, actor)
            ctx['reason'] = 'member_ref_check_failed'
            return ctx
        member = resolved.get('member') or {}
        receipt['member_ref_valid'] = True
        receipt['member_usable'] = bool(resolved.get('usable'))
        if resolved.get('normalized'):
            receipt['member_normalized_to'] = member.get('member_no')
        ctx['member_id'] = (as_int(resolved.get('member_id'))
                            if resolved.get('member_id') else None)
        ctx['member_no'] = member.get('member_no')
        if not resolved.get('usable'):
            ctx['reason'] = 'member_not_active'
            return ctx
        ctx['usable'] = True
        ctx['reason'] = None
        try:
            MemberAttributionService(self.ds).bind_auto(
                member_id=resolved.get('member_id'), shop_id=store_id,
                channel='pos', source_doc_type='pos_transaction',
                source_doc_id=str(transaction.get('id')),
                member_no=member.get('member_no'),
                biz_key='attr:bind:pos:%s' % transaction.get('id'),
                actor=actor)
        except Exception as exc:  # noqa: BLE001
            self._audit_member_ref(
                transaction, member_ref, 'omni.member.member_ref_check_failed',
                {'reason_code': type(exc).__name__}, actor)
        return ctx

    # -------------------------------------------------- M2 积分接线（MP-T1）
    def _audit_member_points(self, transaction: Dict[str, Any], action: str,
                             extra: Dict[str, Any],
                             actor: Optional[str] = None) -> None:
        try:
            from meta.core.audit_service import write_business_audit
            payload = {
                'transaction_id': transaction.get('id'),
                'store_id': transaction.get('store_id'),
            }
            payload.update(extra or {})
            write_business_audit(
                self.ds, 'retail_transaction', transaction.get('id'), action,
                user_id=actor, extra=payload)
        except Exception:  # noqa: BLE001 - 审计失败不阻断交易
            pass

    def _task_member_points_failed(self, kind: str, code: str, title: str,
                                   inputs: Dict[str, Any]) -> None:
        try:
            from meta.services.member_growth_service import MemberGrowthService
            MemberGrowthService(self.ds)._task(kind, code, title, inputs)
        except Exception:  # noqa: BLE001 - 任务留痕失败不阻断交易
            pass

    def _post_member_points(self, transaction: Dict[str, Any],
                            member_ctx: Optional[Dict[str, Any]],
                            actor: Optional[str] = None) -> None:
        """成交后会员积分入账（MP-T1，best-effort 不阻断收银）。"""
        from meta.core.repository_support import table_exists
        if not table_exists(self.ds, 'member_growth_ledgers'):
            return
        transaction_id = as_int(transaction.get('id'))
        net_amount = as_float(transaction.get('net_amount'))
        # 反向交易（负金额）不入账
        if net_amount <= 0:
            return
        ctx = member_ctx or {}
        if not ctx.get('usable') or not ctx.get('member_id'):
            self._audit_member_points(
                transaction, 'omni.member.points_earn_skipped',
                {'reason': ctx.get('reason') or 'member_ref_missing',
                 'member_ref': ctx.get('member_ref'),
                 'member_id': ctx.get('member_id')}, actor)
            return
        member_id = as_int(ctx.get('member_id'))
        try:
            from meta.services.member_growth_service import MemberGrowthService
            MemberGrowthService(self.ds).earn_for_order({
                'member_id': member_id,
                'event': 'order_completed',
                'source_doc_type': 'retail_transaction',
                'source_doc_id': transaction_id,
                'paid_amount': net_amount,
                'shipping_amount': 0,
                'channel': 'pos',
                'occurred_at': str(transaction.get('occurred_at') or '') or None,
            }, actor=actor)
        except Exception as exc:  # noqa: BLE001 - 积分失败不阻断交易
            self._audit_member_points(
                transaction, 'omni.member.points_earn_failed',
                {'member_id': member_id,
                 'error': '%s: %s' % (type(exc).__name__, exc)}, actor)
            self._task_member_points_failed(
                'member_points_earn_failed',
                'member_points_earn_failed:retail_transaction:%s'
                % transaction_id,
                'POS 交易 %s 会员积分入账失败' % transaction_id,
                {'transaction_id': transaction_id, 'member_id': member_id,
                 'reason': str(exc)})

    def _reverse_member_points_on_void(self, transaction: Dict[str, Any],
                                       reversal: Dict[str, Any],
                                       reason: str,
                                       actor: Optional[str] = None) -> None:
        """作废后按原单全额冲正积分（MP-T2；反向交易本身不入账）。"""
        original_id = as_int(transaction.get('id'))
        reversal_id = as_int(reversal.get('id'))
        if not original_id or not reversal_id:
            return
        from meta.core.repository_support import table_exists
        if not table_exists(self.ds, 'member_growth_ledgers'):
            return
        net_amount = as_float(transaction.get('net_amount'))
        try:
            from meta.services.member_growth_service import MemberGrowthService
            MemberGrowthService(self.ds).reverse_for_return({
                'original_source_doc_type': 'retail_transaction',
                'original_source_doc_id': original_id,
                'return_type': 'retail_return',
                'return_id': reversal_id,
                'reason': reason or 'POS 交易作废冲正',
                'refund_amount': net_amount,
                'original_paid_amount': net_amount,
                'void_reverse': True,
            }, actor=actor)
        except Exception as exc:  # noqa: BLE001 - 冲正失败不阻断作废
            self._audit_member_points(
                transaction, 'omni.member.points_reverse_failed',
                {'reversal_transaction_id': reversal_id,
                 'return_type': 'retail_return',
                 'error': '%s: %s' % (type(exc).__name__, exc)}, actor)
            self._task_member_points_failed(
                'member_points_reverse_failed',
                'member_points_reverse_failed:retail_transaction:%s:void'
                % original_id,
                'POS 交易 %s 作废积分冲正失败' % original_id,
                {'transaction_id': original_id,
                 'reversal_transaction_id': reversal_id,
                 'reason': str(exc)})

    def _log_submit_audit(self, transaction: Dict[str, Any],
                          actor: Optional[str],
                          lines: Sequence[Dict[str, Any]],
                          discounts: Sequence[Dict[str, Any]]) -> None:
        """敏感动作审计（D-R101）：交易建单 + 手工改价 / 手工折扣。"""
        scope = {
            'actor': actor,
            'device_id': transaction.get('device_id'),
            'register_id': transaction.get('register_id'),
            'store_id': transaction.get('store_id'),
        }
        log_retail_event(
            self.ds, object_type='retail_transaction',
            object_id=transaction.get('id'), action='create',
            after={
                'status': transaction.get('status'),
                'posting_state': transaction.get('posting_state'),
                'receipt_no': transaction.get('receipt_no'),
                'net_amount': transaction.get('net_amount'),
                'paid_amount': transaction.get('paid_amount'),
                'business_date': transaction.get('business_date'),
            },
            **scope)
        manual_lines = [line for line in lines
                        if str(line.get('price_source') or '') == MANUAL_PRICE_SOURCE]
        if manual_lines:
            log_retail_event(
                self.ds, object_type='retail_transaction',
                object_id=transaction.get('id'), action='manual_price',
                before={
                    'unit_price': [line.get('unit_price') for line in manual_lines]},
                after={
                    'lines': [
                        {'line_no': line.get('line_no'),
                         'item_id': line.get('item_id'),
                         'unit_price': line.get('unit_price'),
                         'price_source': line.get('price_source'),
                         'manual_price_reason': line.get('manual_price_reason')}
                        for line in manual_lines]},
                reason_code=next((str(line.get('manual_price_reason'))
                                  for line in manual_lines
                                  if line.get('manual_price_reason')), None),
                approval_ref=next((line.get('approved_by_employee_id')
                                   for line in manual_lines
                                   if line.get('approved_by_employee_id')), None),
                **scope)
        manual_discounts = [row for row in discounts
                            if str(row.get('source') or '') == 'manual']
        if manual_discounts:
            log_retail_event(
                self.ds, object_type='retail_transaction',
                object_id=transaction.get('id'), action='manual_discount',
                before={'discount_amount': transaction.get('discount_amount')},
                after={'discounts': [
                    {'line_no': row.get('line_no'),
                     'source': row.get('source'),
                     'amount': row.get('amount'),
                     'approved_by_employee_id':
                         row.get('approved_by_employee_id')}
                    for row in manual_discounts]},
                approval_ref=next(
                    (row.get('approved_by_employee_id')
                     for row in manual_discounts
                     if row.get('approved_by_employee_id')), None),
                **scope)

    def _prepare_header(self, payload, lines, discounts, payments, store_id,
                        register_id, shift, business_date, occurred_at,
                        operated_by) -> Dict[str, Any]:
        gross = sum((_dec(line['line_gross']) for line in lines), _ZERO)
        discount = _payable_discount_total(discounts)
        tax = sum((_dec(line.get('tax_amount')) for line in lines), _ZERO)
        rounding = _dec(payload.get('rounding_amount'), 'rounding_amount')
        net = gross - discount
        paid = net + tax + rounding
        change = paid - net
        return {
            'gross_amount': gross,
            'discount_amount': discount,
            'net_amount': net,
            'tax_amount': tax,
            'rounding_amount': rounding,
            'paid_amount': paid,
            'change_amount': change,
        }

    def _prepare_lines(self, raw_lines: Sequence[Any], store_id: Any,
                       business_date: Any) -> List[Dict[str, Any]]:
        lines: List[Dict[str, Any]] = []
        for index, raw in enumerate(raw_lines, start=1):
            raw = dict(raw or {})
            line_no = as_int(raw.get('line_no')) or index
            item_id = as_int(raw.get('item_id'))
            uom_id = as_int(raw.get('uom_id'))
            if not item_id or not uom_id:
                raise RetailError(
                    'RETAIL_TXN_REQUIRED_FIELD',
                    '交易行 %s 缺少 item_id / uom_id' % line_no,
                    {'line_no': line_no})
            quantity = _dec(raw.get('quantity'), 'quantity')
            if quantity <= 0:
                raise RetailError(
                    'RETAIL_TXN_AMOUNT_MISMATCH',
                    '交易行 %s 数量必须大于 0' % line_no, {'line_no': line_no})
            self._assert_quantity_scale(quantity, line_no)
            unit_price = _dec(raw.get('unit_price'), 'unit_price')
            if unit_price < 0:
                raise RetailError(
                    'RETAIL_TXN_AMOUNT_MISMATCH',
                    '交易行 %s 单价不能为负' % line_no, {'line_no': line_no})
            line_gross = _trunc2(unit_price * quantity)
            declared = raw.get('line_gross', raw.get('gross_amount'))
            if declared not in (None, ''):
                if abs(_dec(declared, 'line_gross') - line_gross) > AMOUNT_EPS:
                    raise RetailError(
                        'RETAIL_TXN_AMOUNT_MISMATCH',
                        '交易行 %s 行金额不勾稽：declared=%s ≠ 单价×数量=%s'
                        % (line_no, declared, line_gross), {'line_no': line_no})
            price_source = str(raw.get('price_source') or 'rate_table')
            if price_source == MANUAL_PRICE_SOURCE:
                if not str(raw.get('manual_price_reason') or '').strip():
                    raise RetailError(
                        'RETAIL_TXN_MANUAL_PRICE_UNAPPROVED',
                        '交易行 %s 手工改价必须填写原因' % line_no,
                        {'line_no': line_no})
                if not as_int(raw.get('approved_by_employee_id')):
                    raise RetailError(
                        'RETAIL_TXN_MANUAL_PRICE_UNAPPROVED',
                        '交易行 %s 手工改价必须填写审批人' % line_no,
                        {'line_no': line_no})

            item = self._require_item(item_id)
            self._assert_listing(item_id, store_id, business_date)
            self._assert_barcode(item, raw, line_no)

            promotion_hits = _json_list(raw.get('promotion_hits'))
            self._assert_promotion_hits(promotion_hits, line_no)
            lines.append({
                'line_no': line_no,
                'line_type': str(raw.get('line_type') or 'item'),
                'item_id': item_id,
                'barcode_used': raw.get('barcode_used') or raw.get('barcode'),
                'uom_id': uom_id,
                'quantity': _f(quantity),
                'unit_price': _f(unit_price),
                'line_gross': _f(line_gross),
                'discount_allocated': 0.0,
                'line_net': _f(line_gross),
                'tax_code_id': as_int(raw.get('tax_code_id')) or None,
                'tax_amount': _f(_dec(raw.get('tax_amount'), 'tax_amount')),
                'price_source': price_source,
                'promotion_hits': (json.dumps(promotion_hits, ensure_ascii=False)
                                   if promotion_hits else None),
                'manual_price_reason': raw.get('manual_price_reason'),
                'approved_by_employee_id': (
                    as_int(raw.get('approved_by_employee_id')) or None),
            })
        return lines

    def _prepare_discounts(self, raw_discounts: Sequence[Any],
                           lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """折扣明细：显式行明细直接采用；头级（无 line_no）按行金额分摊。"""
        detail: List[Dict[str, Any]] = []
        seen = set()
        for raw in raw_discounts:
            raw = dict(raw or {})
            source = str(raw.get('source') or '').strip()
            if source not in DISCOUNT_SOURCES:
                raise RetailError(
                    'RETAIL_TXN_DISCOUNT_SUM_MISMATCH',
                    '折扣来源非法: %r' % source, {'field_name': 'source'})
            if source == 'adjustment':
                raise RetailError(
                    'RETAIL_TXN_DISCOUNT_SUM_MISMATCH',
                    '折扣来源 adjustment 仅服务端派生，不接受客户端入参',
                    {'field_name': 'source'})
            amount = _dec(raw.get('amount'), 'amount')
            if amount < 0:
                raise RetailError(
                    'RETAIL_TXN_DISCOUNT_SUM_MISMATCH',
                    '折扣金额不能为负', {'field_name': 'amount'})
            self._assert_rule_snapshot(raw, source)

            line_no = as_int(raw.get('line_no'))
            if line_no:
                key = (line_no, source)
                if key in seen:
                    raise RetailError(
                        'RETAIL_TXN_DISCOUNT_SUM_MISMATCH',
                        '同一行同一折扣来源重复：line_no=%s source=%s'
                        % (line_no, source), {'line_no': line_no,
                                              'source': source})
                seen.add(key)
                detail.append(self._discount_row(raw, line_no, source, amount))
                continue

            # 头级折扣：按行金额比例分摊，尾差入最后一行并写 rounding
            weights = [line['line_gross'] for line in lines]
            weight_base = sum((_dec(weight) for weight in weights), _ZERO)
            shares = allocate(amount, weights)
            for index, (line, share) in enumerate(zip(lines, shares)):
                is_last = index == len(lines) - 1
                if is_last:
                    # 最后一行仍按比例截断，差额单独落 source='rounding'（D-R51）
                    if weight_base > 0:
                        proportional = _trunc2(
                            amount * _dec(line['line_gross']) / weight_base)
                    else:
                        proportional = _trunc2(share)
                    tail = share - proportional
                    if proportional > 0:
                        key = (line['line_no'], source)
                        if key in seen:
                            raise RetailError(
                                'RETAIL_TXN_DISCOUNT_SUM_MISMATCH',
                                '同一行同一折扣来源重复：line_no=%s source=%s'
                                % (line['line_no'], source),
                                {'line_no': line['line_no'], 'source': source})
                        seen.add(key)
                        detail.append(self._discount_row(
                            raw, line['line_no'], source, proportional))
                    if tail > 0:
                        key = (line['line_no'], 'rounding')
                        if key in seen:
                            raise RetailError(
                                'RETAIL_TXN_DISCOUNT_SUM_MISMATCH',
                                '同一行抹零尾差重复：line_no=%s' % line['line_no'],
                                {'line_no': line['line_no'],
                                 'source': 'rounding'})
                        seen.add(key)
                        detail.append(self._discount_row(
                            raw, line['line_no'], 'rounding', _trunc2(tail)))
                    continue
                if share <= 0:
                    continue
                key = (line['line_no'], source)
                if key in seen:
                    raise RetailError(
                        'RETAIL_TXN_DISCOUNT_SUM_MISMATCH',
                        '同一行同一折扣来源重复：line_no=%s source=%s'
                        % (line['line_no'], source),
                        {'line_no': line['line_no'], 'source': source})
                seen.add(key)
                detail.append(self._discount_row(
                    raw, line['line_no'], source, _trunc2(share)))
        return detail

    def _discount_row(self, raw: Dict[str, Any], line_no: int, source: str,
                      amount: Decimal) -> Dict[str, Any]:
        return {
            'line_no': line_no,
            'source': source,
            'amount': _f(amount),
            'affects_total': 1,
            'promotion_id': as_int(raw.get('promotion_id')) or None,
            'rule_id': (str(raw.get('rule_id')).strip()
                        if raw.get('rule_id') not in (None, '') else None),
            'rule_version': (as_int(raw.get('rule_version'))
                             if raw.get('rule_version') not in (None, '')
                             else None),
            'tier_index': (as_int(raw.get('tier_index'))
                           if raw.get('tier_index') not in (None, '') else None),
            'approved_by_employee_id': (
                as_int(raw.get('approved_by_employee_id')) or None),
        }

    def _allocate_discounts(self, discounts: List[Dict[str, Any]],
                            lines: List[Dict[str, Any]]) -> None:
        """D-R53：行 ``discount_allocated`` 由明细汇总（只读派生）。"""
        per_line: Dict[int, Decimal] = {}
        for row in discounts:
            if not _is_payable_discount(row):
                continue
            line_no = int(row['line_no'])
            per_line[line_no] = per_line.get(line_no, _ZERO) + _dec(row['amount'])
        for line in lines:
            discount = per_line.get(int(line['line_no']), _ZERO)
            line_gross = _dec(line['line_gross'])
            line['discount_allocated'] = _f(discount)
            line['line_net'] = _f(line_gross - discount)

    def _prepare_payments(self, raw_payments: Sequence[Any],
                          lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        payments: List[Dict[str, Any]] = []
        for index, raw in enumerate(raw_payments, start=1):
            raw = dict(raw or {})
            tender_type = str(raw.get('tender_type') or '').strip()
            if not tender_type:
                raise RetailError(
                    'RETAIL_TXN_REQUIRED_FIELD',
                    '支付行 %s 缺少 tender_type' % index,
                    {'field_name': 'tender_type'})
            amount = _dec(raw.get('amount'), 'amount')
            direction = str(raw.get('direction') or 'in')
            if direction not in ('in', 'out'):
                raise RetailError(
                    'RETAIL_TXN_PAYMENT_MISMATCH',
                    '支付方向非法: %r' % direction, {'field_name': 'direction'})
            payments.append({
                'line_no': as_int(raw.get('line_no')) or index,
                'direction': direction,
                'tender_type': tender_type,
                'amount': _f(amount),
                'external_ref': raw.get('external_ref') or None,
                'status': 'registered',
                'authorized_at': raw.get('authorized_at'),
                'captured_at': raw.get('captured_at'),
                'original_payment_id': None,
            })
        if not payments:
            raise RetailError('RETAIL_TXN_PAYMENT_MISMATCH', '交易至少需要一笔支付',
                              {'field_name': 'payments'})
        return payments

    # -------------------------------------------------------------- 校验
    def _assert_amounts(self, header: Dict[str, Any],
                        lines: List[Dict[str, Any]],
                        payments: List[Dict[str, Any]],
                        discounts: List[Dict[str, Any]]) -> None:
        """V7–V11：金额恒等式唯一校验入口（D-R44）。"""
        # V7 行恒等式
        for line in lines:
            gross = _dec(line['line_gross'])
            expected = _trunc2(_dec(line['unit_price']) * _dec(line['quantity']))
            if abs(gross - expected) > AMOUNT_EPS:
                raise RetailError(
                    'RETAIL_TXN_AMOUNT_MISMATCH',
                    '交易行 %s 行金额不勾稽' % line['line_no'],
                    {'line_no': line['line_no']})
            if _dec(line['line_net']) < -AMOUNT_EPS:
                raise RetailError(
                    'RETAIL_TXN_AMOUNT_MISMATCH',
                    '交易行 %s 折后净额为负' % line['line_no'],
                    {'line_no': line['line_no']})
        # V8 头恒等式
        gross = _dec(header['gross_amount'])
        discount = _dec(header['discount_amount'])
        net = _dec(header['net_amount'])
        tax = _dec(header['tax_amount'])
        rounding = _dec(header['rounding_amount'])
        paid = _dec(header['paid_amount'])
        change = _dec(header['change_amount'])
        if abs(net - (gross - discount)) > AMOUNT_EPS:
            raise RetailError('RETAIL_TXN_AMOUNT_MISMATCH',
                              '净额不勾稽：net ≠ gross − discount',
                              {'field_name': 'net_amount'})
        if abs(paid - (net + tax + rounding)) > AMOUNT_EPS:
            raise RetailError('RETAIL_TXN_AMOUNT_MISMATCH',
                              '实收不勾稽：paid ≠ net + tax + rounding',
                              {'field_name': 'paid_amount'})
        if abs(change - (paid - net)) > AMOUNT_EPS:
            raise RetailError('RETAIL_TXN_AMOUNT_MISMATCH',
                              '找零不勾稽：change ≠ paid − net',
                              {'field_name': 'change_amount'})
        # V9 支付合计 + 找零只允许现金
        inbound = sum((_dec(row['amount']) for row in payments
                       if row.get('direction') == 'in'), _ZERO)
        if abs(inbound - paid) > AMOUNT_EPS:
            raise RetailError(
                'RETAIL_TXN_PAYMENT_MISMATCH',
                '支付合计 %s ≠ 实收 %s' % (inbound, paid),
                {'paid_amount': str(paid), 'payment_total': str(inbound)})
        if change > AMOUNT_EPS and not any(
                row.get('direction') == 'in'
                and str(row.get('tender_type')) == 'cash' for row in payments):
            raise RetailError(
                'RETAIL_TXN_PAYMENT_MISMATCH',
                '存在找零但缺少现金支付行（找零只允许现金）',
                {'change_amount': str(change)})
        # V11 分摊合计（仅 affects_total=1 的折扣行计入，A5）
        detail_total = _payable_discount_total(discounts)
        if abs(detail_total - discount) > AMOUNT_EPS:
            raise RetailError(
                'RETAIL_TXN_DISCOUNT_SUM_MISMATCH',
                '折扣明细合计 %s ≠ 表头折扣 %s' % (detail_total, discount),
                {'discount_amount': str(discount),
                 'detail_total': str(detail_total)})
        per_line: Dict[int, Decimal] = {}
        for row in discounts:
            if not _is_payable_discount(row):
                continue
            line_no = int(row['line_no'])
            per_line[line_no] = per_line.get(line_no, _ZERO) + _dec(row['amount'])
        for line in lines:
            allocated = per_line.get(int(line['line_no']), _ZERO)
            if abs(allocated - _dec(line['discount_allocated'])) > AMOUNT_EPS:
                raise RetailError(
                    'RETAIL_TXN_DISCOUNT_SUM_MISMATCH',
                    '交易行 %s 分摊折扣不勾稽' % line['line_no'],
                    {'line_no': line['line_no']})

    def _assert_quantity_scale(self, quantity: Decimal, line_no: Any) -> None:
        exponent = quantity.as_tuple().exponent
        if isinstance(exponent, int) and exponent < -3:
            raise RetailError(
                'RETAIL_TXN_PRECISION_INVALID',
                '交易行 %s 数量最多 3 位小数：%s' % (line_no, quantity),
                {'line_no': line_no})

    def _assert_rule_snapshot(self, raw: Dict[str, Any], source: str) -> None:
        """V12：促销快照只校验引用存在且版本不超前，不重新求值（D-R45）。"""
        if source != 'promotion':
            return
        rule_id = raw.get('rule_id')
        if rule_id in (None, ''):
            raise RetailError(
                'RETAIL_TXN_PROMOTION_SNAPSHOT_STALE',
                '促销折扣缺少 rule_id 快照', {'field_name': 'rule_id'})
        rows = self._scoped_optional_rows(
            'SELECT id, version FROM %s WHERE id = ?' % RULE_TABLE,
            [as_int(rule_id)], RULE_TABLE)
        if rows is None:
            return  # 夹具缺表（fail-open）
        if not rows:
            raise RetailError(
                'RETAIL_TXN_PROMOTION_SNAPSHOT_STALE',
                '促销规则 %s 不存在（快照失效）' % rule_id,
                {'rule_id': rule_id})
        version = as_int(raw.get('rule_version'))
        current = as_int(rows[0].get('version'))
        if version and current and version > current:
            raise RetailError(
                'RETAIL_TXN_PROMOTION_SNAPSHOT_STALE',
                '促销规则 %s 快照版本 %s 超前当前版本 %s'
                % (rule_id, version, current),
                {'rule_id': rule_id, 'rule_version': version,
                 'current_version': current})

    def _assert_promotion_hits(self, hits: Iterable[Any], line_no: Any) -> None:
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            self._assert_rule_snapshot(hit, 'promotion')

    # ------------------------------------------------------------ 过账 / 作废
    def post(self, transaction_id: Any,
             actor: Optional[str] = None) -> Dict[str, Any]:
        """库存过账 / 重试（幂等；失败不回滚交易）。"""
        def load() -> Dict[str, Any]:
            transaction = self.require_transaction(transaction_id)
            status = str(transaction.get('status') or '')
            if status == STATUS_VOIDED:
                raise RetailError(
                    'RETAIL_TXN_STATE_INVALID',
                    '交易 %s 已作废，不能过账' % transaction_id,
                    {'transaction_id': transaction_id, 'status': status})
            return transaction

        def replay(row: Dict[str, Any]) -> Dict[str, Any]:
            return self._receipt(row, duplicate=True)

        def precheck(row: Dict[str, Any]) -> Dict[str, Any]:
            return {'lines': self.list_lines(row.get('id'))}

        def work(row: Dict[str, Any],
                 context: Dict[str, Any]) -> Dict[str, Any]:
            return retail_posting.post_transaction(
                self.ds, row, context['lines'], actor=actor)

        def apply_status(row: Dict[str, Any],
                         outcome: Dict[str, Any]) -> None:
            if outcome.get('posted'):
                values = {'posting_state': POSTING_POSTED,
                          'posting_error': None, 'updated_by': actor}
            else:
                values = {'posting_state': POSTING_FAILED,
                          'posting_error': outcome.get('error') or '过账失败',
                          'updated_by': actor}
            with transaction_scope(self.ds):
                self.ds.update(TXN_TABLE, row.get('id'), values)

        def after_commit(_row: Dict[str, Any],
                         outcome: Dict[str, Any]) -> None:
            if not outcome.get('posted'):
                refreshed = self.require_transaction(transaction_id)
                self._ensure_posting_task(refreshed, actor)

        outcome = DocumentLifecycleService(self.ds).run_confirmation(
            ConfirmationSpec(
                record_id=transaction_id,
                to_status=POSTING_POSTED,
                status_field='posting_state',
                load=load,
                replay=replay,
                precheck=precheck,
                work=work,
                apply_status=apply_status,
                after_commit=after_commit,
                action='post'))
        if outcome.replayed:
            return outcome.payload
        refreshed = self.require_transaction(transaction_id)
        return self._receipt(refreshed, duplicate=False)

    def void(self, transaction_id: Any, payload: Dict[str, Any] = None,
             actor: Optional[str] = None) -> Dict[str, Any]:
        """当日作废：新建反向交易 + 库存冲正，原单只改 ``status='voided'``。"""
        payload = dict(payload or {})
        transaction = self.require_transaction(transaction_id)
        if str(transaction.get('status') or '') == STATUS_VOIDED:
            reversal = self._find_reversal(transaction.get('id'))
            return {'original': transaction, 'reversal': reversal,
                    'duplicate': True,
                    'stock_docs': retail_posting.stock_doc_status(
                        self.ds, transaction.get('id'))}
        if str(transaction.get('status') or '') != STATUS_POSTED:
            raise RetailError(
                'RETAIL_TXN_NOT_POSTED',
                '只有 posted 交易可作废（当前 %s）' % transaction.get('status'),
                {'transaction_id': transaction_id,
                 'status': transaction.get('status')})
        self._assert_void_window(transaction)

        lines = self.list_lines(transaction.get('id'))
        discounts = self.list_discounts(transaction.get('id'))
        payments = self.list_payments(transaction.get('id'))
        stamp = now()
        reversal_values = self._reversal_header(
            transaction, actor, stamp, payload)
        with transaction_scope(self.ds):
            # [D14-13] 条件 UPDATE（CAS）：只有仍为 posted 才能抢占作废权；
            # 并发第二个请求 rowcount=0 → 不写反向交易，按已作废幂等返回。
            claimed = self._mark_voided(transaction.get('id'), actor)
            if claimed:
                reversal_id = self.ds.insert(TXN_TABLE, reversal_values)
                for line in lines:
                    values = dict(line)
                    values.pop('id', None)
                    values.update({
                        'transaction_id': reversal_id,
                        'quantity': -abs(float(line.get('quantity') or 0)),
                        'line_gross': -abs(float(line.get('line_gross') or 0)),
                        'discount_allocated': -abs(
                            float(line.get('discount_allocated') or 0)),
                        'line_net': -abs(float(line.get('line_net') or 0)),
                        'tax_amount': -abs(float(line.get('tax_amount') or 0)),
                        'created_at': stamp, 'created_by': actor,
                        'tenant_id': tenant_id(),
                    })
                    self.ds.insert(LINE_TABLE, values)
                for discount in discounts:
                    values = dict(discount)
                    values.pop('id', None)
                    values.update({
                        'transaction_id': reversal_id,
                        'amount': -abs(float(discount.get('amount') or 0)),
                        'created_at': stamp, 'created_by': actor,
                        'tenant_id': tenant_id(),
                    })
                    self.ds.insert(DISCOUNT_TABLE, values)
                for index, payment in enumerate(payments, start=1):
                    self.ds.insert(PAYMENT_TABLE, {
                        'transaction_id': reversal_id,
                        'line_no': index,
                        'direction': 'out',
                        'tender_type': payment.get('tender_type'),
                        'amount': abs(float(payment.get('amount') or 0)),
                        'external_ref': None,
                        'status': 'registered',
                        'authorized_at': None,
                        'captured_at': None,
                        'original_payment_id': payment.get('id'),
                        'created_at': stamp,
                        'created_by': actor,
                        'tenant_id': tenant_id(),
                    })
        if not claimed:
            return {'original': self.require_transaction(transaction.get('id')),
                    'reversal': self._find_reversal(transaction.get('id')),
                    'duplicate': True}

        outcome = retail_posting.reverse_transaction(
            self.ds, transaction.get('id'), actor=actor)
        posting_state = POSTING_POSTED if outcome.get('reversed') else POSTING_FAILED
        with transaction_scope(self.ds):
            self.ds.update(TXN_TABLE, reversal_id, {
                'posting_state': posting_state,
                'posting_error': (None if outcome.get('reversed')
                                  else outcome.get('error')),
            })
        reversal = self.require_transaction(reversal_id)
        if not outcome.get('reversed'):
            self._ensure_posting_task(reversal, actor)
        reason = str(payload.get('reason') or payload.get('reason_code')
                     or '').strip()
        log_retail_event(
            self.ds, object_type='retail_transaction',
            object_id=transaction.get('id'), action='void',
            actor=actor, device_id=transaction.get('device_id'),
            register_id=transaction.get('register_id'),
            store_id=transaction.get('store_id'),
            before={'status': STATUS_POSTED},
            after={'status': STATUS_VOIDED,
                   'reversal_transaction_id': reversal_id,
                   'posting_state': posting_state},
            reason_code=reason or None,
            extra={'reversal_transaction_id': reversal_id})
        self._reverse_member_points_on_void(
            transaction, reversal, reason, actor=actor)
        return {'original': self.require_transaction(transaction.get('id')),
                'reversal': reversal, 'duplicate': False,
                'stock_docs': outcome.get('stock_docs') or []}

    def sync(self, transaction_id: Any,
             payload: Dict[str, Any] = None,
             actor: Optional[str] = None) -> Dict[str, Any]:
        """迟到交易同步：只推进过账状态并回执 ``settlement_posted``，不改金额。"""
        transaction = self.require_transaction(transaction_id)
        if str(transaction.get('posting_state') or '') in (
                POSTING_PENDING, POSTING_FAILED):
            receipt = self.post(transaction.get('id'), actor=actor)
        else:
            receipt = self._receipt(transaction, duplicate=False)
        if as_int(transaction.get('is_offline')):
            try:
                receipt['offline'] = self._evaluate_offline_settlement(
                    self.require_transaction(transaction.get('id')), actor)
            except Exception as error:  # noqa: BLE001 - 离线评估失败不回滚
                logger.warning(
                    '[retail_offline] sync 离线评估失败 txn=%s: %s',
                    transaction.get('id'), error)
                self._audit_offline_eval_failed(transaction, actor, error)
        return receipt

    def _offline_elapsed(self, transaction: Dict[str, Any]):
        """离线补传时长（小时）与阈值（小时）；阈值缺失按 0 fail-closed。"""
        max_h = float(offline_max_hours(self.ds))
        occurred = _parse_ts(transaction.get('occurred_at'))
        submitted = _parse_ts(transaction.get('submitted_at'))
        if occurred is None or submitted is None:
            return 0.0, max_h
        seconds = (submitted - occurred).total_seconds()
        if seconds < 0:
            seconds = 0.0
        return round(seconds / 3600.0, 4), max_h

    def is_late_settlement(self, transaction: Dict[str, Any]) -> bool:
        """D-R48 / D-R55：班次已关或日结已过，或离线补传超窗 → 迟到（回执 ``false``）。"""
        if as_int(transaction.get('is_offline')):
            elapsed, max_h = self._offline_elapsed(transaction)
            if elapsed > max_h:
                return True
        shift_id = as_int(transaction.get('shift_id'))
        if shift_id:
            shift = self._scoped_optional_rows(
                'SELECT status FROM %s WHERE id = ?' % SHIFT_TABLE, [shift_id],
                SHIFT_TABLE)
            if shift and str(shift[0].get('status') or '') not in SHIFT_ACTIVE_STATUSES:
                return True
        store_id = as_int(transaction.get('store_id'))
        business_date = date_key(transaction.get('business_date'))
        if not store_id or not business_date:
            return False
        rows = self._scoped_optional_rows(
            'SELECT business_date, closed_at, status FROM %s WHERE store_id = ? '
            'AND business_date <= ? ORDER BY business_date DESC, id DESC '
            'LIMIT 1' % DAY_CLOSE_TABLE, [store_id, business_date],
            DAY_CLOSE_TABLE)
        if not rows:
            return False
        row = rows[0]
        if str(row.get('status') or '') != 'closed':
            return False
        closed_date = date_key(row.get('business_date'))
        if closed_date < business_date:
            return True
        closed_at = str(row.get('closed_at') or '')
        submitted_at = str(transaction.get('submitted_at') or '')
        return bool(closed_at and submitted_at and submitted_at > closed_at)

    # -------------------------------------------------------------- 内部工具
    def _receipt(self, transaction: Dict[str, Any],
                 duplicate: bool) -> Dict[str, Any]:
        late = self.is_late_settlement(transaction)
        return {
            'transaction': transaction,
            'transaction_id': transaction.get('id'),
            'receipt_no': transaction.get('receipt_no'),
            'status': transaction.get('status'),
            'posting_state': transaction.get('posting_state'),
            'settlement_posted': not late,
            'duplicate': duplicate,
            'amounts': {
                'gross': transaction.get('gross_amount'),
                'discount': transaction.get('discount_amount'),
                'net': transaction.get('net_amount'),
                'tax': transaction.get('tax_amount'),
                'rounding': transaction.get('rounding_amount'),
                'paid': transaction.get('paid_amount'),
                'change': transaction.get('change_amount'),
            },
            'warnings': [],
            'offline': self._offline_receipt_block(transaction),
        }

    # -------------------------------------------------- 离线差异 / 迟到评估
    def _offline_receipt_block(self, transaction: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not as_int(transaction.get('is_offline')):
            return None
        elapsed, max_h = self._offline_elapsed(transaction)
        return {
            'is_offline': True,
            'late_settlement': self.is_late_settlement(transaction),
            'elapsed_hours': elapsed,
            'max_hours': max_h,
            'price_diff': self._stored_price_diff(transaction),
        }

    def _stored_price_diff(self, transaction: Dict[str, Any]) -> Dict[str, Any]:
        tid = as_int(transaction.get('id'))
        threshold = float(price_diff_threshold(self.ds))
        submitted_net = float(transaction.get('net_amount') or 0.0)
        detail: Dict[str, Any] = {
            'reference_net': None,
            'submitted_net': submitted_net,
            'diff': None,
            'direction': None,
            'threshold': threshold,
            'applied': False,
        }
        rows = self._scoped_optional_rows(
            'SELECT payload FROM alert_events WHERE alert_key = ?',
            ['retail_transaction:%s:offline_price_diff' % tid],
            'alert_events') or []
        if rows:
            try:
                inputs = json.loads(rows[0].get('payload') or '{}')
            except (TypeError, ValueError):
                inputs = {}
            if not inputs.get('pricing_failed'):
                detail.update({
                    'reference_net': inputs.get('reference_net'),
                    'submitted_net': inputs.get('submitted_net', submitted_net),
                    'diff': inputs.get('diff'),
                    'direction': inputs.get('direction'),
                    'threshold': inputs.get('threshold', threshold),
                    'applied': True,
                })
            return detail
        adjustments = self._scoped_optional_rows(
            'SELECT id FROM %s WHERE transaction_id = ? AND source = ? '
            'AND line_no = 0' % DISCOUNT_TABLE, [tid, 'adjustment'],
            DISCOUNT_TABLE) or []
        if adjustments:
            detail['applied'] = True
        return detail

    def _has_offline_audit(self, object_id: Any, action: str) -> bool:
        rows = self._scoped_optional_rows(
            "SELECT id FROM audit_logs WHERE object_type = 'retail_transaction' "
            'AND object_id = ? AND action = ? LIMIT 1',
            [as_int(object_id), action], 'audit_logs')
        return bool(rows)

    def _ensure_offline_price_diff_task(self, transaction: Dict[str, Any],
                                        inputs: Dict[str, Any],
                                        actor: Optional[str]) -> Optional[str]:
        alert_key = ('retail_transaction:%s:offline_price_diff'
                     % transaction.get('id'))
        result = alert_event_service.report(
            self.ds, alert_type='offline_conflict', alert_key=alert_key,
            title='离线价差待核对：小票 %s' % transaction.get('receipt_no'),
            summary=('离线成交净额与服务端参考取价不一致；只派生 adjustment '
                     '行留痕，不改原单金额，须人工核对'),
            payload=dict(inputs, transaction_id=transaction.get('id'),
                         receipt_no=transaction.get('receipt_no'),
                         feature='offline_price_diff'),
            source='retail_transaction',
            actor=str(actor or 'system:retail'))
        return str(result.get('alert_key') or alert_key)

    def _audit_offline_eval_failed(self, transaction: Dict[str, Any],
                                   actor: Optional[str],
                                   error: Exception) -> None:
        try:
            log_retail_event(
                self.ds, object_type='retail_transaction',
                object_id=transaction.get('id'),
                action='offline_evaluation_failed',
                actor=actor, device_id=transaction.get('device_id'),
                register_id=transaction.get('register_id'),
                store_id=transaction.get('store_id'),
                after={'is_offline': True, 'error': str(error)[:500]})
        except Exception:  # noqa: BLE001 - 审计失败不阻断
            pass

    def _evaluate_offline_settlement(self, transaction: Dict[str, Any],
                                     actor: Optional[str] = None
                                     ) -> Dict[str, Any]:
        """离线差异与迟到评估（submit / sync 共用唯一实现，幂等）。"""
        tid = as_int(transaction.get('id'))
        store_id = as_int(transaction.get('store_id'))
        occurred_at = transaction.get('occurred_at')
        elapsed, max_h = self._offline_elapsed(transaction)
        late = self.is_late_settlement(transaction)
        threshold = price_diff_threshold(self.ds)
        submitted_net = float(transaction.get('net_amount') or 0.0)
        scope = {
            'actor': actor,
            'device_id': transaction.get('device_id'),
            'register_id': transaction.get('register_id'),
            'store_id': store_id,
        }
        price_diff: Dict[str, Any] = {
            'reference_net': None,
            'submitted_net': submitted_net,
            'diff': None,
            'direction': None,
            'threshold': float(threshold),
            'applied': False,
        }

        # 幂等锚：已存在 adjustment 派生行 → 跳过写入，返回既有摘要
        existing = self._scoped_optional_rows(
            'SELECT id FROM %s WHERE transaction_id = ? AND source = ? '
            'AND line_no = 0' % DISCOUNT_TABLE, [tid, 'adjustment'],
            DISCOUNT_TABLE) or []
        if existing:
            price_diff = self._stored_price_diff(transaction)
            return {
                'is_offline': True,
                'late_settlement': late,
                'elapsed_hours': elapsed,
                'max_hours': max_h,
                'price_diff': price_diff,
            }

        lines = self.list_lines(tid)
        quoted: Dict[str, Any] = {}
        try:
            quoted = quote_lines(
                self.ds, store_id=store_id, at=occurred_at,
                lines=[{'item_id': line.get('item_id'),
                        'quantity': line.get('quantity'),
                        'at': occurred_at} for line in lines])
        except Exception as error:  # noqa: BLE001 - 取价失败走失败留痕
            logger.warning(
                '[retail_offline] 参考取价失败 txn=%s: %s', tid, error)
            quoted = {'pricing_failed': True}
        pricing_failed = (bool(quoted.get('pricing_failed'))
                          or quoted.get('reference_net') is None)

        if pricing_failed:
            inputs = {
                'submitted_net': submitted_net,
                'pricing_failed': True,
                'threshold': float(threshold),
            }
            self._ensure_offline_price_diff_task(transaction, inputs, actor)
            if not self._has_offline_audit(tid, 'offline_price_diff'):
                log_retail_event(
                    self.ds, object_type='retail_transaction',
                    object_id=tid, action='offline_price_diff',
                    before={'net_amount': submitted_net},
                    after={'submitted_net': submitted_net,
                           'reference_net': None,
                           'pricing_failed': True,
                           'threshold': float(threshold)},
                    **scope)
        else:
            reference_net = float(quoted.get('reference_net'))
            diff_dec = _round2(Decimal(str(reference_net))
                               - Decimal(str(submitted_net)))
            diff = float(diff_dec)
            abs_diff = float(abs(diff_dec))
            direction = ('undercharge' if diff > 0
                         else 'overcharge' if diff < 0 else None)
            price_diff.update({
                'reference_net': reference_net,
                'submitted_net': submitted_net,
                'diff': diff,
                'direction': direction,
            })
            if diff_dec != 0 and Decimal(str(abs_diff)) >= threshold:
                price_diff['applied'] = True
                try:
                    with transaction_scope(self.ds):
                        self.ds.insert(DISCOUNT_TABLE, {
                            'transaction_id': tid,
                            'line_no': 0,
                            'source': 'adjustment',
                            'amount': abs_diff,
                            'affects_total': 0,
                            'promotion_id': None,
                            'rule_id': None,
                            'rule_version': None,
                            'tier_index': None,
                            'approved_by_employee_id': None,
                            'created_at': now(),
                            'created_by': actor,
                            'tenant_id': tenant_id(),
                        })
                except sqlite3.IntegrityError:
                    # 并发已派生：幂等忽略
                    pass
                self._ensure_offline_price_diff_task(transaction, {
                    'direction': direction,
                    'reference_net': reference_net,
                    'submitted_net': submitted_net,
                    'diff': diff,
                    'abs_diff': abs_diff,
                    'threshold': float(threshold),
                }, actor)
                if not self._has_offline_audit(tid, 'offline_price_diff'):
                    log_retail_event(
                        self.ds, object_type='retail_transaction',
                        object_id=tid, action='offline_price_diff',
                        before={'net_amount': submitted_net},
                        after={'reference_net': reference_net,
                               'submitted_net': submitted_net,
                               'diff': diff,
                               'direction': direction,
                               'abs_diff': abs_diff,
                               'threshold': float(threshold)},
                        **scope)

        # 离线超窗 + 离线卡支付 → 追加审计（不拒绝已收款补传，L1 支付域捕获）
        if elapsed > max_h:
            payments = self.list_payments(tid)
            card_allowed = 'card' in load_matrix(self.ds).get('tx_tenders', ())
            has_card = any(
                str(p.get('tender_type') or '') == 'card'
                and str(p.get('direction') or 'in') == 'in'
                for p in payments)
            if card_allowed and has_card and not self._has_offline_audit(
                    tid, 'offline_late_settlement'):
                log_retail_event(
                    self.ds, object_type='retail_transaction',
                    object_id=tid, action='offline_late_settlement',
                    before={'occurred_at': occurred_at,
                            'submitted_at': transaction.get('submitted_at')},
                    after={'late_reason': 'offline_window_exceeded',
                           'elapsed_hours': elapsed,
                           'max_hours': max_h},
                    extra={'card_capture_required': True},
                    **scope)

        return {
            'is_offline': True,
            'late_settlement': late,
            'elapsed_hours': elapsed,
            'max_hours': max_h,
            'price_diff': price_diff,
        }

    def _require_shift(self, shift_id: Any) -> Dict[str, Any]:
        shift_id = as_int(shift_id)
        if not shift_id:
            raise RetailError('RETAIL_TXN_REQUIRED_FIELD', '缺少班次 shift_id',
                              {'field_name': 'shift_id'})
        rows = self._scoped_optional_rows(
            'SELECT id, store_id, status FROM %s WHERE id = ?' % SHIFT_TABLE,
            [shift_id], SHIFT_TABLE)
        if not rows:
            raise RetailError('RETAIL_TXN_SHIFT_MISMATCH',
                              '班次 %s 不存在' % shift_id,
                              {'shift_id': shift_id})
        return rows[0]

    def _require_item(self, item_id: Any) -> Dict[str, Any]:
        rows = self._scoped_optional_rows(
            'SELECT id, code, base_uom, is_weighted, barcode FROM %s '
            'WHERE id = ?' % ITEM_TABLE, [item_id], ITEM_TABLE)
        if not rows:
            raise RetailError('RETAIL_TXN_ITEM_NOT_FOUND',
                              '商品 %s 不存在' % item_id, {'item_id': item_id})
        return rows[0]

    def _device_register(self, store_id: Any, device_id: str) -> Optional[int]:
        if not device_id:
            return None
        rows = self._scoped_optional_rows(
            'SELECT id FROM %s WHERE store_id = ? AND device_id = ? '
            "AND status = 'active' ORDER BY id LIMIT 1" % REGISTER_TABLE,
            [store_id, device_id], REGISTER_TABLE)
        return as_int(rows[0].get('id')) if rows else None

    def _assert_listing(self, item_id: Any, store_id: Any,
                        business_date: Any) -> None:
        """V5：listing 有效（可售 + 有效期 + 非禁售）。"""
        rows = self._scoped_optional_rows(
            'SELECT status, valid_from, valid_to FROM %s '
            'WHERE item_id = ? AND location_id = ?' % LISTING_TABLE,
            [item_id, store_id], LISTING_TABLE)
        if rows is None:
            return  # 夹具缺表（fail-open）
        day = date_key(business_date)
        for row in rows:
            if str(row.get('status') or '') != 'listed':
                continue
            valid_from = date_key(row.get('valid_from'))
            valid_to = date_key(row.get('valid_to'))
            if valid_from and valid_from > day:
                continue
            if valid_to and valid_to < day:
                continue
            return
        raise RetailError(
            'RETAIL_TXN_LISTING_INVALID',
            '商品 %s 在门店 %s 营业日 %s 无有效 listing'
            % (item_id, store_id, day),
            {'item_id': item_id, 'store_id': store_id,
             'business_date': day})

    def _assert_barcode(self, item: Dict[str, Any], raw: Dict[str, Any],
                        line_no: Any) -> None:
        """V6：称重商品必须由条码 / PLU 命中 ``item_barcodes``。"""
        if not as_int(item.get('is_weighted')):
            return
        barcode = str(raw.get('barcode_used') or raw.get('barcode') or '').strip()
        if not barcode:
            raise RetailError(
                'RETAIL_TXN_WEIGHTED_PLU_REQUIRED',
                '称重商品 %s（行 %s）必须扫入条码 / PLU'
                % (item.get('id'), line_no), {'line_no': line_no})
        rows = self._scoped_optional_rows(
            'SELECT id FROM %s WHERE item_id = ? AND barcode = ? '
            "AND status = 'active'" % BARCODE_TABLE,
            [item.get('id'), barcode], BARCODE_TABLE)
        if rows is None:
            # 夹具缺表：回落 items.barcode（派生镜像）
            if str(item.get('barcode') or '') == barcode:
                return
        elif rows:
            return
        raise RetailError(
            'RETAIL_TXN_WEIGHTED_PLU_REQUIRED',
            '称重商品 %s 的条码 %s 未命中 item_barcodes'
            % (item.get('id'), barcode), {'line_no': line_no})

    def _assert_void_window(self, transaction: Dict[str, Any]) -> None:
        store_id = as_int(transaction.get('store_id'))
        business_date = date_key(transaction.get('business_date'))
        profile = StoreProfileService(self.ds).find_by_location(store_id)
        cutoff = (profile or {}).get('day_cutoff_time')
        today = resolve_business_date(now(), cutoff)
        if business_date != today:
            raise RetailError(
                'RETAIL_TXN_VOID_WINDOW_EXPIRED',
                '交易营业日 %s 非当前营业日 %s（跨日作废禁止，请走退货）'
                % (business_date, today),
                {'transaction_id': transaction.get('id'),
                 'business_date': business_date, 'current_business_date': today})
        rows = self._scoped_optional_rows(
            'SELECT id FROM %s WHERE store_id = ? AND business_date = ? '
            "AND status = 'closed'" % DAY_CLOSE_TABLE,
            [store_id, business_date], DAY_CLOSE_TABLE)
        if rows:
            raise RetailError(
                'RETAIL_TXN_VOID_WINDOW_EXPIRED',
                '营业日 %s 已日结，不能作废（请走退货）' % business_date,
                {'transaction_id': transaction.get('id'),
                 'business_date': business_date})

    def _mark_voided(self, transaction_id: Any,
                     actor: Optional[str]) -> bool:
        """CAS 置 ``voided``（仅 ``posted`` 可迁移），返回是否命中该行。

        [B8a 2026-12-16] 状态写走 `apply_state`（边声明见 retail_transactions.yaml
        `transitions: void`），保留原状态审计口径与并发冲突返回 False 的幂等语义。
        """
        from meta.core.state_action import apply_state
        from meta.core.transition_service import TransitionConflict

        try:
            apply_state(
                self.ds, 'retail_transaction', TXN_TABLE, 'void',
                transaction_id, extra_fields={'updated_by': actor},
                updated_at_column=None, audit=False)
            return True
        except TransitionConflict as error:
            if error.code in ('E_STATE_CONFLICT', 'E_TRANSITION_NOT_ALLOWED'):
                return False
            raise

    def _find_reversal(self, transaction_id: Any) -> Optional[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds, 'SELECT * FROM %s WHERE reversal_of_transaction_id = ? '
            'ORDER BY id LIMIT 1' % TXN_TABLE,
            [transaction_id], TXN_TABLE)
        return rows[0] if rows else None

    def _reversal_header(self, transaction: Dict[str, Any], actor: Optional[str],
                         stamp: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        original_no = str(transaction.get('receipt_no') or '')
        reversal_no = ('R' + original_no)[:40]
        local_seq = -abs(as_int(transaction.get('local_seq'))) or -1
        return {
            'store_id': transaction.get('store_id'),
            'register_id': transaction.get('register_id'),
            'shift_id': transaction.get('shift_id'),
            'business_date': transaction.get('business_date'),
            'receipt_no': reversal_no,
            'device_id': transaction.get('device_id'),
            'local_seq': local_seq,
            'occurred_at': stamp,
            'submitted_at': stamp,
            'channel': transaction.get('channel') or 'pos',
            'external_order_ref': None,
            'currency': transaction.get('currency') or 'CNY',
            'gross_amount': -abs(float(transaction.get('gross_amount') or 0)),
            'discount_amount': -abs(float(transaction.get('discount_amount') or 0)),
            'net_amount': -abs(float(transaction.get('net_amount') or 0)),
            'tax_amount': -abs(float(transaction.get('tax_amount') or 0)),
            'rounding_amount': -abs(float(transaction.get('rounding_amount') or 0)),
            'paid_amount': -abs(float(transaction.get('paid_amount') or 0)),
            'change_amount': -abs(float(transaction.get('change_amount') or 0)),
            'member_ref': transaction.get('member_ref'),
            'status': STATUS_POSTED,
            'posting_state': POSTING_PENDING,
            'posting_error': None,
            'operated_by_employee_id': (
                as_int(payload.get('operated_by_employee_id'))
                or transaction.get('operated_by_employee_id')),
            'reversal_of_transaction_id': transaction.get('id'),
            'created_at': stamp,
            'created_by': actor,
            'tenant_id': tenant_id(),
        }

    def _scoped_optional_rows(self, sql: str, params: Sequence[Any],
                              table: str) -> Optional[List[Dict[str, Any]]]:
        """可选表查询（租户作用域）：表 / 列缺失返回 ``None``（fail-open），空结果返回 ``[]``。"""
        try:
            rows = scoped_rows(self.ds, sql, list(params), table)
        except Exception:  # noqa: BLE001 - 精简夹具缺表
            return None
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------ 任务
    def _ensure_late_task(self, transaction: Dict[str, Any],
                          actor: Optional[str]) -> Optional[str]:
        inputs = {'transaction_id': transaction.get('id'),
                  'receipt_no': transaction.get('receipt_no'),
                  'business_date': transaction.get('business_date')}
        if as_int(transaction.get('is_offline')):
            elapsed, max_h = self._offline_elapsed(transaction)
            if elapsed > max_h:
                inputs.update({
                    'late_reason': 'offline_window_exceeded',
                    'elapsed_hours': elapsed,
                    'max_hours': max_h,
                })
        return self._ensure_task(
            origin_key='retail_transaction:%s:late_settlement'
                       % transaction.get('id'),
            title='迟到交易补结算：小票 %s' % transaction.get('receipt_no'),
            description=('交易在班次已关 / 日结已过或离线补传超窗后送达，回执 '
                         'settlement_posted=false；须由日结后调整凭证处理，'
                         '不得回改交易或原日结快照'),
            inputs=inputs,
            actor=actor,
        )

    def _ensure_posting_task(self, transaction: Dict[str, Any],
                             actor: Optional[str]) -> Optional[str]:
        return self._ensure_task(
            origin_key='retail_transaction:%s:post' % transaction.get('id'),
            title='交易库存过账失败：小票 %s' % transaction.get('receipt_no'),
            description=('交易已落账但库存过账失败（%s）；须重试 '
                         'retail_transaction.post，不得改交易金额'
                         % (transaction.get('posting_error') or '未知原因')),
            inputs={'transaction_id': transaction.get('id'),
                    'receipt_no': transaction.get('receipt_no'),
                    'posting_error': transaction.get('posting_error')},
            actor=actor,
        )

    def _ensure_task(self, origin_key: str, title: str, description: str,
                     inputs: Dict[str, Any],
                     actor: Optional[str],
                     task_kind: Optional[str] = None) -> Optional[str]:
        def factory() -> Dict[str, Any]:
            row = {
                'title': title,
                'description': description,
                'type': 'story',
                'status': 'pending',
                'priority': 'P1',
                'executor_type': 'human',
                'assign_policy': 'claim',
                'inputs': json.dumps(inputs, ensure_ascii=False),
                'doc_ref': str(inputs.get('transaction_id')),
                'doc_ref_type': 'retail_transaction',
                'doc_ref_id': str(inputs.get('transaction_id')),
                'created_by': actor,
                'created_at': now(),
                'tenant_id': tenant_id(),
            }
            if task_kind:
                row['task_kind'] = task_kind
            return row

        task_id, _created = ensure_task(
            self.ds, key={'origin_key': origin_key}, factory=factory)
        return task_id
