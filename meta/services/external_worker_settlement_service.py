# -*- coding: utf-8 -*-
"""外部用工结算闭环（P0-5 timesheet → invoice）。

契约（spec-hcm §3.4 / §5.5 / §15.1 / SS11）：
- timesheet 状态机：draft → submitted → approved → invoiced；
- 仅 ``approved`` 工时允许生成结算单，``invoiced`` 后禁止改工时；
- ``timesheet.total_hours`` 是派生投影（由 timesheet_line 聚合），不参与校验；
- 结算单金额是供应商账单事实（SS11），本服务用费率卡算「期望金额」仅做对账，
  不以投影反推金额；
- ``match_status='variance'`` 必须挂差异原因码，不允许自由文本；
- 一张结算单可关联多张工时单（``source_timesheet_ids``）。
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from meta.core.event_names import (
    EXTERNAL_INVOICE_APPROVED,
    TIMESHEET_APPROVED,
)
from meta.core.event_outbox import PublisherContract, enqueue_event
from meta.core.parameter_reader import read_parameter
from meta.core.tenant_context import current_tenant_id
from meta.services.external_worker_account_service import (
    _tenant_scoped_execute,
    _tenant_scoped_query,
)

EVENT_APP_ID = 'platform'

TIMESHEET_SUBMITTED = 'submitted'
TIMESHEET_APPROVED_STATUS = 'approved'
TIMESHEET_INVOICED = 'invoiced'

INVOICE_UNMATCHED = 'unmatched'
INVOICE_MATCHED = 'matched'
INVOICE_VARIANCE = 'variance'
INVOICE_APPROVED_STATUS = 'approved'

#: 金额对账容差：绝对 0.01 + 相对 1%。
AMOUNT_TOLERANCE_ABS = 0.01
AMOUNT_TOLERANCE_RATE = 0.01


class ExternalWorkerSettlementError(Exception):
    """结算校验/执行失败。"""

    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


# ── 读取 ──────────────────────────────────────────────────────────────────
def _load_timesheet(ds, timesheet_id) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM timesheets WHERE id = ?',
        [timesheet_id], 'timesheets')
    return rows[0] if rows else None


def _load_timesheet_lines(ds, timesheet_id) -> List[Dict[str, Any]]:
    return _tenant_scoped_query(
        ds, 'SELECT * FROM timesheet_lines WHERE timesheet_id = ? '
            'ORDER BY work_date, id', [timesheet_id], 'timesheet_lines')


def _load_work_order(ds, work_order_id) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM external_work_orders WHERE id = ?',
        [work_order_id], 'external_work_orders')
    return rows[0] if rows else None


def _load_invoice(ds, invoice_id) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM external_worker_invoices WHERE id = ?',
        [invoice_id], 'external_worker_invoices')
    return rows[0] if rows else None


def _as_date(value) -> Optional[date]:
    if value in (None, ''):
        return None
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None


# ── 审计 / 事件 ───────────────────────────────────────────────────────────
def _write_audit(ds, actor, object_type: str, object_id, action: str,
                 old_value, new_value, extra: Dict[str, Any]) -> None:
    actor_id = actor if isinstance(actor, int) else None
    _tenant_scoped_execute(
        ds,
        'INSERT INTO audit_logs (log_category, log_level, object_type, '
        'object_id, action, field_name, old_value, new_value, user_id, '
        'user_name, created_at, reason_code, extra_data) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        ['business', 'INFO', object_type, object_id, action, 'status',
         old_value, new_value, actor_id, str(actor or 'system'),
         datetime.now().isoformat(timespec='seconds'), action,
         json.dumps(extra, ensure_ascii=False)],
        'audit_logs')


def _emit(ds, name: str, entity: str, entity_id, payload: Dict[str, Any],
          transaction_id: str) -> None:
    enqueue_event(
        ds,
        PublisherContract(app_id=EVENT_APP_ID, name=name, entity=entity,
                          trigger='command'),
        entity_id=str(entity_id), payload=payload,
        transaction_id=transaction_id,
    )


def _default_data_source():
    from meta.services.query_service import _get_data_source
    try:
        return _get_data_source()
    except Exception:
        return None


# ── 工时审批（ApproveTimesheet） ─────────────────────────────────────────
def _validate_timesheet_lines(lines, period_start, period_end, ds=None):
    """工时行完整性 + 期间归属 + time_entry 恒等校验，返回聚合工时与周工时。

    验收 40：``timesheet_line.time_entry_id`` 有值时，日期 / 工时 / 工时类型
    必须与源 ``time_entries`` 行一致，拒绝任何独立篡改。
    """
    if not lines:
        raise ExternalWorkerSettlementError(
            'WORKER_TIMESHEET_LINES_EMPTY', '工时单没有明细行，无法审批', 422)
    total_hours = 0.0
    week_totals: Dict[Tuple[int, int], float] = {}
    for line in lines:
        hours = line.get('hours')
        ot_hours = line.get('ot_hours') or 0
        if hours is None or float(hours) < 0 or float(ot_hours) < 0:
            raise ExternalWorkerSettlementError(
                'WORKER_TIMESHEET_LINE_INVALID',
                '工时行不完整或工时非法: %s' % line.get('id'), 422)
        work_date = _as_date(line.get('work_date'))
        if work_date is None:
            raise ExternalWorkerSettlementError(
                'WORKER_TIMESHEET_LINE_INVALID',
                '工时行缺少工作日期: %s' % line.get('id'), 422)
        if period_start and work_date < period_start:
            raise ExternalWorkerSettlementError(
                'WORKER_TIMESHEET_DATE_OUT_OF_PERIOD',
                '工时日期早于结算期间: %s' % work_date.isoformat(), 422)
        if period_end and work_date > period_end:
            raise ExternalWorkerSettlementError(
                'WORKER_TIMESHEET_DATE_OUT_OF_PERIOD',
                '工时日期晚于结算期间: %s' % work_date.isoformat(), 422)
        line_hours = float(hours) + float(ot_hours)
        entry_id = line.get('time_entry_id')
        if entry_id not in (None, '', 0):
            if ds is None:
                raise ExternalWorkerSettlementError(
                    'WORKER_SETTLEMENT_DATA_SOURCE_UNAVAILABLE',
                    '缺少数据源，无法校验工时来源', 503)
            rows = _tenant_scoped_query(
                ds,
                'SELECT id, work_date, minutes, labor_type FROM time_entries '
                'WHERE id = ?',
                [entry_id], 'time_entries')
            entry = rows[0] if rows else None
            if entry is None:
                raise ExternalWorkerSettlementError(
                    'WORKER_TIMESHEET_TIME_ENTRY_MISSING',
                    '工时行引用的 time_entry 不存在: %s' % entry_id, 422)
            entry_date = _as_date(entry.get('work_date'))
            if entry_date != work_date:
                raise ExternalWorkerSettlementError(
                    'WORKER_TIMESHEET_TIME_ENTRY_MISMATCH',
                    '工时行日期与 time_entry 不一致: %s vs %s'
                    % (work_date.isoformat(),
                       entry_date.isoformat() if entry_date else ''),
                    422)
            entry_hours = float(entry.get('minutes') or 0) / 60.0
            if abs(line_hours - entry_hours) > 1e-4:
                raise ExternalWorkerSettlementError(
                    'WORKER_TIMESHEET_TIME_ENTRY_MISMATCH',
                    '工时行 %s 与 time_entry %s 工时不一致（%s vs %s 小时）'
                    % (line.get('id'), entry_id, line_hours, entry_hours), 422)
            line_labor = line.get('labor_type')
            entry_labor = entry.get('labor_type')
            if (line_labor not in (None, '') and entry_labor not in (None, '')
                    and str(line_labor) != str(entry_labor)):
                raise ExternalWorkerSettlementError(
                    'WORKER_TIMESHEET_TIME_ENTRY_MISMATCH',
                    '工时类型与 time_entry 不一致: %s vs %s'
                    % (line_labor, entry_labor), 422)
        total_hours += line_hours
        week = work_date.isocalendar()[:2]
        week_totals[week] = week_totals.get(week, 0.0) + line_hours
    return round(total_hours, 4), week_totals


def approve_timesheet(timesheet_id, *, actor: str = '', data_source=None) -> Dict[str, Any]:
    """审批工时单：submitted → approved（幂等）。

    守卫：工时行完整、日期落在期间内、每周总工时不超过 work_order
    ``max_hours_per_week``。
    """
    ds = data_source or _default_data_source()
    if ds is None:
        raise ExternalWorkerSettlementError(
            'WORKER_SETTLEMENT_DATA_SOURCE_UNAVAILABLE', '数据源不可用', 503)

    timesheet = _load_timesheet(ds, timesheet_id)
    if timesheet is None:
        raise ExternalWorkerSettlementError(
            'WORKER_TIMESHEET_NOT_FOUND', '工时单不存在', 404)

    status = str(timesheet.get('status') or '')
    if status == TIMESHEET_APPROVED_STATUS:
        return {
            'approved': False,
            'reused': True,
            'timesheet_id': timesheet.get('id'),
            'status': TIMESHEET_APPROVED_STATUS,
            'total_hours': timesheet.get('total_hours'),
        }
    if status != TIMESHEET_SUBMITTED:
        raise ExternalWorkerSettlementError(
            'WORKER_TIMESHEET_STATUS_INVALID',
            '仅 submitted 状态的工时单可审批，当前: %s' % status, 409)

    period_start = _as_date(timesheet.get('period_start'))
    period_end = _as_date(timesheet.get('period_end'))
    lines = _load_timesheet_lines(ds, timesheet.get('id'))
    total_hours, week_totals = _validate_timesheet_lines(
        lines, period_start, period_end, ds)

    work_order = _load_work_order(ds, timesheet.get('external_work_order_id'))
    if work_order is None:
        raise ExternalWorkerSettlementError(
            'WORKER_TIMESHEET_WORK_ORDER_NOT_FOUND', '关联派工单不存在', 404)
    cap = work_order.get('max_hours_per_week')
    if cap not in (None, '') and float(cap) > 0:
        for (year, week), week_hours in sorted(week_totals.items()):
            if week_hours > float(cap) + 1e-9:
                raise ExternalWorkerSettlementError(
                    'WORKER_TIMESHEET_WEEKLY_CAP_EXCEEDED',
                    '第 %s-%s 周工时 %s 超过上限 %s'
                    % (year, week, week_hours, cap), 422)

    now = datetime.now().isoformat(timespec='seconds')
    _tenant_scoped_execute(
        ds,
        'UPDATE timesheets SET status = ?, total_hours = ?, updated_at = ? '
        'WHERE id = ?',
        [TIMESHEET_APPROVED_STATUS, total_hours, now, timesheet.get('id')],
        'timesheets')
    if isinstance(actor, int):
        _tenant_scoped_execute(
            ds,
            'UPDATE timesheet_lines SET approver_id = ?, updated_at = ? '
            'WHERE timesheet_id = ? AND (approver_id IS NULL OR approver_id = 0)',
            [actor, now, timesheet.get('id')], 'timesheet_lines')

    _write_audit(ds, actor, 'timesheet', timesheet.get('id'),
                 'APPROVE_TIMESHEET', status, TIMESHEET_APPROVED_STATUS,
                 {'timesheet_id': timesheet.get('id'),
                  'total_hours': total_hours})
    _emit(ds, TIMESHEET_APPROVED, 'timesheet', timesheet.get('id'),
          {'timesheet_id': timesheet.get('id'),
           'external_work_order_id': timesheet.get('external_work_order_id'),
           'total_hours': total_hours,
           'status': TIMESHEET_APPROVED_STATUS},
          'approve_timesheet:%s' % timesheet.get('id'))

    return {
        'approved': True,
        'reused': False,
        'timesheet_id': timesheet.get('id'),
        'status': TIMESHEET_APPROVED_STATUS,
        'total_hours': total_hours,
        'event_name': TIMESHEET_APPROVED,
    }


# ── 结算单生成（按已审批工时） ───────────────────────────────────────────
def _expected_amount(ds, timesheets: List[Dict[str, Any]]) -> Optional[float]:
    """按派工单费率卡计算期望金额；任一派工单缺费率返回 None。"""
    total = 0.0
    for timesheet in timesheets:
        work_order = _load_work_order(
            ds, timesheet.get('external_work_order_id'))
        rate = None
        if work_order is not None and work_order.get('rate_card_id'):
            rows = _tenant_scoped_query(
                ds,
                "SELECT rate_amount, ot_multiplier FROM rate_card_lines "
                "WHERE rate_card_id = ? AND rate_unit = 'hour' ORDER BY id",
                [work_order.get('rate_card_id')], 'rate_card_lines')
            if rows:
                rate = rows[0]
        if rate is None:
            return None
        rate_amount = float(rate.get('rate_amount') or 0)
        ot_multiplier = float(rate.get('ot_multiplier') or 1)
        for line in _load_timesheet_lines(ds, timesheet.get('id')):
            hours = float(line.get('hours') or 0)
            ot_hours = float(line.get('ot_hours') or 0)
            total += hours * rate_amount + ot_hours * rate_amount * ot_multiplier
    return round(total, 2)


def _amount_matches(amount: float, expected: float, ds=None) -> bool:
    """金额对账：绝对 + 相对容差，取值可由控制参数按租户覆盖。"""
    abs_tolerance = float(read_parameter(
        ds, 'external_worker_settlement_tolerance_abs',
        AMOUNT_TOLERANCE_ABS) or AMOUNT_TOLERANCE_ABS)
    rate = float(read_parameter(
        ds, 'external_worker_settlement_tolerance_rate',
        AMOUNT_TOLERANCE_RATE) or AMOUNT_TOLERANCE_RATE)
    tolerance = max(abs_tolerance, abs(expected) * rate)
    return abs(float(amount) - expected) <= tolerance


def create_external_invoice(*, invoice_no: str,
                            supplier_party_id,
                            period_start,
                            period_end,
                            currency_code: str,
                            amount,
                            tax_amount=0,
                            timesheet_ids=None,
                            engagement_id=None,
                            variance_reason_code: Optional[str] = None,
                            actor: str = '',
                            data_source=None) -> Dict[str, Any]:
    """按已审批工时生成外部用工结算单（unmatched / matched / variance）。

    金额是供应商账单事实，不做「由工时反推」；期望金额仅用于对账。
    """
    ds = data_source or _default_data_source()
    if ds is None:
        raise ExternalWorkerSettlementError(
            'WORKER_SETTLEMENT_DATA_SOURCE_UNAVAILABLE', '数据源不可用', 503)

    invoice_no = str(invoice_no or '').strip()
    currency_code = str(currency_code or '').strip().upper()
    if not invoice_no:
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_NO_REQUIRED', '结算单号不能为空')
    if len(currency_code) != 3:
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_CURRENCY_INVALID', '币种必须为 3 位编码')
    if supplier_party_id in (None, ''):
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_SUPPLIER_REQUIRED', 'supplier_party_id 不能为空')
    start = _as_date(period_start)
    end = _as_date(period_end)
    if start is None or end is None or start > end:
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_PERIOD_INVALID', '结算期间非法')
    try:
        amount_value = float(amount)
        tax_value = float(tax_amount or 0)
    except (TypeError, ValueError):
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_AMOUNT_INVALID', '金额非法')
    if amount_value < 0 or tax_value < 0:
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_AMOUNT_INVALID', '金额不能为负')

    ids = sorted({int(item) for item in (timesheet_ids or [])})
    if not ids:
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_TIMESHEETS_REQUIRED', '结算单必须关联工时单', 422)
    placeholders = ', '.join('?' for _ in ids)
    timesheets = _tenant_scoped_query(
        ds, 'SELECT * FROM timesheets WHERE id IN (%s)' % placeholders,
        ids, 'timesheets')
    if len(timesheets) != len(ids):
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_TIMESHEET_NOT_FOUND', '部分工时单不存在', 404)
    for timesheet in timesheets:
        if str(timesheet.get('status') or '') != TIMESHEET_APPROVED_STATUS:
            raise ExternalWorkerSettlementError(
                'WORKER_INVOICE_TIMESHEET_NOT_APPROVED',
                '工时单未审批通过: %s' % timesheet.get('id'), 409)

    # 派工单 → 合同 → 供应商一致性
    order_ids = sorted({int(ts.get('external_work_order_id'))
                        for ts in timesheets})
    order_placeholders = ', '.join('?' for _ in order_ids)
    orders = _tenant_scoped_query(
        ds,
        'SELECT * FROM external_work_orders WHERE id IN (%s)'
        % order_placeholders, order_ids, 'external_work_orders')
    if len(orders) != len(order_ids):
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_WORK_ORDER_NOT_FOUND', '部分派工单不存在', 404)
    engagement_ids = {int(order.get('engagement_id')) for order in orders}
    if engagement_id in (None, ''):
        if len(engagement_ids) != 1:
            raise ExternalWorkerSettlementError(
                'WORKER_INVOICE_MULTI_ENGAGEMENT',
                '一次结算仅允许同一合同下的工时单', 422)
        engagement_id = next(iter(engagement_ids))
    else:
        engagement_id = int(engagement_id)
        if engagement_ids != {engagement_id}:
            raise ExternalWorkerSettlementError(
                'WORKER_INVOICE_ENGAGEMENT_MISMATCH',
                '工时单与指定合同不一致', 422)

    engagement_rows = _tenant_scoped_query(
        ds, 'SELECT * FROM engagements WHERE id = ?',
        [engagement_id], 'engagements')
    if not engagement_rows:
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_ENGAGEMENT_NOT_FOUND', '合同不存在', 404)
    if int(engagement_rows[0].get('supplier_party_id')) != int(supplier_party_id):
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_SUPPLIER_MISMATCH',
            '结算单供应商与合同供应商不一致', 422)

    duplicated = _tenant_scoped_query(
        ds,
        'SELECT id FROM external_worker_invoices WHERE supplier_party_id = ? '
        'AND invoice_no = ?', [supplier_party_id, invoice_no],
        'external_worker_invoices')
    if duplicated:
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_NO_DUPLICATED', '供应商发票号已存在', 409)

    expected = _expected_amount(ds, timesheets)
    if expected is None:
        match_status = INVOICE_UNMATCHED
    elif _amount_matches(amount_value, expected, ds):
        match_status = INVOICE_MATCHED
    else:
        if not str(variance_reason_code or '').strip():
            raise ExternalWorkerSettlementError(
                'WORKER_INVOICE_VARIANCE_REASON_REQUIRED',
                '金额差异必须提供差异原因码', 422)
        match_status = INVOICE_VARIANCE

    now = datetime.now().isoformat(timespec='seconds')
    cursor = _tenant_scoped_execute(
        ds,
        'INSERT INTO external_worker_invoices (invoice_no, supplier_party_id, '
        'engagement_id, period_start, period_end, amount, tax_amount, '
        'currency_code, match_status, variance_reason_code, payment_status, '
        'source_timesheet_ids, created_at, updated_at, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [invoice_no, int(supplier_party_id), engagement_id,
         start.isoformat(), end.isoformat(), amount_value, tax_value,
         currency_code, match_status,
         (variance_reason_code or None) if match_status == INVOICE_VARIANCE else None,
         'pending', json.dumps(ids), now, now, current_tenant_id()],
        'external_worker_invoices')
    invoice_id = getattr(cursor, 'lastrowid', None)
    if not invoice_id:
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_CREATE_FAILED', '结算单创建失败', 500)

    # invoiced 后禁止改工时：生成结算单即锁定工时单。
    _tenant_scoped_execute(
        ds,
        'UPDATE timesheets SET status = ?, updated_at = ? WHERE id IN (%s)'
        % placeholders, [TIMESHEET_INVOICED, now] + ids, 'timesheets')

    _write_audit(ds, actor, 'external_worker_invoice', invoice_id,
                 'CREATE_EXTERNAL_INVOICE', None, match_status,
                 {'invoice_no': invoice_no,
                  'supplier_party_id': supplier_party_id,
                  'engagement_id': engagement_id,
                  'source_timesheet_ids': ids,
                  'amount': amount_value,
                  'expected_amount': expected,
                  'match_status': match_status})

    return {
        'invoice_id': int(invoice_id),
        'invoice_no': invoice_no,
        'supplier_party_id': int(supplier_party_id),
        'engagement_id': engagement_id,
        'match_status': match_status,
        'expected_amount': expected,
        'amount': amount_value,
        'source_timesheet_ids': ids,
    }


# ── 结算单审批（ApproveExternalInvoice） ─────────────────────────────────
def approve_external_invoice(invoice_id, *, actor: str = '',
                             data_source=None) -> Dict[str, Any]:
    """审批结算单：matched / variance(已说明) → approved（幂等）。"""
    ds = data_source or _default_data_source()
    if ds is None:
        raise ExternalWorkerSettlementError(
            'WORKER_SETTLEMENT_DATA_SOURCE_UNAVAILABLE', '数据源不可用', 503)

    invoice = _load_invoice(ds, invoice_id)
    if invoice is None:
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_NOT_FOUND', '结算单不存在', 404)

    match_status = str(invoice.get('match_status') or '')
    if match_status == INVOICE_APPROVED_STATUS:
        return {
            'approved': False,
            'reused': True,
            'invoice_id': invoice.get('id'),
            'match_status': INVOICE_APPROVED_STATUS,
        }
    if match_status not in (INVOICE_MATCHED, INVOICE_VARIANCE):
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_NOT_MATCHED',
            '结算单尚未与工时匹配，不能审批: %s' % match_status, 409)
    if match_status == INVOICE_VARIANCE and not str(
            invoice.get('variance_reason_code') or '').strip():
        raise ExternalWorkerSettlementError(
            'WORKER_INVOICE_VARIANCE_REASON_REQUIRED',
            '金额差异必须提供差异原因码', 422)

    now = datetime.now().isoformat(timespec='seconds')
    _tenant_scoped_execute(
        ds,
        'UPDATE external_worker_invoices SET match_status = ?, updated_at = ? '
        'WHERE id = ?',
        [INVOICE_APPROVED_STATUS, now, invoice.get('id')],
        'external_worker_invoices')
    _write_audit(ds, actor, 'external_worker_invoice', invoice.get('id'),
                 'APPROVE_EXTERNAL_INVOICE', match_status,
                 INVOICE_APPROVED_STATUS,
                 {'invoice_no': invoice.get('invoice_no'),
                  'variance_reason_code': invoice.get('variance_reason_code')})
    _emit(ds, EXTERNAL_INVOICE_APPROVED, 'external_worker_invoice',
          invoice.get('id'),
          {'invoice_id': invoice.get('id'),
           'invoice_no': invoice.get('invoice_no'),
           'supplier_party_id': invoice.get('supplier_party_id'),
           'amount': invoice.get('amount'),
           'currency_code': invoice.get('currency_code'),
           'match_status': INVOICE_APPROVED_STATUS},
          'approve_external_invoice:%s' % invoice.get('id'))

    return {
        'approved': True,
        'reused': False,
        'invoice_id': invoice.get('id'),
        'match_status': INVOICE_APPROVED_STATUS,
        'event_name': EXTERNAL_INVOICE_APPROVED,
    }