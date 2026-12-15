# -*- coding: utf-8 -*-
"""零售 D11 · R6 门店日结对账服务（期望 / 声明 / 差异 / 关账）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.11 / §12.7.12

口径（单一事实源）:
  · 逐 tender 快照唯一落 ``store_day_close_lines``（D-R58）；头四个汇总列是
    关账时点只读快照，由本服务一次写入，不回读、不当作账（D-R22）；
  · 期望 = ``retail_payments`` 净额（``in - out``，join ``status='posted'`` 交易，
    D-R60）；现金期望只调 ``CashDrawerService.day_totals().cash_net``，
    禁止本服务另写现金 SUM（D-6 / SSOT #4）；
  · 声明：现金 = ``Σ(closing_count - opening_float)``（仅 ``status='closed'``
    钱箱，D-R61）；非现金 = ``Σ store_shift_declarations(type='tender_declaration')``；
  · 行集合 = 期望 tender ∪ 声明 tender，缺省 0 由本服务写入（D-R77）；
  · 差异分类只有一个实现 :meth:`StoreDayCloseService.classify_diff`（D-R66）；
  · 差异只生成 ``tasks`` + 既有单据，不改交易 / 支付 / 班次（D-R9 / D-R64）；
  · ``closed`` 是终态，不提供 reopen（D-R67）；``ensure`` / ``reconcile`` /
    ``close`` 均幂等（D-R68）。
"""
from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.core.child_task import ensure_task
from meta.core.coercion import as_decimal, as_int
from meta.core.state_action import apply_state
from meta.services.cash_drawer_service import CashDrawerService
from meta.services.retail_audit import log_retail_event
from meta.services.retail_common import (
    RetailError, date_key, now, scoped_rows, tenant_id, transaction_scope,
)
from meta.services.store_shift_service import (
    DECLARATION_TABLE, DRAWER_TABLE, SHIFT_TABLE,
)

DAY_CLOSE_OBJECT = 'store_day_close'
HEAD_TABLE = 'store_day_closes'
LINE_TABLE = 'store_day_close_lines'
TXN_TABLE = 'retail_transactions'
PAYMENT_TABLE = 'retail_payments'
TASK_TABLE = 'tasks'

STATUS_OPEN = 'open'
STATUS_COUNTING = 'counting'
STATUS_BALANCED = 'balanced'
STATUS_DIFF_PENDING = 'diff_pending'
STATUS_CLOSED = 'closed'
DAY_CLOSE_STATUSES = frozenset({
    STATUS_OPEN, STATUS_COUNTING, STATUS_BALANCED, STATUS_DIFF_PENDING,
    STATUS_CLOSED,
})
RECONCILABLE_STATUSES = frozenset({
    STATUS_OPEN, STATUS_COUNTING, STATUS_DIFF_PENDING,
})

#: reconcile 目标状态 → YAML 声明的迁移动作（同一 from_state 一个动作只能有一个目标）
STATUS_ACTIONS = {
    STATUS_COUNTING: 'count',
    STATUS_BALANCED: 'balance',
    STATUS_DIFF_PENDING: 'flag_diff',
    STATUS_CLOSED: 'close',
}

DIFF_NONE = 'none'
DIFF_SHORTAGE = 'shortage'
DIFF_OVERAGE = 'overage'
DIFF_TENDER_MISMATCH = 'tender_mismatch'
DIFF_OTHER = 'other'

TENDER_CASH = 'cash'
TENDER_ORDER = ('cash', 'card', 'wechat', 'alipay', 'voucher', 'other')

POSTED = 'posted'
PAYMENT_REGISTERED = 'registered'
DECLARATION_TENDER = 'tender_declaration'

CASH_THRESHOLD_PARAM = 'retail.cash_variance_threshold'
DEFAULT_CASH_THRESHOLD = 20.0

AMOUNT_EPS = 0.005
_CENT = Decimal('0.0001')


def _dec(value: Any) -> Decimal:
    return as_decimal(value, Decimal('0'))


def _round4(value: Any) -> float:
    return float(_dec(value).quantize(_CENT, rounding=ROUND_HALF_UP))


class StoreDayCloseService:
    """门店日结：幂等建单、期望 / 声明 / 差异计算、关账与差异任务。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读
    def get_day_close(self, day_close_id: Any) -> Optional[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds, 'SELECT * FROM store_day_closes WHERE id = ?',
            [day_close_id], HEAD_TABLE)
        return rows[0] if rows else None

    def require_day_close(self, day_close_id: Any) -> Dict[str, Any]:
        day_close = self.get_day_close(day_close_id)
        if day_close is None:
            raise RetailError(
                'RETAIL_DAY_CLOSE_NOT_FOUND',
                '门店日结不存在: %s' % day_close_id,
                {'day_close_id': day_close_id})
        return day_close

    def find_by_store_date(self, store_id: Any,
                           business_date: Any) -> Optional[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds,
            'SELECT * FROM store_day_closes WHERE store_id = ? '
            'AND date(business_date) = ?',
            [as_int(store_id), date_key(business_date)], HEAD_TABLE)
        return rows[0] if rows else None

    def list_lines(self, day_close_id: Any) -> List[Dict[str, Any]]:
        return scoped_rows(
            self.ds,
            'SELECT * FROM store_day_close_lines WHERE store_day_close_id = ? '
            'ORDER BY line_no ASC, id ASC',
            [day_close_id], LINE_TABLE)

    # ---------------------------------------------------------------- 建单
    def ensure_day_close(self, store_id: Any, business_date: Any = None,
                         actor: Optional[str] = None) -> Dict[str, Any]:
        """幂等取 / 建 ``open`` 日结单；不计算任何金额（F.ensure）。"""
        store_id = as_int(store_id)
        if not store_id:
            raise RetailError('RETAIL_DAY_CLOSE_INVALID', '必须指定门店',
                              {'field_name': 'store_id'})
        self._assert_store(store_id)
        business_date = self._resolve_date(store_id, business_date)

        existing = self.find_by_store_date(store_id, business_date)
        if existing is not None:
            return existing

        values = {
            'store_id': store_id,
            'business_date': business_date,
            'status': STATUS_OPEN,
            'transaction_count': 0,
            'sales_net_amount': 0,
            'refund_amount': 0,
            'discount_amount': 0,
            'tenant_id': tenant_id(),
            'created_at': now(),
            'created_by': actor,
        }
        try:
            with transaction_scope(self.ds):
                day_close_id = self.ds.insert(HEAD_TABLE, values)
        except Exception:  # noqa: BLE001 - 并发命中唯一键时重读
            existing = self.find_by_store_date(store_id, business_date)
            if existing is None:
                raise
            return existing
        return self.get_day_close(day_close_id) or {}

    # ---------------------------------------------------------------- 重算
    def reconcile(self, day_close_id: Any,
                  actor: Optional[str] = None) -> Dict[str, Any]:
        """重算期望 / 声明 / 差异并写行快照（closed 拒绝，D-R67）。"""
        day_close = self.require_day_close(day_close_id)
        if str(day_close.get('status') or '') == STATUS_CLOSED:
            raise RetailError(
                'RETAIL_DAY_CLOSE_LOCKED',
                '日结 %s 已关账，不能重算' % day_close_id,
                {'day_close_id': day_close_id, 'status': STATUS_CLOSED})

        store_id = as_int(day_close.get('store_id'))
        business_date = date_key(day_close.get('business_date'))
        expected = self.expected_totals(store_id, business_date)
        declared = self.declared_totals(store_id, business_date)
        blockers = self.blockers(day_close, expected=expected)

        lines = self._build_lines(expected, declared)
        self.classify_diff(lines)

        waiting = bool(
            blockers['open_shift_count']
            or blockers['missing_drawer_shifts']
            or blockers['ambiguous_drawer_shifts']
            or blockers['missing_declarations'])
        if waiting:
            status = STATUS_COUNTING
        elif all(line['diff_type'] == DIFF_NONE for line in lines):
            status = STATUS_BALANCED
        else:
            status = STATUS_DIFF_PENDING

        existing = {str(row.get('tender_type')): row
                    for row in self.list_lines(day_close_id)}
        with transaction_scope(self.ds):
            self._transition_status(day_close, status, actor)
            self._persist_lines(day_close_id, lines, existing, actor)
            self.ds.update(HEAD_TABLE, day_close_id, dict(
                self._header_totals(store_id, business_date),
                updated_by=actor))

        if status == STATUS_DIFF_PENDING:
            self.variance_tasks(day_close_id, lines=lines, actor=actor)

        refreshed = self.require_day_close(day_close_id)
        snapshot = self.snapshot(refreshed)
        snapshot['variance_task_ids'] = self.variance_task_ids(
            day_close_id, lines)
        return snapshot

    # ---------------------------------------------------------------- 关账
    def close(self, day_close_id: Any, payload: Dict[str, Any] = None,
              actor: Optional[str] = None) -> Dict[str, Any]:
        """关账：守卫通过后置 ``closed`` + 差异任务；重复关账返回原快照。"""
        payload = dict(payload or {})
        day_close = self.require_day_close(day_close_id)
        if str(day_close.get('status') or '') == STATUS_CLOSED:
            return self._close_receipt(day_close, duplicate=True)

        if str(day_close.get('status') or '') not in (STATUS_BALANCED,
                                                      STATUS_DIFF_PENDING):
            self.reconcile(day_close_id, actor=actor)
            day_close = self.require_day_close(day_close_id)

        blockers = self.blockers(day_close)
        if blockers['open_shift_count']:
            raise RetailError(
                'RETAIL_DAY_CLOSE_SHIFT_OPEN',
                '仍有 %s 个班次未 closed，不能关账'
                % blockers['open_shift_count'],
                {'day_close_id': day_close_id,
                 'open_shift_count': blockers['open_shift_count']})
        if blockers['ambiguous_drawer_shifts']:
            raise RetailError(
                'RETAIL_DAY_CLOSE_DRAWER_AMBIGUOUS',
                '班次 %s 存在多条 closed 钱箱记录，不能关账'
                % blockers['ambiguous_drawer_shifts'],
                {'day_close_id': day_close_id,
                 'shift_ids': blockers['ambiguous_drawer_shifts']})
        if blockers['missing_drawer_shifts']:
            raise RetailError(
                'RETAIL_DAY_CLOSE_DRAWER_MISSING',
                '班次 %s 缺少 closed 钱箱记录，不能关账'
                % blockers['missing_drawer_shifts'],
                {'day_close_id': day_close_id,
                 'shift_ids': blockers['missing_drawer_shifts']})
        if blockers['missing_declarations']:
            raise RetailError(
                'RETAIL_DAY_CLOSE_DECLARATION_MISSING',
                '支付方式 %s 期望非零但缺少声明，不能关账'
                % blockers['missing_declarations'],
                {'day_close_id': day_close_id,
                 'tenders': blockers['missing_declarations']})
        if blockers['in_transit_transaction_count']:
            self.in_transit_task(day_close, actor=actor)
            raise RetailError(
                'RETAIL_DAY_CLOSE_TXN_IN_TRANSIT',
                '仍有 %s 笔在途交易（pending / failed），不能关账'
                % blockers['in_transit_transaction_count'],
                {'day_close_id': day_close_id,
                 'in_transit_transaction_count':
                     blockers['in_transit_transaction_count']})

        if str(day_close.get('status') or '') not in (STATUS_BALANCED,
                                                      STATUS_DIFF_PENDING):
            raise RetailError(
                'RETAIL_DAY_CLOSE_SHIFT_OPEN',
                '日结 %s 仍在前置条件中（%s），不能关账'
                % (day_close_id, day_close.get('status')),
                {'day_close_id': day_close_id,
                 'status': day_close.get('status')})

        lines = self.list_lines(day_close_id)
        self._assert_variance_approved(day_close, lines)

        closed_by = (as_int(payload.get('closed_by_employee_id'))
                     or as_int(actor))
        if not closed_by:
            raise RetailError(
                'RETAIL_DAY_CLOSE_INVALID', '关账必须指定关账人',
                {'field_name': 'closed_by_employee_id'})
        note = str(payload.get('note') or '').strip()

        with transaction_scope(self.ds):
            try:
                self._transition_status(
                    day_close, STATUS_CLOSED, actor,
                    {'closed_by_employee_id': closed_by, 'closed_at': now(),
                     'note': note or None})
            except RetailError:
                refreshed = self.require_day_close(day_close_id)
                if str(refreshed.get('status') or '') == STATUS_CLOSED:
                    return self._close_receipt(refreshed, duplicate=True)
                raise

        refreshed = self.require_day_close(day_close_id)
        task_ids = self.variance_tasks(day_close_id, lines=lines, actor=actor)
        log_retail_event(
            self.ds, object_type='store_day_close', object_id=day_close_id,
            action='close', actor=actor,
            store_id=refreshed.get('store_id'),
            before={'status': day_close.get('status'),
                    'business_date': day_close.get('business_date')},
            after={'status': STATUS_CLOSED,
                   'closed_by_employee_id': closed_by,
                   'variance_task_ids': task_ids},
            reason_code=note or None,
            extra={'note': note or None})
        return self._close_receipt(refreshed, duplicate=False,
                                   variance_task_ids=task_ids)

    # ------------------------------------------------------------ 期望 / 声明
    def expected_totals(self, store_id: Any,
                        business_date: Any) -> Dict[str, float]:
        """唯一期望口径：支付行净额；现金交叉断言 ``day_totals().cash_net``。"""
        store_id = as_int(store_id)
        business_date = date_key(business_date)
        day = CashDrawerService(self.ds).day_totals(store_id, business_date)

        expected: Dict[str, float] = {}
        rows = self._optional_scoped_rows(
            'SELECT p.tender_type AS tender_type, '
            "COALESCE(SUM(CASE WHEN p.direction = 'in' THEN p.amount "
            'ELSE 0 END), 0) AS amount_in, '
            "COALESCE(SUM(CASE WHEN p.direction = 'out' THEN p.amount "
            'ELSE 0 END), 0) AS amount_out '
            'FROM retail_payments p '
            'JOIN retail_transactions t ON t.id = p.transaction_id '
            'WHERE p.tenant_id = ? AND t.tenant_id = ? '
            "AND p.status = 'registered' AND t.status = 'posted' "
            'AND t.store_id = ? AND date(t.business_date) = ? '
            'GROUP BY p.tender_type',
            [tenant_id(), tenant_id(), store_id, business_date],
            PAYMENT_TABLE)
        for row in rows or []:
            tender = str(row.get('tender_type') or '').strip()
            if not tender:
                continue
            expected[tender] = _round4(
                _dec(row.get('amount_in')) - _dec(row.get('amount_out')))

        # [R5 2026-12-15] 退货退款按方向分流：out 行归属退货单（本店发生日，D-R85）
        return_rows = self._optional_scoped_rows(
            "SELECT p.tender_type AS tender_type, "
            "COALESCE(SUM(p.amount), 0) AS amount_out "
            "FROM retail_payments p "
            "JOIN retail_returns r ON r.id = p.retail_return_id "
            "WHERE p.tenant_id = ? AND r.tenant_id = ? "
            "AND p.status = 'registered' AND p.direction = 'out' "
            "AND r.status = 'posted' AND r.store_id = ? "
            "AND date(r.business_date) = ? "
            "GROUP BY p.tender_type",
            [tenant_id(), tenant_id(), store_id, business_date],
            PAYMENT_TABLE)
        for row in return_rows or []:
            tender = str(row.get('tender_type') or '').strip()
            if not tender:
                continue
            expected[tender] = _round4(
                _dec(expected.get(tender, 0)) - _dec(row.get('amount_out')))

        cash_net = _round4(day.get('cash_net') or 0)
        if abs(expected.get(TENDER_CASH, 0.0) - cash_net) > AMOUNT_EPS:
            raise RetailError(
                'RETAIL_DAY_CLOSE_EXPECTED_MISMATCH',
                '现金期望 %s 与钱箱现金净额 %s 不一致'
                % (expected.get(TENDER_CASH), cash_net),
                {'store_id': store_id, 'business_date': business_date,
                 'expected_cash': expected.get(TENDER_CASH),
                 'cash_net': cash_net})
        expected[TENDER_CASH] = cash_net
        return expected

    def declared_totals(self, store_id: Any,
                        business_date: Any) -> Dict[str, float]:
        """唯一声明口径：现金取钱箱缴款，非现金取班次支付声明（D-R61）。"""
        store_id = as_int(store_id)
        business_date = date_key(business_date)
        declared: Dict[str, float] = {}

        drawer_rows = self._optional_scoped_rows(
            'SELECT cs.closing_count AS closing_count, '
            'cs.opening_float AS opening_float '
            'FROM cash_drawer_sessions cs '
            'JOIN store_shifts s ON s.id = cs.shift_id '
            'WHERE cs.tenant_id = ? AND s.tenant_id = ? '
            "AND cs.status = 'closed' AND cs.closing_count IS NOT NULL "
            'AND s.store_id = ? AND date(s.business_date) = ?',
            [tenant_id(), tenant_id(), store_id, business_date],
            DRAWER_TABLE)
        if drawer_rows:
            declared[TENDER_CASH] = _round4(sum(
                _dec(row.get('closing_count')) - _dec(row.get('opening_float'))
                for row in drawer_rows))

        rows = self._optional_scoped_rows(
            'SELECT d.tender_type AS tender_type, '
            'COALESCE(SUM(d.amount), 0) AS amount '
            'FROM store_shift_declarations d '
            'JOIN store_shifts s ON s.id = d.shift_id '
            'WHERE d.tenant_id = ? AND s.tenant_id = ? '
            "AND d.type = 'tender_declaration' AND d.tender_type != 'cash' "
            'AND s.store_id = ? AND date(s.business_date) = ? '
            'GROUP BY d.tender_type',
            [tenant_id(), tenant_id(), store_id, business_date],
            DECLARATION_TABLE)
        for row in rows or []:
            tender = str(row.get('tender_type') or '').strip()
            if tender:
                declared[tender] = _round4(row.get('amount'))
        return declared

    # ---------------------------------------------------------------- 差异
    def classify_diff(self, lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """唯一差异分类：``none / shortage / overage / tender_mismatch``。"""
        total = sum((_dec(line.get('diff_amount')) for line in lines),
                    Decimal('0'))
        non_zero = sum(1 for line in lines
                       if abs(_dec(line.get('diff_amount'))) >= _dec(AMOUNT_EPS))
        for line in lines:
            diff = _dec(line.get('diff_amount'))
            if abs(diff) < _dec(AMOUNT_EPS):
                line['diff_type'] = DIFF_NONE
            elif abs(total) < _dec(AMOUNT_EPS) and non_zero >= 2:
                line['diff_type'] = DIFF_TENDER_MISMATCH
            elif diff < 0:
                line['diff_type'] = DIFF_SHORTAGE
            else:
                line['diff_type'] = DIFF_OVERAGE
        return lines

    def cash_variance_threshold(self, org_id: Any = None) -> float:
        """现金差异审批阈值（``retail.cash_variance_threshold``，默认 20）。"""
        rows = self._optional_scoped_rows(
            'SELECT v.value AS value, d.default_value AS default_value '
            'FROM control_parameter_defs d '
            'LEFT JOIN control_parameter_values v '
            'ON v.control_parameter_id = d.id AND v.status = ? '
            'AND (v.org_id = ? OR v.org_id IS NULL) '
            'WHERE d.code = ? AND d.tenant_id = ? '
            'ORDER BY (v.org_id IS NULL) ASC, v.specificity_rank ASC LIMIT 1',
            ['active', org_id, CASH_THRESHOLD_PARAM, tenant_id()],
            'control_parameter_defs')
        if not rows:
            return DEFAULT_CASH_THRESHOLD
        row = rows[0]
        value = row.get('value')
        if value in (None, ''):
            value = row.get('default_value')
        try:
            return float(value)
        except (TypeError, ValueError):
            return DEFAULT_CASH_THRESHOLD

    # ------------------------------------------------------------ 前置 / 阻断
    def blockers(self, day_close: Dict[str, Any],
                 expected: Dict[str, float] = None) -> Dict[str, Any]:
        """关账前置事实（只读）：未关班次 / 钱箱覆盖 / 缺声明 / 在途交易。"""
        store_id = as_int(day_close.get('store_id'))
        business_date = date_key(day_close.get('business_date'))
        expected = (expected if expected is not None
                    else self.expected_totals(store_id, business_date))
        declared = self.declared_totals(store_id, business_date)
        coverage = self._drawer_coverage(store_id, business_date)

        missing_declarations = [
            tender for tender, amount in expected.items()
            if abs(_dec(amount)) >= _dec(AMOUNT_EPS)
            and tender not in declared]
        in_transit = self.in_transit_transactions(store_id, business_date)

        return {
            'open_shift_count': self._open_shift_count(store_id,
                                                       business_date),
            'missing_drawer_shifts': coverage['missing'],
            'ambiguous_drawer_shifts': coverage['ambiguous'],
            'missing_declarations': sorted(missing_declarations),
            'in_transit_transaction_count': len(in_transit),
        }

    def in_transit_transactions(self, store_id: Any,
                                business_date: Any) -> List[Dict[str, Any]]:
        rows = self._optional_scoped_rows(
            'SELECT id, receipt_no, posting_state, status FROM retail_transactions '
            "WHERE store_id = ? AND date(business_date) = ? "
            "AND posting_state IN ('pending', 'failed') "
            'ORDER BY id ASC',
            [as_int(store_id), date_key(business_date)], TXN_TABLE)
        return rows or []

    # ---------------------------------------------------------------- 任务
    def variance_task_ids(self, day_close_id: Any,
                          lines: List[Dict[str, Any]] = None) -> List[str]:
        """差异任务 id 列表（只读查询，不创建）。"""
        lines = lines if lines is not None else self.list_lines(day_close_id)
        ids = []
        for line in lines:
            if str(line.get('diff_type') or DIFF_NONE) == DIFF_NONE:
                continue
            origin_key = 'store_day_close:%s:variance:%s' % (
                day_close_id, line.get('tender_type'))
            task_id = self._task_id(origin_key)
            if task_id:
                ids.append(task_id)
        return ids

    def variance_tasks(self, day_close_id: Any,
                       lines: List[Dict[str, Any]] = None,
                       actor: Optional[str] = None) -> List[str]:
        """按 ``origin_key`` 幂等 upsert 差异任务（D-R64）。"""
        day_close = self.require_day_close(day_close_id)
        lines = lines if lines is not None else self.list_lines(day_close_id)
        task_ids = []
        for line in lines:
            diff_type = str(line.get('diff_type') or DIFF_NONE)
            if diff_type == DIFF_NONE:
                continue
            tender = str(line.get('tender_type') or '')
            task_id = self._ensure_task(
                origin_key='store_day_close:%s:variance:%s'
                           % (day_close_id, tender),
                title='日结差异：%s %s %s' % (
                    day_close.get('business_date'), tender, diff_type),
                description=('营业日 %s 门店 %s 的 %s 差异 %s 元（%s）；须审批后'
                             '关账，差异只落任务与既有调整单据，不改交易 / 支付'
                             % (day_close.get('business_date'),
                                day_close.get('store_id'), tender,
                                line.get('diff_amount'), diff_type)),
                inputs={
                    'day_close_id': day_close_id,
                    'store_id': day_close.get('store_id'),
                    'business_date': day_close.get('business_date'),
                    'tender_type': tender,
                    'diff_amount': line.get('diff_amount'),
                    'diff_type': diff_type,
                    'expected_amount': line.get('expected_amount'),
                    'declared_amount': line.get('declared_amount'),
                },
                actor=actor)
            if task_id:
                task_ids.append(task_id)
        return task_ids

    def in_transit_task(self, day_close: Dict[str, Any],
                        actor: Optional[str] = None) -> Optional[str]:
        """在途交易阻断任务（``origin_key=store_day_close:<id>:in_transit``）。"""
        day_close_id = day_close.get('id')
        transactions = self.in_transit_transactions(
            day_close.get('store_id'), day_close.get('business_date'))
        return self._ensure_task(
            origin_key='store_day_close:%s:in_transit' % day_close_id,
            title='日结在途交易：营业日 %s' % day_close.get('business_date'),
            description=('营业日 %s 仍有 %s 笔交易 posting_state ∈ '
                         '{pending, failed}，须先重试过账再关账（D-R52）'
                         % (day_close.get('business_date'), len(transactions))),
            inputs={
                'day_close_id': day_close_id,
                'store_id': day_close.get('store_id'),
                'business_date': day_close.get('business_date'),
                'transaction_ids': [row.get('id') for row in transactions],
            },
            actor=actor)

    # ---------------------------------------------------------------- 下钻
    def payment_detail(self, day_close_id: Any,
                       tender_type: Any = None) -> Dict[str, Any]:
        """按 tender 下钻支付行 / 交易（回事实表，不读快照，D-R69）。"""
        day_close = self.require_day_close(day_close_id)
        conditions = [
            'p.tenant_id = ?', 't.tenant_id = ?',
            "p.status = 'registered'", "t.status = 'posted'",
            't.store_id = ?', 'date(t.business_date) = ?',
        ]
        params: List[Any] = [tenant_id(), tenant_id(),
                             as_int(day_close.get('store_id')),
                             date_key(day_close.get('business_date'))]
        tender = str(tender_type or '').strip()
        if tender:
            conditions.append('p.tender_type = ?')
            params.append(tender)
        rows = self._optional_scoped_rows(
            'SELECT p.id AS payment_id, p.transaction_id AS transaction_id, '
            'p.line_no AS line_no, p.direction AS direction, '
            'p.tender_type AS tender_type, p.amount AS amount, '
            'p.external_ref AS external_ref, p.status AS payment_status, '
            't.receipt_no AS receipt_no, t.business_date AS business_date, '
            't.occurred_at AS occurred_at, t.rounding_amount AS rounding_amount, '
            't.net_amount AS net_amount, t.status AS transaction_status, '
            't.posting_state AS posting_state '
            'FROM retail_payments p '
            'JOIN retail_transactions t ON t.id = p.transaction_id '
            'WHERE ' + ' AND '.join(conditions) + ' '
            'ORDER BY p.tender_type ASC, p.transaction_id ASC, p.line_no ASC',
            params, PAYMENT_TABLE) or []
        # [R5 2026-12-15] 退货退款下钻：out 行按退货单归属本店发生日（D-R85）
        return_conditions = [
            'p.tenant_id = ?', 'r.tenant_id = ?',
            "p.status = 'registered'", "p.direction = 'out'",
            "r.status = 'posted'", 'r.store_id = ?',
            'date(r.business_date) = ?',
        ]
        return_params: List[Any] = [tenant_id(), tenant_id(),
                                    as_int(day_close.get('store_id')),
                                    date_key(day_close.get('business_date'))]
        if tender:
            return_conditions.append('p.tender_type = ?')
            return_params.append(tender)
        return_rows = self._optional_scoped_rows(
            'SELECT p.id AS payment_id, p.line_no AS line_no, '
            'p.direction AS direction, p.tender_type AS tender_type, '
            'p.amount AS amount, p.external_ref AS external_ref, '
            'p.status AS payment_status, p.retail_return_id AS retail_return_id, '
            'r.return_no AS return_no, r.return_no AS receipt_no, '
            'r.business_date AS business_date, r.occurred_at AS occurred_at, '
            '0 AS rounding_amount, 0 AS net_amount, r.status AS transaction_status, '
            'NULL AS posting_state, p.transaction_id AS transaction_id '
            'FROM retail_payments p '
            'JOIN retail_returns r ON r.id = p.retail_return_id '
            'WHERE ' + ' AND '.join(return_conditions) + ' '
            'ORDER BY p.tender_type ASC, p.line_no ASC',
            return_params, PAYMENT_TABLE) or []
        if return_rows:
            rows = list(rows) + [dict(row) for row in return_rows]
            rows.sort(key=lambda row: (
                str(row.get('tender_type') or ''),
                as_int(row.get('transaction_id')) or 0,
                as_int(row.get('line_no')) or 0))
        return {
            'day_close_id': day_close_id,
            'tender_type': tender or None,
            'payments': rows,
            'payment_ids': [row.get('payment_id') for row in rows],
            'rounding_transaction_ids': sorted({
                row.get('transaction_id') for row in rows
                if abs(_dec(row.get('rounding_amount'))) >= _dec(AMOUNT_EPS)}),
            'refund_payment_ids': [
                row.get('payment_id') for row in rows
                if str(row.get('direction') or '') == 'out'],
        }

    def late_transaction_count(self, day_close: Dict[str, Any]) -> int:
        """迟到交易数（只读投影 ``v_retail_transaction_late_settlement``）。"""
        day_close_id = day_close.get('id')
        rows = self._optional_scoped_rows(
            'SELECT COUNT(*) AS n FROM v_retail_transaction_late_settlement '
            'WHERE day_close_id = ?', [day_close_id],
            'v_retail_transaction_late_settlement')
        if rows is not None:
            return int(rows[0].get('n') or 0) if rows else 0
        return self._late_count_fallback(day_close)

    # ---------------------------------------------------------------- 快照
    def snapshot(self, day_close: Dict[str, Any]) -> Dict[str, Any]:
        """读日结快照 + blockers + 迟到交易数（对外只读视图）。"""
        day_close_id = day_close.get('id')
        lines = self.list_lines(day_close_id)
        diff_total = sum((_dec(line.get('diff_amount')) for line in lines),
                         Decimal('0'))
        return {
            'day_close_id': day_close_id,
            'store_id': day_close.get('store_id'),
            'business_date': date_key(day_close.get('business_date')),
            'status': day_close.get('status'),
            'transaction_count': day_close.get('transaction_count'),
            'sales_net_amount': day_close.get('sales_net_amount'),
            'refund_amount': day_close.get('refund_amount'),
            'discount_amount': day_close.get('discount_amount'),
            'closed_by_employee_id': day_close.get('closed_by_employee_id'),
            'closed_at': day_close.get('closed_at'),
            'note': day_close.get('note'),
            'lines': [{
                'id': line.get('id'),
                'tender_type': line.get('tender_type'),
                'line_no': line.get('line_no'),
                'expected_amount': line.get('expected_amount'),
                'declared_amount': line.get('declared_amount'),
                'diff_amount': line.get('diff_amount'),
                'diff_type': line.get('diff_type'),
                'diff_reason': line.get('diff_reason'),
            } for line in lines],
            'diff_total': _round4(diff_total),
            'blockers': self.blockers(day_close),
            'late_transaction_count': self.late_transaction_count(day_close),
        }

    # ---------------------------------------------------------------- 内部
    def _transition_status(self, day_close: Dict[str, Any], status: str,
                           actor: Optional[str],
                           extra_fields: Optional[Dict[str, Any]] = None
                           ) -> None:
        """状态回写唯一入口：按 ``store_day_closes.yaml`` 声明走 apply_state。

        同状态重算不算迁移（CAS 空转），只刷 ``updated_by``；``closed`` 在
        声明里没有出边，任何越界回写都会映射为 RETAIL_DAY_CLOSE_LOCKED。
        """
        day_close_id = day_close.get('id')
        changes: Dict[str, Any] = {'updated_by': actor}
        changes.update(extra_fields or {})
        if str(day_close.get('status') or '') == status:
            self.ds.update(HEAD_TABLE, day_close_id, changes)
            return
        action = STATUS_ACTIONS.get(status)
        if action is None:
            raise RetailError(
                'RETAIL_DAY_CLOSE_INVALID',
                '未声明的日结目标状态: %s' % status,
                {'field_name': 'status', 'status': status})
        apply_state(
            self.ds, DAY_CLOSE_OBJECT, HEAD_TABLE, action, day_close_id,
            extra_fields=changes, record=day_close, updated_at_column=None,
            error_factory=lambda error: RetailError(
                'RETAIL_DAY_CLOSE_LOCKED',
                '日结 %s 状态已冻结或已被并发修改，请刷新后重试' % day_close_id,
                {'day_close_id': day_close_id, 'status': status}))

    def _build_lines(self, expected: Dict[str, float],
                     declared: Dict[str, float]) -> List[Dict[str, Any]]:
        tenders = set(expected) | set(declared)
        ordered = [t for t in TENDER_ORDER if t in tenders]
        ordered += sorted(tender for tender in tenders
                          if tender not in TENDER_ORDER)
        lines = []
        for index, tender in enumerate(ordered, start=1):
            expected_amount = _round4(expected.get(tender, 0))
            declared_amount = _round4(declared.get(tender, 0))
            lines.append({
                'tender_type': tender,
                'line_no': index,
                'expected_amount': expected_amount,
                'declared_amount': declared_amount,
                'diff_amount': _round4(
                    _dec(declared_amount) - _dec(expected_amount)),
                'diff_type': DIFF_NONE,
            })
        return lines

    def _persist_lines(self, day_close_id: Any, lines: List[Dict[str, Any]],
                       existing: Dict[str, Dict[str, Any]],
                       actor: Optional[str]) -> None:
        tender_set = {line['tender_type'] for line in lines}
        for tender, row in existing.items():
            if tender in tender_set:
                continue
            self.ds.execute(
                'DELETE FROM store_day_close_lines WHERE id = ? AND tenant_id = ?',
                [row.get('id'), tenant_id()])
        for line in lines:
            row = existing.get(line['tender_type'])
            if row:
                self.ds.update(LINE_TABLE, row.get('id'), {
                    'line_no': line['line_no'],
                    'expected_amount': line['expected_amount'],
                    'declared_amount': line['declared_amount'],
                    'diff_amount': line['diff_amount'],
                    'diff_type': line['diff_type'],
                    'updated_by': actor,
                })
                line['id'] = row.get('id')
                line['diff_reason'] = row.get('diff_reason')
                continue
            values = {
                'store_day_close_id': day_close_id,
                'line_no': line['line_no'],
                'tender_type': line['tender_type'],
                'expected_amount': line['expected_amount'],
                'declared_amount': line['declared_amount'],
                'diff_amount': line['diff_amount'],
                'diff_type': line['diff_type'],
                'tenant_id': tenant_id(),
                'created_at': now(),
                'created_by': actor,
            }
            line['id'] = self.ds.insert(LINE_TABLE, values)
            line['diff_reason'] = None

    def _header_totals(self, store_id: Any, business_date: Any) -> Dict[str, Any]:
        txn = self._optional_scoped_rows(
            'SELECT COUNT(*) AS n, COALESCE(SUM(net_amount), 0) AS net_amount, '
            'COALESCE(SUM(discount_amount), 0) AS discount_amount '
            "FROM retail_transactions WHERE store_id = ? "
            "AND date(business_date) = ? AND status = 'posted'",
            [store_id, business_date], TXN_TABLE)
        count = 0
        net_amount = 0.0
        discount_amount = 0.0
        if txn:
            count = int(txn[0].get('n') or 0)
            net_amount = _round4(txn[0].get('net_amount'))
            discount_amount = _round4(txn[0].get('discount_amount'))
        refunds = self._optional_scoped_rows(
            "SELECT COALESCE(SUM(p.amount), 0) AS amount "
            'FROM retail_payments p '
            'JOIN retail_transactions t ON t.id = p.transaction_id '
            'WHERE p.tenant_id = ? AND t.tenant_id = ? '
            "AND p.status = 'registered' AND p.direction = 'out' "
            "AND t.status = 'posted' AND t.store_id = ? "
            'AND date(t.business_date) = ?',
            [tenant_id(), tenant_id(), store_id, business_date],
            PAYMENT_TABLE)
        refund_amount = _round4(refunds[0].get('amount')) if refunds else 0.0
        # [R5 2026-12-15] 退货退款归本店发生日（D-R85）
        return_refunds = self._optional_scoped_rows(
            "SELECT COALESCE(SUM(p.amount), 0) AS amount "
            "FROM retail_payments p "
            "JOIN retail_returns r ON r.id = p.retail_return_id "
            "WHERE p.tenant_id = ? AND r.tenant_id = ? "
            "AND p.status = 'registered' AND p.direction = 'out' "
            "AND r.status = 'posted' AND r.store_id = ? "
            "AND date(r.business_date) = ?",
            [tenant_id(), tenant_id(), store_id, business_date],
            PAYMENT_TABLE)
        if return_refunds:
            refund_amount = _round4(
                _dec(refund_amount) + _dec(return_refunds[0].get('amount')))
        return {
            'transaction_count': count,
            'sales_net_amount': net_amount,
            'refund_amount': refund_amount,
            'discount_amount': discount_amount,
        }

    def _assert_variance_approved(self, day_close: Dict[str, Any],
                                  lines: List[Dict[str, Any]]) -> None:
        """V9：超阈值 / 非现金差异必须已建任务且任务 done + 填写原因。"""
        threshold = self.cash_variance_threshold(day_close.get('store_id'))
        for line in lines:
            tender = str(line.get('tender_type') or '')
            diff = _dec(line.get('diff_amount'))
            if tender == TENDER_CASH:
                blocking = abs(diff) > _dec(threshold)
            else:
                blocking = abs(diff) >= _dec(AMOUNT_EPS)
            if not blocking:
                continue
            if not str(line.get('diff_reason') or '').strip():
                raise RetailError(
                    'RETAIL_DAY_CLOSE_VARIANCE_UNAPPROVED',
                    '支付方式 %s 差异 %s 超阈值，必须填写差异原因 diff_reason'
                    % (tender, line.get('diff_amount')),
                    {'day_close_id': day_close.get('id'),
                     'tender_type': tender,
                     'diff_amount': line.get('diff_amount')})
            origin_key = 'store_day_close:%s:variance:%s' % (
                day_close.get('id'), tender)
            if self._task_status(origin_key) != 'done':
                raise RetailError(
                    'RETAIL_DAY_CLOSE_VARIANCE_UNAPPROVED',
                    '支付方式 %s 差异 %s 未审批完成（任务未 done），不能关账'
                    % (tender, line.get('diff_amount')),
                    {'day_close_id': day_close.get('id'),
                     'tender_type': tender,
                     'diff_amount': line.get('diff_amount'),
                     'origin_key': origin_key})

    def _close_receipt(self, day_close: Dict[str, Any], duplicate: bool,
                       variance_task_ids: List[str] = None) -> Dict[str, Any]:
        return {
            'day_close_id': day_close.get('id'),
            'store_id': day_close.get('store_id'),
            'business_date': date_key(day_close.get('business_date')),
            'status': day_close.get('status'),
            'closed_by_employee_id': day_close.get('closed_by_employee_id'),
            'closed_at': day_close.get('closed_at'),
            'duplicate': duplicate,
            'variance_task_ids': variance_task_ids or [],
        }

    def _drawer_coverage(self, store_id: Any,
                         business_date: Any) -> Dict[str, List[int]]:
        rows = self._optional_scoped_rows(
            'SELECT s.id AS shift_id, COUNT(cs.id) AS n '
            'FROM store_shifts s '
            'LEFT JOIN cash_drawer_sessions cs ON cs.shift_id = s.id '
            "AND cs.status = 'closed' AND cs.closing_count IS NOT NULL "
            'WHERE s.tenant_id = ? AND s.store_id = ? '
            "AND date(s.business_date) = ? AND s.status = 'closed' "
            'GROUP BY s.id',
            [tenant_id(), as_int(store_id), date_key(business_date)],
            SHIFT_TABLE)
        missing: List[int] = []
        ambiguous: List[int] = []
        for row in rows or []:
            shift_id = as_int(row.get('shift_id'))
            count = int(row.get('n') or 0)
            if count == 0:
                missing.append(shift_id)
            elif count > 1:
                ambiguous.append(shift_id)
        return {'missing': missing, 'ambiguous': ambiguous}

    def _open_shift_count(self, store_id: Any, business_date: Any) -> int:
        rows = self._optional_scoped_rows(
            'SELECT COUNT(*) AS n FROM store_shifts WHERE store_id = ? '
            "AND date(business_date) = ? "
            "AND status IN ('open', 'suspended', 'blind_closed')",
            [as_int(store_id), date_key(business_date)], SHIFT_TABLE)
        return int(rows[0].get('n') or 0) if rows else 0

    def _assert_store(self, store_id: int) -> None:
        rows = self._optional_scoped_rows(
            'SELECT id, warehouse_role FROM locations WHERE id = ?', [store_id],
            'locations')
        if rows is None:
            return  # 精简夹具缺 locations 表
        if not rows:
            raise RetailError('RETAIL_DAY_CLOSE_INVALID',
                              '门店 %s 不存在' % store_id,
                              {'field_name': 'store_id'})
        role = str(rows[0].get('warehouse_role') or '').strip()
        if role and role != 'store':
            raise RetailError(
                'RETAIL_DAY_CLOSE_INVALID',
                '库位 %s 的 warehouse_role=%r，不是门店' % (store_id, role),
                {'field_name': 'store_id', 'warehouse_role': role})

    def _resolve_date(self, store_id: int, business_date: Any) -> str:
        """营业日：缺省按门店 ``day_cutoff_time`` 解析（V1）。"""
        text = date_key(business_date)
        if text:
            return text
        rows = self._optional_scoped_rows(
            'SELECT day_cutoff_time FROM store_profiles WHERE location_id = ?',
            [store_id], 'store_profiles')
        cutoff = (rows[0].get('day_cutoff_time') if rows else None) or '00:00'
        from meta.services.retail_common import resolve_business_date
        return resolve_business_date(None, cutoff)

    def _late_count_fallback(self, day_close: Dict[str, Any]) -> int:
        if str(day_close.get('status') or '') != STATUS_CLOSED:
            return 0
        rows = self._optional_scoped_rows(
            "SELECT COUNT(*) AS n FROM retail_transactions "
            "WHERE store_id = ? AND date(business_date) = ? AND status = 'posted' "
            "AND submitted_at > ?",
            [as_int(day_close.get('store_id')),
             date_key(day_close.get('business_date')),
             day_close.get('closed_at') or ''], TXN_TABLE)
        return int(rows[0].get('n') or 0) if rows else 0

    def _task_id(self, origin_key: str) -> Optional[str]:
        rows = self._optional_scoped_rows(
            'SELECT id FROM tasks WHERE origin_key = ? '
            'ORDER BY created_at DESC, id DESC LIMIT 1', [origin_key],
            TASK_TABLE)
        return str(rows[0].get('id')) if rows else None

    def _task_status(self, origin_key: str) -> Optional[str]:
        rows = self._optional_scoped_rows(
            'SELECT status FROM tasks WHERE origin_key = ? '
            'ORDER BY created_at DESC, id DESC LIMIT 1', [origin_key],
            TASK_TABLE)
        return str(rows[0].get('status')) if rows else None

    def _ensure_task(self, origin_key: str, title: str, description: str,
                     inputs: Dict[str, Any],
                     actor: Optional[str]) -> Optional[str]:
        def factory() -> Dict[str, Any]:
            return {
                'title': title,
                'description': description,
                'type': 'story',
                'status': 'pending',
                'priority': 'P1',
                'executor_type': 'human',
                'assign_policy': 'claim',
                'inputs': json.dumps(inputs, ensure_ascii=False),
                'doc_ref': str(inputs.get('day_close_id')),
                'doc_ref_type': 'store_day_close',
                'doc_ref_id': str(inputs.get('day_close_id')),
                'created_by': actor,
                'created_at': now(),
                'tenant_id': tenant_id(),
            }

        task_id, _created = ensure_task(
            self.ds, key={'origin_key': origin_key}, factory=factory)
        return task_id

    def _optional_scoped_rows(self, sql: str, params: Sequence[Any] = (),
                       table: Optional[str] = None) -> Optional[List[Dict[str, Any]]]:
        """可选表查询：表 / 列缺失返回 ``None``（fail-open），空结果返回 ``[]``。"""
        try:
            if table:
                return scoped_rows(self.ds, sql, list(params), table)
            return [dict(row) for row in self.ds.query(sql, list(params))]
        except Exception:  # noqa: BLE001 - 精简夹具缺表 / 视图未建
            return None


__all__ = ('StoreDayCloseService',)
