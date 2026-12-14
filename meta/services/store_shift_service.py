# -*- coding: utf-8 -*-
"""零售 D11 · R1 收银班次服务（开班 / 挂起 / 盲关 / 关账 / 声明）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §4.4.2 / §4.4.3 / §12.3

状态机（§4.4.2）:

    open ──suspend──> suspended ──resume──> open
     │  └──blind_close──────────┘──> blind_closed ──declare + close──> closed
     └──void（仅无 posted 交易）──────────────────────────────────────> voided

不变量:
  1. 同一 ``register_id`` 同时刻最多一个 ``open|suspended`` 班次（partial unique
     index + 服务层预检）；``blind_closed`` 已释放收银台，允许同台开新班；
  2. ``blind_closed → open`` / ``closed → open`` 禁止，``closed|voided`` 是终态；
  3. ``blind_close`` 前置：``retail_transactions.posting_state='pending'`` 必须为 0，
     否则需 ``force=true`` + ``force_reason``（写审计由调用方落）；
  4. 班次不落销售汇总字段：班次合计 / 支付合计由交易表派生视图给出；
  5. 声明只追加不覆盖；``start_amount`` 每班恰好一次且必须早于首笔 posted 交易；
     盲关后补录 ``is_post_blind=1`` 且 ``note`` 必填；
  6. ``business_date`` 开班时按 ``store_profile.day_cutoff_time`` 冻结（D-R17）。
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, time as dtime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.coercion import as_bool, as_int
from meta.services.retail_common import (
    RetailError, now, scoped_rows, tenant_id, transaction_scope,
)
from meta.services.store_profile_service import StoreProfileService

SHIFT_TABLE = 'store_shifts'
REGISTER_TABLE = 'store_cash_registers'
CALENDAR_TABLE = 'store_calendars'
DECLARATION_TABLE = 'store_shift_declarations'
DRAWER_TABLE = 'cash_drawer_sessions'
TXN_TABLE = 'retail_transactions'

STATUS_OPEN = 'open'
STATUS_SUSPENDED = 'suspended'
STATUS_BLIND_CLOSED = 'blind_closed'
STATUS_CLOSED = 'closed'
STATUS_VOIDED = 'voided'

SHIFT_STATUSES = frozenset({
    STATUS_OPEN, STATUS_SUSPENDED, STATUS_BLIND_CLOSED,
    STATUS_CLOSED, STATUS_VOIDED,
})
ACTIVE_STATUSES = frozenset({STATUS_OPEN, STATUS_SUSPENDED})
DECLARABLE_STATUSES = frozenset({
    STATUS_OPEN, STATUS_SUSPENDED, STATUS_BLIND_CLOSED,
})

DECLARATION_START_AMOUNT = 'start_amount'
DECLARATION_TENDER = 'tender_declaration'
DECLARATION_TYPES = frozenset({DECLARATION_START_AMOUNT, DECLARATION_TENDER})
TENDER_CASH = 'cash'

CALENDAR_BLOCKED_STATUSES = frozenset({'closed', 'holiday'})
REGISTER_ACTIVE = 'active'


def resolve_business_date(moment: Any = None,
                          cutoff_time: Any = '00:00') -> str:
    """按营业日切点换算 ``business_date``（早于切点归前一营业日，D-R17）。

    ``moment`` 可传 ``datetime`` / ``YYYY-MM-DD[ HH:MM[:SS]]``；空值取当前时刻。
    """
    if isinstance(moment, datetime):
        stamp = moment
    elif isinstance(moment, date):
        stamp = datetime.combine(moment, dtime(0, 0))
    elif moment in (None, ''):
        stamp = datetime.now()
    else:
        text = str(moment).strip().replace('T', ' ')
        try:
            stamp = datetime.fromisoformat(text)
        except ValueError as exc:
            raise RetailError('SHIFT_BUSINESS_DATE_INVALID',
                              '营业日格式非法: %r' % moment,
                              {'field_name': 'business_date'}) from exc

    cutoff = _parse_cutoff(cutoff_time)
    business_day = stamp.date()
    if stamp.time() < cutoff:
        business_day -= timedelta(days=1)
    return business_day.isoformat()


def _parse_cutoff(value: Any) -> dtime:
    text = str(value or '00:00').strip()
    for fmt in ('%H:%M', '%H:%M:%S'):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    raise RetailError('STORE_DAY_CUTOFF_INVALID',
                      '营业日切点格式非法（HH:MM[:SS]）: %r' % value,
                      {'field_name': 'day_cutoff_time'})


def _date_key(value: Any) -> str:
    text = str(value or '').strip().replace('T', ' ')
    return text[:10]


class StoreShiftService:
    """收银班次四态流转与三段声明。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读
    def get_shift(self, shift_id: Any) -> Optional[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds, 'SELECT * FROM store_shifts WHERE id = ?',
            [shift_id], SHIFT_TABLE)
        return rows[0] if rows else None

    def require_shift(self, shift_id: Any) -> Dict[str, Any]:
        shift = self.get_shift(shift_id)
        if shift is None:
            raise RetailError('SHIFT_NOT_FOUND', '班次不存在: %s' % shift_id,
                              {'shift_id': shift_id})
        return shift

    def list_declarations(self, shift_id: Any) -> List[Dict[str, Any]]:
        return scoped_rows(
            self.ds,
            'SELECT * FROM store_shift_declarations WHERE shift_id = ? '
            'ORDER BY declared_at ASC, id ASC',
            [shift_id], DECLARATION_TABLE)

    # ---------------------------------------------------------------- 开班
    def open_shift(self, payload: Dict[str, Any],
                   actor: Optional[str] = None) -> Dict[str, Any]:
        """开班：校验 profile / 收银台 / 营业日历 / 同台互斥后写入 ``open``。"""
        payload = dict(payload or {})
        store_id = as_int(payload.get('store_id'))
        register_id = as_int(payload.get('register_id'))
        opened_by = as_int(payload.get('opened_by_employee_id'))
        missing = [name for name, value in (
            ('store_id', store_id),
            ('register_id', register_id),
            ('opened_by_employee_id', opened_by),
        ) if value is None]
        if missing:
            raise RetailError('SHIFT_OPEN_FIELDS_REQUIRED',
                              '开班缺少必填字段: %s' % ', '.join(missing),
                              {'missing': missing})

        profile = StoreProfileService(self.ds).require_active_profile(store_id)
        self._require_register(register_id, store_id)

        force = as_bool(payload.get('force'))
        force_reason = str(payload.get('force_reason') or '').strip()
        if force and not force_reason:
            raise RetailError(
                'SHIFT_FORCE_REASON_REQUIRED',
                '强制开班必须填写 force_reason',
                {'field_name': 'force_reason'})

        business_date = (_date_key(payload.get('business_date'))
                         or resolve_business_date(None,
                                                  profile.get('day_cutoff_time')))
        if not business_date:
            raise RetailError('SHIFT_BUSINESS_DATE_INVALID', '营业日为空',
                              {'field_name': 'business_date'})

        calendar_status = self._calendar_status(store_id, business_date)
        if calendar_status in CALENDAR_BLOCKED_STATUSES and not force:
            raise RetailError(
                'SHIFT_DAY_CLOSED',
                '门店 %s 营业日 %s 为 %s，不能开班（如需开班请带 force）'
                % (store_id, business_date, calendar_status),
                {'store_id': store_id, 'business_date': business_date,
                 'calendar_status': calendar_status})

        occupied = self._active_shift_on_register(register_id)
        if occupied is not None:
            raise RetailError(
                'SHIFT_REGISTER_OCCUPIED',
                '收银台 %s 已有 %s 班次（%s），不能重复开班'
                % (register_id, occupied.get('status'), occupied.get('shift_no')),
                {'register_id': register_id,
                 'shift_id': occupied.get('id'),
                 'status': occupied.get('status')})

        shift_no = str(payload.get('shift_no') or '').strip()
        if not shift_no:
            shift_no = self._next_shift_no(store_id, business_date, register_id)
        if self._shift_no_exists(store_id, business_date, register_id, shift_no):
            raise RetailError(
                'SHIFT_NO_DUPLICATE',
                '门店 %s 营业日 %s 收银台 %s 班次号 %s 已存在'
                % (store_id, business_date, register_id, shift_no),
                {'field_name': 'shift_no', 'shift_no': shift_no})

        opened_at = str(payload.get('opened_at') or now())
        values = {
            'store_id': store_id,
            'register_id': register_id,
            'business_date': business_date,
            'shift_no': shift_no,
            'opened_by_employee_id': opened_by,
            'opened_at': opened_at,
            'status': STATUS_OPEN,
            'tenant_id': tenant_id(),
            'created_at': now(),
            'created_by': actor,
        }
        with transaction_scope(self.ds):
            try:
                shift_id = self.ds.insert(SHIFT_TABLE, values)
            except sqlite3.IntegrityError as exc:
                raise RetailError(
                    'SHIFT_CONFLICT',
                    '班次写入冲突（同台占用或班次号重复）: %s' % exc,
                    {'register_id': register_id, 'shift_no': shift_no}) from exc
        return self.get_shift(shift_id) or {}

    # ------------------------------------------------------------ 挂起 / 恢复
    def suspend_shift(self, shift_id: Any,
                      actor: Optional[str] = None) -> Dict[str, Any]:
        return self._transition(shift_id, STATUS_OPEN, STATUS_SUSPENDED,
                                actor=actor)

    def resume_shift(self, shift_id: Any,
                     actor: Optional[str] = None) -> Dict[str, Any]:
        return self._transition(shift_id, STATUS_SUSPENDED, STATUS_OPEN,
                                actor=actor)

    # ---------------------------------------------------------------- 盲关
    def blind_close_shift(self, shift_id: Any,
                          payload: Dict[str, Any] = None,
                          actor: Optional[str] = None) -> Dict[str, Any]:
        """盲关：``open|suspended → blind_closed``，并释放收银台。"""
        payload = dict(payload or {})
        shift = self.require_shift(shift_id)
        if shift.get('status') not in ACTIVE_STATUSES:
            raise RetailError(
                'SHIFT_STATE_INVALID',
                '班次 %s 处于 %s，不能盲关' % (shift_id, shift.get('status')),
                {'shift_id': shift_id, 'status': shift.get('status')})

        force = as_bool(payload.get('force'))
        force_reason = str(payload.get('force_reason') or '').strip()
        if force and not force_reason:
            raise RetailError(
                'SHIFT_FORCE_REASON_REQUIRED',
                '强制盲关必须填写 force_reason',
                {'field_name': 'force_reason'})
        pending = self._pending_posting_count(shift_id)
        if pending and not force:
            raise RetailError(
                'SHIFT_PENDING_POSTING',
                '班次 %s 仍有 %s 笔待过账交易，不能盲关（如需强制请带 force）'
                % (shift_id, pending),
                {'shift_id': shift_id, 'pending_posting': pending})

        self.ds.update(SHIFT_TABLE, shift_id, {
            'status': STATUS_BLIND_CLOSED,
            'blind_closed_at': str(payload.get('blind_closed_at') or now()),
            'updated_by': actor,
        })
        return self.get_shift(shift_id) or {}

    # ---------------------------------------------------------------- 关账
    def close_shift(self, shift_id: Any, payload: Dict[str, Any] = None,
                    actor: Optional[str] = None) -> Dict[str, Any]:
        """关账：``blind_closed → closed``；现金盘点声明缺失即拒。"""
        payload = dict(payload or {})
        shift = self.require_shift(shift_id)
        if shift.get('status') != STATUS_BLIND_CLOSED:
            raise RetailError(
                'SHIFT_STATE_INVALID',
                '班次 %s 处于 %s，只有 blind_closed 可关账'
                % (shift_id, shift.get('status')),
                {'shift_id': shift_id, 'status': shift.get('status')})
        if not self._has_cash_declaration(shift_id):
            raise RetailError(
                'SHIFT_CASH_COUNT_MISSING',
                '班次 %s 缺少现金盘点声明（tender_declaration + cash），不能关账'
                % shift_id,
                {'shift_id': shift_id})

        closed_by = (as_int(payload.get('closed_by_employee_id'))
                     or as_int(actor)
                     or as_int(shift.get('opened_by_employee_id')))
        self.ds.update(SHIFT_TABLE, shift_id, {
            'status': STATUS_CLOSED,
            'closed_at': str(payload.get('closed_at') or now()),
            'closed_by_employee_id': closed_by,
            'updated_by': actor,
        })
        return self.get_shift(shift_id) or {}

    # ---------------------------------------------------------------- 作废
    def void_shift(self, shift_id: Any, payload: Dict[str, Any] = None,
                   actor: Optional[str] = None) -> Dict[str, Any]:
        """作废：仅无 posted 交易的 ``open|suspended`` 班次可作废。"""
        payload = dict(payload or {})
        reason = str(payload.get('reason') or '').strip()
        if not reason:
            raise RetailError('SHIFT_VOID_REASON_REQUIRED',
                              '作废班次必须填写 reason',
                              {'field_name': 'reason'})
        shift = self.require_shift(shift_id)
        if shift.get('status') not in ACTIVE_STATUSES:
            raise RetailError(
                'SHIFT_STATE_INVALID',
                '班次 %s 处于 %s，不能作废' % (shift_id, shift.get('status')),
                {'shift_id': shift_id, 'status': shift.get('status')})
        posted = self._posted_count(shift_id)
        if posted:
            raise RetailError(
                'SHIFT_HAS_POSTED_TXN',
                '班次 %s 已有 %s 笔 posted 交易，不能作废' % (shift_id, posted),
                {'shift_id': shift_id, 'posted_transactions': posted})

        self.ds.update(SHIFT_TABLE, shift_id, {
            'status': STATUS_VOIDED,
            'updated_by': actor,
        })
        return self.get_shift(shift_id) or {}

    # ---------------------------------------------------------------- 声明
    def add_declaration(self, shift_id: Any, payload: Dict[str, Any],
                        actor: Optional[str] = None) -> Dict[str, Any]:
        """追加声明：起始金额每班一次；盲关后补录只追加、不覆盖。"""
        payload = dict(payload or {})
        shift = self.require_shift(shift_id)
        status = shift.get('status')
        if status not in DECLARABLE_STATUSES:
            raise RetailError(
                'SHIFT_STATE_INVALID',
                '班次 %s 处于 %s，不能追加声明' % (shift_id, status),
                {'shift_id': shift_id, 'status': status})

        declaration_type = str(payload.get('type') or '').strip()
        if declaration_type not in DECLARATION_TYPES:
            raise RetailError(
                'SHIFT_DECLARATION_TYPE_INVALID',
                '未知声明类型: %r' % payload.get('type'),
                {'field_name': 'type'})

        amount = self._declaration_amount(payload.get('amount'))
        declared_by = as_int(payload.get('declared_by_employee_id'))
        if declared_by is None:
            raise RetailError('SHIFT_DECLARATION_FIELDS_REQUIRED',
                              '声明缺少 declared_by_employee_id',
                              {'missing': ['declared_by_employee_id']})

        tender_type = str(payload.get('tender_type') or '').strip()
        if declaration_type == DECLARATION_START_AMOUNT:
            if tender_type and tender_type != TENDER_CASH:
                raise RetailError(
                    'SHIFT_START_AMOUNT_TENDER_INVALID',
                    '初始金额声明的支付方式恒为 cash: %r' % tender_type,
                    {'field_name': 'tender_type'})
            tender_type = TENDER_CASH
            if self._start_amount_count(shift_id):
                raise RetailError(
                    'SHIFT_START_AMOUNT_EXISTS',
                    '班次 %s 已有初始金额声明（每班恰好一次）' % shift_id,
                    {'shift_id': shift_id})
        elif not tender_type:
            raise RetailError('SHIFT_DECLARATION_FIELDS_REQUIRED',
                              '支付方式声明缺少 tender_type',
                              {'missing': ['tender_type']})

        declared_at = str(payload.get('declared_at') or now())
        if declaration_type == DECLARATION_START_AMOUNT:
            first_posted = self._first_posted_at(shift_id)
            if first_posted and declared_at > first_posted:
                raise RetailError(
                    'SHIFT_START_AMOUNT_LATE',
                    '起始金额必须早于首笔 posted 交易（%s）' % first_posted,
                    {'shift_id': shift_id, 'first_posted_at': first_posted})

        is_post_blind = as_bool(payload.get('is_post_blind'))
        note = str(payload.get('note') or '').strip()
        if status == STATUS_BLIND_CLOSED:
            if not note:
                raise RetailError(
                    'SHIFT_POST_BLIND_REASON_REQUIRED',
                    '盲关后补录声明必须填写 note',
                    {'field_name': 'note'})
            is_post_blind = True
        elif is_post_blind:
            raise RetailError(
                'SHIFT_POST_BLIND_NOT_BLIND_CLOSED',
                '班次 %s 尚未盲关，不能标记 post_blind' % shift_id,
                {'shift_id': shift_id, 'status': status})

        values = {
            'shift_id': shift_id,
            'type': declaration_type,
            'tender_type': tender_type,
            'amount': amount,
            'declared_by_employee_id': declared_by,
            'declared_at': declared_at,
            'is_post_blind': 1 if is_post_blind else 0,
            'note': note or None,
            'tenant_id': tenant_id(),
            'created_at': now(),
            'created_by': actor,
        }
        with transaction_scope(self.ds):
            declaration_id = self.ds.insert(DECLARATION_TABLE, values)
            if declaration_type == DECLARATION_START_AMOUNT:
                # D-R22：钱箱 opening_float 只能由 start_amount 派生回填。
                self._sync_opening_float(shift_id, amount)
        return self._load_declaration(declaration_id)

    # ---------------------------------------------------------------- 内部
    def _transition(self, shift_id: Any, from_status: str, to_status: str,
                    actor: Optional[str] = None) -> Dict[str, Any]:
        shift = self.require_shift(shift_id)
        if shift.get('status') != from_status:
            raise RetailError(
                'SHIFT_STATE_INVALID',
                '班次 %s 处于 %s，不能转为 %s'
                % (shift_id, shift.get('status'), to_status),
                {'shift_id': shift_id, 'status': shift.get('status')})
        self.ds.update(SHIFT_TABLE, shift_id, {
            'status': to_status,
            'updated_by': actor,
        })
        return self.get_shift(shift_id) or {}

    def _require_register(self, register_id: Any, store_id: Any) -> Dict[str, Any]:
        rows = scoped_rows(
            self.ds, 'SELECT * FROM store_cash_registers WHERE id = ?',
            [register_id], REGISTER_TABLE)
        register = rows[0] if rows else None
        if register is None:
            raise RetailError('SHIFT_REGISTER_NOT_FOUND',
                              '收银台不存在: %s' % register_id,
                              {'register_id': register_id})
        if as_int(register.get('store_id')) != as_int(store_id):
            raise RetailError(
                'SHIFT_REGISTER_STORE_MISMATCH',
                '收银台 %s 不属于门店 %s' % (register_id, store_id),
                {'register_id': register_id, 'store_id': store_id})
        if str(register.get('status') or '').strip() != REGISTER_ACTIVE:
            raise RetailError(
                'SHIFT_REGISTER_INACTIVE',
                '收银台 %s 已停用' % register_id,
                {'register_id': register_id, 'status': register.get('status')})
        return register

    def _calendar_status(self, store_id: Any,
                         business_date: str) -> Optional[str]:
        rows = scoped_rows(
            self.ds,
            'SELECT status FROM store_calendars WHERE store_id = ? '
            'AND date(business_date) = ? ORDER BY id DESC LIMIT 1',
            [store_id, _date_key(business_date)], CALENDAR_TABLE)
        return str(rows[0].get('status')) if rows else None

    def _active_shift_on_register(self, register_id: Any) -> Optional[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds,
            "SELECT id, shift_no, status FROM store_shifts "
            "WHERE register_id = ? AND status IN ('open', 'suspended') "
            'ORDER BY id DESC LIMIT 1',
            [register_id], SHIFT_TABLE)
        return rows[0] if rows else None

    def _shift_no_exists(self, store_id: Any, business_date: str,
                         register_id: Any, shift_no: str) -> bool:
        rows = scoped_rows(
            self.ds,
            'SELECT id FROM store_shifts WHERE store_id = ? '
            'AND date(business_date) = ? AND register_id = ? AND shift_no = ? '
            'LIMIT 1',
            [store_id, _date_key(business_date), register_id, shift_no],
            SHIFT_TABLE)
        return bool(rows)

    def _next_shift_no(self, store_id: Any, business_date: str,
                       register_id: Any) -> str:
        rows = scoped_rows(
            self.ds,
            'SELECT COUNT(*) AS n FROM store_shifts WHERE store_id = ? '
            'AND date(business_date) = ? AND register_id = ?',
            [store_id, _date_key(business_date), register_id], SHIFT_TABLE)
        used = int(rows[0].get('n') or 0) if rows else 0
        return '%03d' % (used + 1)

    def _start_amount_count(self, shift_id: Any) -> int:
        rows = scoped_rows(
            self.ds,
            "SELECT COUNT(*) AS n FROM store_shift_declarations "
            "WHERE shift_id = ? AND type = 'start_amount'",
            [shift_id], DECLARATION_TABLE)
        return int(rows[0].get('n') or 0) if rows else 0

    def _has_cash_declaration(self, shift_id: Any) -> bool:
        rows = scoped_rows(
            self.ds,
            "SELECT id FROM store_shift_declarations WHERE shift_id = ? "
            "AND type = 'tender_declaration' AND tender_type = 'cash' LIMIT 1",
            [shift_id], DECLARATION_TABLE)
        return bool(rows)

    def _load_declaration(self, declaration_id: Any) -> Dict[str, Any]:
        rows = scoped_rows(
            self.ds, 'SELECT * FROM store_shift_declarations WHERE id = ?',
            [declaration_id], DECLARATION_TABLE)
        return rows[0] if rows else {}

    def _sync_opening_float(self, shift_id: Any, amount: float) -> None:
        if not self._table_exists(DRAWER_TABLE):
            return
        self.ds.execute(
            'UPDATE cash_drawer_sessions SET opening_float = ? '
            'WHERE shift_id = ? AND tenant_id = ?',
            [amount, shift_id, tenant_id()])

    def _table_exists(self, table_name: str) -> bool:
        rows = scoped_rows(
            self.ds,
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            [table_name], 'sqlite_master')
        return bool(rows)

    def _pending_posting_count(self, shift_id: Any) -> int:
        if not self._table_exists(TXN_TABLE):
            return 0
        rows = scoped_rows(
            self.ds,
            "SELECT COUNT(*) AS n FROM retail_transactions "
            "WHERE shift_id = ? AND posting_state = 'pending'",
            [shift_id], TXN_TABLE)
        return int(rows[0].get('n') or 0) if rows else 0

    def _posted_count(self, shift_id: Any) -> int:
        if not self._table_exists(TXN_TABLE):
            return 0
        rows = scoped_rows(
            self.ds,
            "SELECT COUNT(*) AS n FROM retail_transactions "
            "WHERE shift_id = ? AND status = 'posted'",
            [shift_id], TXN_TABLE)
        return int(rows[0].get('n') or 0) if rows else 0

    def _first_posted_at(self, shift_id: Any) -> Optional[str]:
        if not self._table_exists(TXN_TABLE):
            return None
        rows = scoped_rows(
            self.ds,
            "SELECT MIN(occurred_at) AS first_at FROM retail_transactions "
            "WHERE shift_id = ? AND status = 'posted'",
            [shift_id], TXN_TABLE)
        value = rows[0].get('first_at') if rows else None
        return str(value) if value else None

    @staticmethod
    def _declaration_amount(value: Any) -> float:
        if value is None or value == '':
            raise RetailError('SHIFT_DECLARATION_AMOUNT_INVALID',
                              '声明缺少 amount', {'field_name': 'amount'})
        try:
            amount = float(value)
        except (TypeError, ValueError):
            raise RetailError('SHIFT_DECLARATION_AMOUNT_INVALID',
                              '声明金额必须是数字: %r' % value,
                              {'field_name': 'amount'})
        if amount < 0:
            raise RetailError('SHIFT_DECLARATION_AMOUNT_INVALID',
                              '声明金额必须 ≥ 0: %r' % amount,
                              {'field_name': 'amount'})
        return amount
