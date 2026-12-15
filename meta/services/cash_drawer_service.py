# -*- coding: utf-8 -*-
"""零售 D11 · R1 钱箱会话服务（开箱 / 关箱 / 现金差异）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §4.4.16 / §12.3

口径:
  · ``opening_float`` 是派生快照：只能由 ``store_shift_declaration(type='start_amount')``
    回填，本服务拒绝外部独立录入（D-R22）；
  · ``shift_id`` 只能指向 ``status='open'`` 的班次；班次关闭后不得新开钱箱；
  · 手工开钱箱（``is_forced_open=true``）必须填 ``force_reason``（审计由调用方落，D-R18）；
  · 溢短 = ``closing_count - expected_cash``，只记录不调账，差异进日结与 ``tasks``（D-R9）；
  · 现金合计只有一个入口（D-R31 / SSOT #4）：``cash_totals(shift_id)`` 供关箱与
    日结共用，``day_totals(store_id, business_date)`` 供 R6 日结快照，禁止另写 SUM；
  · ``expected_cash`` = 备用金 + 现金收付净额；R1 无交易表时退化为备用金，
    R4 起由 ``retail_payments``（cash + registered，join posted 交易）派生。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.coercion import as_bool, as_int
from meta.services.retail_audit import log_retail_event
from meta.services.retail_common import (
    RetailError, date_key, now, scoped_rows, tenant_id, transaction_scope,
)
from meta.services.store_shift_service import (
    DECLARATION_TABLE, DRAWER_TABLE, SHIFT_TABLE, STATUS_OPEN,
    StoreShiftService,
)

PAYMENT_TABLE = 'retail_payments'
TXN_TABLE = 'retail_transactions'
RETURN_TABLE = 'retail_returns'

SESSION_OPEN = 'open'
SESSION_CLOSED = 'closed'


class CashDrawerService:
    """钱箱会话：开箱（备用金派生）/ 关箱（实点与应有现金）。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读
    def get_session(self, session_id: Any) -> Optional[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds, 'SELECT * FROM cash_drawer_sessions WHERE id = ?',
            [session_id], DRAWER_TABLE)
        return rows[0] if rows else None

    def require_session(self, session_id: Any) -> Dict[str, Any]:
        session = self.get_session(session_id)
        if session is None:
            raise RetailError('DRAWER_SESSION_NOT_FOUND',
                              '钱箱会话不存在: %s' % session_id,
                              {'session_id': session_id})
        return session

    def list_sessions(self, shift_id: Any) -> List[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds,
            'SELECT * FROM cash_drawer_sessions WHERE shift_id = ? '
            'ORDER BY opened_at ASC, id ASC',
            [shift_id], DRAWER_TABLE)
        return rows

    def derive_opening_float(self, shift_id: Any) -> float:
        """备用金快照 = 该班次 ``start_amount`` 声明合计（D-R22）。"""
        rows = scoped_rows(
            self.ds,
            "SELECT COALESCE(SUM(amount), 0) AS total "
            "FROM store_shift_declarations WHERE shift_id = ? "
            "AND type = 'start_amount'",
            [shift_id], DECLARATION_TABLE)
        return float(rows[0].get('total') or 0.0) if rows else 0.0

    def cash_totals(self, shift_id: Any) -> Dict[str, Any]:
        """班次现金合计（SSOT #4）：备用金 + 现金收付净额。

        关箱 ``expected_cash`` 与日结共用此函数（R1 无交易表时净额为 0）。
        """
        opening = self.derive_opening_float(shift_id)
        cash_in, cash_out = self._cash_flow(shift_id=shift_id)
        return {
            'shift_id': as_int(shift_id),
            'opening_float': opening,
            'cash_in': cash_in,
            'cash_out': cash_out,
            'cash_net': cash_in - cash_out,
            'expected_cash': opening + cash_in - cash_out,
        }

    def day_totals(self, store_id: Any,
                   business_date: Any) -> Dict[str, Any]:
        """营业日现金合计（SSOT #4）：门店各班次备用金 + 现金收付净额。

        R6 日结只允许调本函数取现金口径，禁止自写 SUM。
        """
        opening = self._opening_float_total(store_id, business_date)
        cash_in, cash_out = self._cash_flow(
            store_id=store_id, business_date=business_date)
        return {
            'store_id': as_int(store_id),
            'business_date': date_key(business_date),
            'opening_float': opening,
            'cash_in': cash_in,
            'cash_out': cash_out,
            'cash_net': cash_in - cash_out,
            'expected_cash': opening + cash_in - cash_out,
        }

    # ---------------------------------------------------------------- 开箱
    def open_session(self, payload: Dict[str, Any],
                     actor: Optional[str] = None) -> Dict[str, Any]:
        """开箱：班次必须 ``open``；备用金由声明派生，不接受外部录入。"""
        payload = dict(payload or {})
        shift_id = as_int(payload.get('shift_id'))
        if shift_id is None:
            raise RetailError('DRAWER_SHIFT_REQUIRED', '必须指定班次',
                              {'field_name': 'shift_id'})
        shift = StoreShiftService(self.ds).require_shift(shift_id)

        if payload.get('opening_float') not in (None, ''):
            raise RetailError(
                'DRAWER_OPENING_FLOAT_READONLY',
                'opening_float 为派生快照，只能由 start_amount 声明回填（D-R22）',
                {'field_name': 'opening_float'})

        forced = as_bool(payload.get('is_forced_open'))
        force_reason = str(payload.get('force_reason') or '').strip()
        if forced:
            if not force_reason:
                raise RetailError(
                    'DRAWER_FORCE_REASON_REQUIRED',
                    '手工开钱箱必须填写 force_reason（D-R18）',
                    {'field_name': 'force_reason'})
        elif str(shift.get('status') or '') != STATUS_OPEN:
            raise RetailError(
                'DRAWER_SHIFT_NOT_OPEN',
                '班次 %s 处于 %s，不能开钱箱' % (shift_id, shift.get('status')),
                {'shift_id': shift_id, 'status': shift.get('status')})

        store_id = as_int(payload.get('store_id')) or as_int(shift.get('store_id'))
        if as_int(store_id) != as_int(shift.get('store_id')):
            raise RetailError(
                'DRAWER_STORE_MISMATCH',
                '钱箱门店 %s 与班次门店 %s 不一致'
                % (store_id, shift.get('store_id')),
                {'store_id': store_id, 'shift_id': shift_id})

        if self._open_session_count(shift_id):
            raise RetailError(
                'DRAWER_SESSION_OPEN_EXISTS',
                '班次 %s 已有未关闭的钱箱会话' % shift_id,
                {'shift_id': shift_id})

        opened_by = (as_int(payload.get('opened_by_employee_id'))
                     or as_int(shift.get('opened_by_employee_id')))
        values = {
            'store_id': store_id,
            'shift_id': shift_id,
            'opened_by_employee_id': opened_by,
            'opened_at': str(payload.get('opened_at') or now()),
            'opening_float': self.derive_opening_float(shift_id),
            'status': SESSION_OPEN,
            'is_forced_open': 1 if forced else 0,
            'force_reason': force_reason or None,
            'tenant_id': tenant_id(),
            'created_at': now(),
            'created_by': actor,
        }
        with transaction_scope(self.ds):
            session_id = self.ds.insert(DRAWER_TABLE, values)
        if forced:
            log_retail_event(
                self.ds, object_type='cash_drawer_session',
                object_id=session_id, action='force_open', actor=actor,
                register_id=shift.get('register_id'),
                store_id=store_id,
                before={'shift_status': shift.get('status')},
                after={'status': SESSION_OPEN,
                       'is_forced_open': True,
                       'force_reason': force_reason,
                       'shift_id': shift_id},
                reason_code=force_reason,
                extra={'shift_id': shift_id,
                       'opened_by_employee_id': opened_by})
        return self.get_session(session_id) or {}

    # ---------------------------------------------------------------- 关箱
    def close_session(self, session_id: Any, payload: Dict[str, Any],
                      actor: Optional[str] = None) -> Dict[str, Any]:
        """关箱：实点必填；``expected_cash`` 与差异只记录不调账。"""
        payload = dict(payload or {})
        session = self.require_session(session_id)
        if str(session.get('status') or '') != SESSION_OPEN:
            raise RetailError(
                'DRAWER_SESSION_CLOSED',
                '钱箱会话 %s 已关闭' % session_id,
                {'session_id': session_id, 'status': session.get('status')})

        closing_count = self._closing_count(payload.get('closing_count'))
        expected_cash = self.cash_totals(
            session.get('shift_id')).get('expected_cash', 0.0)
        self.ds.update(DRAWER_TABLE, session_id, {
            'closing_count': closing_count,
            'expected_cash': expected_cash,
            'status': SESSION_CLOSED,
            'updated_by': actor,
        })
        log_retail_event(
            self.ds, object_type='cash_drawer_session',
            object_id=session_id, action='close', actor=actor,
            store_id=session.get('store_id'),
            before={'status': SESSION_OPEN,
                    'opening_float': session.get('opening_float')},
            after={'status': SESSION_CLOSED,
                   'closing_count': closing_count,
                   'expected_cash': expected_cash,
                   'variance': float(closing_count) - float(expected_cash)},
            extra={'shift_id': session.get('shift_id')})
        return self.get_session(session_id) or {}

    # ---------------------------------------------------------------- 内部
    def _open_session_count(self, shift_id: Any) -> int:
        rows = scoped_rows(
            self.ds,
            "SELECT COUNT(*) AS n FROM cash_drawer_sessions "
            "WHERE shift_id = ? AND status = 'open'",
            [shift_id], DRAWER_TABLE)
        return int(rows[0].get('n') or 0) if rows else 0

    def _opening_float_total(self, store_id: Any,
                             business_date: Any) -> float:
        """营业日备用金合计 = 该门店该营业日全部 ``start_amount`` 声明之和。"""
        rows = scoped_rows(
            self.ds,
            'SELECT COALESCE(SUM(d.amount), 0) AS total '
            'FROM store_shift_declarations d '
            'JOIN ' + SHIFT_TABLE + ' s ON s.id = d.shift_id '
            "WHERE d.tenant_id = ? AND s.tenant_id = ? AND d.type = 'start_amount' "
            'AND s.store_id = ? AND date(s.business_date) = ?',
            [tenant_id(), tenant_id(), as_int(store_id),
             date_key(business_date)], DECLARATION_TABLE)
        return float(rows[0].get('total') or 0.0) if rows else 0.0

    def _cash_flow(self, shift_id: Any = None, store_id: Any = None,
                   business_date: Any = None) -> tuple:
        """现金收付合计（按方向分流归属，D-R82 / D-R85；缺表返回 ``(0, 0)``）。

        · ``in`` 行归属交易：``t.transaction_id → t.store_id / t.shift_id /
          t.business_date``；
        · ``out`` 行归属退货单：``r.retail_return_id → r.store_id / r.shift_id /
          r.business_date``（退款扣本店本班，而非原交易那天那班）。
        """
        if not (self._table_exists(PAYMENT_TABLE)
                and self._table_exists(TXN_TABLE)):
            return 0.0, 0.0
        has_return_col = False
        try:
            columns = []
            if hasattr(self.ds, 'get_table_columns'):
                columns = self.ds.get_table_columns(PAYMENT_TABLE)
            has_return_col = 'retail_return_id' in set(columns or [])
        except Exception:  # noqa: BLE001 - 夹具缺 PRAGMA 能力
            has_return_col = False
        scope_sql = ('shift_id = ?' if shift_id is not None
                     else 'store_id = ? AND date(business_date) = ?')
        scope_params = ([as_int(shift_id)] if shift_id is not None
                        else [as_int(store_id), date_key(business_date)])

        if not has_return_col:
            # 旧库 / 精简夹具：尚无 retail_return_id 列，沿用按交易聚合口径
            legacy_sql = (
                "SELECT COALESCE(SUM(CASE WHEN p.direction = 'in' "
                'THEN p.amount ELSE 0 END), 0) AS cash_in, '
                "COALESCE(SUM(CASE WHEN p.direction = 'out' "
                'THEN p.amount ELSE 0 END), 0) AS cash_out '
                'FROM retail_payments p '
                'JOIN retail_transactions t ON t.id = p.transaction_id '
                'WHERE p.tenant_id = ? AND t.tenant_id = ? '
                "AND p.tender_type = 'cash' AND p.status = 'registered' "
                "AND t.status = 'posted' AND t." + scope_sql)
            rows = scoped_rows(
                self.ds, legacy_sql,
                [tenant_id(), tenant_id()] + scope_params, PAYMENT_TABLE)
            if not rows:
                return 0.0, 0.0
            return (float(rows[0].get('cash_in') or 0.0),
                    float(rows[0].get('cash_out') or 0.0))

        in_sql = (
            "SELECT COALESCE(SUM(p.amount), 0) AS cash_in "
            "FROM retail_payments p "
            "JOIN retail_transactions t ON t.id = p.transaction_id "
            "WHERE p.tenant_id = ? AND t.tenant_id = ? "
            "AND p.tender_type = 'cash' AND p.status = 'registered' "
            "AND p.direction = 'in' AND t.status = 'posted' "
            "AND t." + scope_sql)
        in_params: List[Any] = [tenant_id(), tenant_id()] + scope_params
        rows = scoped_rows(self.ds, in_sql, in_params, PAYMENT_TABLE)
        cash_in = float(rows[0].get('cash_in') or 0.0) if rows else 0.0

        cash_out = 0.0
        out_branches = []
        out_params: List[Any] = []
        # R5 退货退款：按退货单归属（本店本班发生日）
        if self._table_exists(RETURN_TABLE):
            out_branches.append(
                "SELECT COALESCE(SUM(p.amount), 0) AS cash_out "
                "FROM retail_payments p "
                "JOIN retail_returns r ON r.id = p.retail_return_id "
                "WHERE p.tenant_id = ? AND r.tenant_id = ? "
                "AND p.tender_type = 'cash' AND p.status = 'registered' "
                "AND p.direction = 'out' AND r.status = 'posted' "
                "AND r." + scope_sql)
            out_params.extend([tenant_id(), tenant_id()] + scope_params)
        # R4 当日作废：out 行挂冲正交易（retail_return_id 为空），按交易归属
        out_branches.append(
            "SELECT COALESCE(SUM(p.amount), 0) AS cash_out "
            "FROM retail_payments p "
            "JOIN retail_transactions t ON t.id = p.transaction_id "
            "WHERE p.tenant_id = ? AND t.tenant_id = ? "
            "AND p.tender_type = 'cash' AND p.status = 'registered' "
            "AND p.direction = 'out' AND p.retail_return_id IS NULL "
            "AND t.status = 'posted' AND t." + scope_sql)
        out_params.extend([tenant_id(), tenant_id()] + scope_params)
        out_sql = ' UNION ALL '.join(out_branches)
        rows = scoped_rows(self.ds, out_sql, out_params, PAYMENT_TABLE)
        cash_out = sum(float(row.get('cash_out') or 0.0)
                       for row in (rows or []))
        return cash_in, cash_out

    def _table_exists(self, table_name: str) -> bool:
        rows = scoped_rows(
            self.ds,
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            [table_name], 'sqlite_master')
        return bool(rows)

    @staticmethod
    def _closing_count(value: Any) -> float:
        if value is None or value == '':
            raise RetailError('DRAWER_CLOSING_COUNT_REQUIRED',
                              '关箱必须填写实点金额 closing_count',
                              {'field_name': 'closing_count'})
        try:
            count = float(value)
        except (TypeError, ValueError):
            raise RetailError('DRAWER_CLOSING_COUNT_INVALID',
                              '实点金额必须是数字: %r' % value,
                              {'field_name': 'closing_count'})
        if count < 0:
            raise RetailError('DRAWER_CLOSING_COUNT_INVALID',
                              '实点金额必须 ≥ 0: %r' % count,
                              {'field_name': 'closing_count'})
        return count
