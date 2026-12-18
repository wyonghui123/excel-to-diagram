# -*- coding: utf-8 -*-
"""报销付款服务（D14 / L1）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §4.16 / §5.8 / §6.8
职责:
  · 批准后按 payee 生成付款指令：员工净付 =
    employee_payable_amount − advance_applied_amount；发卡行应付 =
    card_issuer_payable_amount；无应付不生成付款；
  · 付款指令导出（stable 排序 + 批次号）、回执登记（exported→paid）、取消；
  · 回执登记后由 expense_service.mark_claim_paid_if_settled 推进报销单状态；
  · action_runtime handlers。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.expense_common import (
    TABLE_CLAIM,
    ExpenseError,
    actor_label,
    allocate_document_number,
    audit,
    dumps_json,
    emit_event,
    fail,
    fetch_all,
    fetch_one,
    insert_row,
    now_iso,
    round_money,
    table_exists,
    update_row,
)

TABLE_PAYMENT = 'expense_payments'


def _require_claim(ds, claim_id: int) -> Dict[str, Any]:
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_CLAIM,
                    (int(claim_id),), TABLE_CLAIM)
    if not row:
        fail('expense_claim_not_found', '报销单不存在: %s' % claim_id, 404)
    return row


def get_payment(ds, payment_id: int) -> Dict[str, Any]:
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_PAYMENT,
                    (int(payment_id),), TABLE_PAYMENT)
    if not row:
        fail('expense_payment_not_found', '付款指令不存在: %s' % payment_id, 404)
    return row


def list_payments(ds, *, claim_id: Any = None, status: Optional[str] = None,
                  payee_type: Optional[str] = None, keyword: Optional[str] = None,
                  batch_no: Optional[str] = None) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM %s WHERE 1=1' % TABLE_PAYMENT
    params: List[Any] = []
    if claim_id not in (None, ''):
        sql += ' AND claim_id = ?'
        params.append(int(claim_id))
    if status:
        sql += ' AND status = ?'
        params.append(status)
    if payee_type:
        sql += ' AND payee_type = ?'
        params.append(payee_type)
    if batch_no:
        sql += ' AND export_batch_no = ?'
        params.append(batch_no)
    if keyword:
        sql += ' AND (payment_no LIKE ? OR payment_reference LIKE ?)'
        params.extend(['%' + keyword + '%', '%' + keyword + '%'])
    sql += ' ORDER BY id DESC'
    return fetch_all(ds, sql, params, TABLE_PAYMENT)


def _fallback_payment_no(ds, offset: int = 1) -> str:
    max_id = 0
    try:
        row = ds.execute('SELECT COALESCE(MAX(id), 0) FROM expense_payments').fetchone()
        max_id = int(row[0] or 0) if row else 0
    except Exception:  # noqa: BLE001
        max_id = 0
    stamp = now_iso()[:7].replace('-', '')
    return 'PAY-%s-%05d' % (stamp, max_id + offset)


def _allocate_payment_no(ds, offset: int = 1) -> str:
    fallback = _fallback_payment_no(ds, offset)
    try:
        number = allocate_document_number(
            ds, 'expense_payment',
            {'payment_no': None, 'created_at': now_iso()}, fallback=fallback)
        return number
    except ExpenseError:
        return fallback


def generate_claim_payments(ds, claim_id: int, actor: Any = None) -> List[Dict[str, Any]]:
    claim = _require_claim(ds, claim_id)
    if claim['status'] not in ('approved', 'ready_for_payment'):
        fail('expense_invalid_status_transition',
             '仅已批准报销单可生成付款，当前状态: %s' % claim['status'])
    active = fetch_all(
        ds, "SELECT * FROM %s WHERE claim_id = ? AND status IN "
            "('pending', 'exported', 'paid')" % TABLE_PAYMENT,
        (int(claim_id),), TABLE_PAYMENT)
    if active:
        fail('expense_payment_already_exists', '该报销单已存在有效付款指令')
    employee_payable = float(claim.get('employee_payable_amount') or 0)
    advance_applied = float(claim.get('advance_applied_amount') or 0)
    net_employee = round_money(max(0.0, employee_payable - advance_applied), 4)
    card_payable = round_money(float(claim.get('card_issuer_payable_amount') or 0), 4)
    specs: List[Dict[str, Any]] = []
    if net_employee > 0.005:
        specs.append({
            'payee_type': 'employee',
            'payee_employee_id': int(claim['requester_employee_id']),
            'card_issuer_party_id': None,
            'payment_amount': net_employee,
            'advance_applied_amount': round_money(advance_applied, 4),
        })
    if card_payable > 0.005:
        specs.append({
            'payee_type': 'card_issuer',
            'payee_employee_id': None,
            'card_issuer_party_id': claim.get('card_issuer_party_id'),
            'payment_amount': card_payable,
            'advance_applied_amount': 0.0,
        })
    if not specs:
        return []

    # 取号必须在事务外（NumberSequenceEngine 约束）；若调用方已在事务内则回落局部号
    numbers = [_allocate_payment_no(ds, offset=index + 1)
               for index in range(len(specs))]
    created: List[Dict[str, Any]] = []
    with ds.transaction():
        for number, spec in zip(numbers, specs):
            payment_id = insert_row(ds, TABLE_PAYMENT, {
                'payment_no': number,
                'claim_id': int(claim_id),
                'payee_type': spec['payee_type'],
                'payee_employee_id': spec['payee_employee_id'],
                'card_issuer_party_id': spec['card_issuer_party_id'],
                'payment_amount': spec['payment_amount'],
                'currency_id': int(claim['currency_id']),
                'advance_applied_amount': spec['advance_applied_amount'],
                'status': 'pending',
                'export_batch_no': None,
                'exported_at': None,
                'paid_at': None,
                'payment_reference': None,
                'bank_account_snapshot': dumps_json({
                    'placeholder': True,
                    'payee_type': spec['payee_type'],
                    'note': 'P0 付款指令占位，未接真实银行/卡组织',
                }),
            })
            payment = get_payment(ds, payment_id)
            created.append(payment)
            audit(ds, 'expense_payment', payment_id, 'create', after=payment,
                  actor=actor)
        if claim['status'] == 'approved':
            updated = {
                'status': 'ready_for_payment',
                'version': int(claim.get('version') or 0) + 1,
            }
            rowcount = update_row(ds, TABLE_CLAIM, claim_id, updated,
                                  expected_version=int(claim.get('version') or 0))
            if rowcount == 0:
                fail('expense_concurrent_modification', '报销单已被其他操作修改')
        audit(ds, 'expense_claim', claim_id, 'payment_generated',
              after={'payments': [item['payment_no'] for item in created]},
              actor=actor)
        emit_event(ds, 'expense_payment.generated', 'expense_claim', claim_id,
                   {'payments': len(created)})
    return created


def export_payments(ds, payment_ids: Optional[List[int]] = None,
                    batch_no: Optional[str] = None, actor: Any = None,
                    claim_id: Any = None) -> Dict[str, Any]:
    sql = 'SELECT * FROM %s WHERE status = ?' % TABLE_PAYMENT
    params: List[Any] = ['pending']
    if payment_ids:
        ids = [int(item) for item in payment_ids]
        placeholders = ', '.join('?' for _ in ids)
        sql += ' AND id IN (%s)' % placeholders
        params.extend(ids)
    if claim_id not in (None, ''):
        sql += ' AND claim_id = ?'
        params.append(int(claim_id))
    sql += ' ORDER BY id ASC'
    payments = fetch_all(ds, sql, params, TABLE_PAYMENT)
    now = now_iso()
    if not batch_no:
        batch_suffix = now[:10].replace('-', '')
        batch_no = 'PAYEXP-%s-%d' % (batch_suffix, len(payments))
    exported_at = now_iso()
    with ds.transaction():
        for payment in payments:
            before = dict(payment)
            update_row(ds, TABLE_PAYMENT, int(payment['id']), {
                'status': 'exported',
                'export_batch_no': batch_no,
                'exported_at': exported_at,
            })
            audit(ds, 'expense_payment', int(payment['id']), 'export',
                  before=before, after=get_payment(ds, int(payment['id'])),
                  actor=actor, reason=batch_no)
        emit_event(ds, 'expense_payment.exported', 'expense_payment', 0,
                   {'batch_no': batch_no, 'count': len(payments)},
                   dedupe_suffix=batch_no)
    rows = list_payments(ds, batch_no=batch_no)
    return {
        'batch_no': batch_no,
        'exported_at': exported_at,
        'count': len(rows),
        'total_amount': round_money(sum(float(row.get('payment_amount') or 0)
                                        for row in rows), 4),
        'payments': rows,
    }


def record_payment_receipt(ds, payment_id: int,
                           payment_reference: Optional[str] = None,
                           paid_at: Optional[str] = None,
                           status: str = 'paid', actor: Any = None,
                           failure_reason: Optional[str] = None) -> Dict[str, Any]:
    payment = get_payment(ds, payment_id)
    status_norm = str(status or 'paid').lower()
    if status_norm == 'paid':
        if payment['status'] == 'paid':
            # 幂等：同一回执重复提交直接返回
            if not payment_reference or payment.get('payment_reference') == payment_reference:
                return {**payment, 'claim': _maybe_claim(ds, payment.get('claim_id'))}
            fail('expense_payment_invalid_state', '付款指令已登记回执，不能更改回执流水')
        if payment['status'] != 'exported':
            fail('expense_payment_invalid_state',
                 '仅已导出付款指令可登记回执，当前状态: %s' % payment['status'])
        with ds.transaction():
            update_row(ds, TABLE_PAYMENT, payment_id, {
                'status': 'paid',
                'payment_reference': payment_reference,
                'paid_at': (paid_at or now_iso()),
            })
            after = get_payment(ds, payment_id)
            audit(ds, 'expense_payment', payment_id, 'receipt', before=payment,
                  after=after, actor=actor, reason=payment_reference)
            emit_event(ds, 'expense_payment.paid', 'expense_payment', payment_id,
                       {'payment_reference': payment_reference,
                        'claim_id': payment.get('claim_id')})
            if payment.get('claim_id'):
                from meta.services.expense_service import (
                    mark_claim_paid_if_settled, recalculate_claim_totals)
                recalculate_claim_totals(ds, int(payment['claim_id']))
                mark_claim_paid_if_settled(ds, int(payment['claim_id']), actor=actor)
        return {**get_payment(ds, payment_id),
                'claim': _maybe_claim(ds, payment.get('claim_id'))}
    if status_norm == 'failed':
        if payment['status'] not in ('exported', 'pending'):
            fail('expense_payment_invalid_state',
                 '当前状态不可标记失败: %s' % payment['status'])
        with ds.transaction():
            update_row(ds, TABLE_PAYMENT, payment_id, {
                'status': 'failed',
                'payment_reference': payment_reference,
            })
            after = get_payment(ds, payment_id)
            audit(ds, 'expense_payment', payment_id, 'fail', before=payment,
                  after=after, actor=actor, reason=failure_reason or payment_reference)
            emit_event(ds, 'expense_payment.failed', 'expense_payment', payment_id,
                       {'reason': failure_reason})
        return {**get_payment(ds, payment_id),
                'claim': _maybe_claim(ds, payment.get('claim_id'))}
    fail('expense_payment_invalid_state', '未知回执状态: %s' % status)


def _maybe_claim(ds, claim_id: Any) -> Optional[Dict[str, Any]]:
    if claim_id in (None, ''):
        return None
    try:
        row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_CLAIM,
                        (int(claim_id),), TABLE_CLAIM)
        return row
    except Exception:  # noqa: BLE001
        return None


def cancel_payment(ds, payment_id: int, reason: Optional[str] = None,
                   actor: Any = None) -> Dict[str, Any]:
    payment = get_payment(ds, payment_id)
    if payment['status'] != 'pending':
        fail('expense_payment_invalid_state',
             '仅待付款指令可取消，当前状态: %s' % payment['status'])
    with ds.transaction():
        update_row(ds, TABLE_PAYMENT, payment_id, {'status': 'cancelled'})
        after = get_payment(ds, payment_id)
        audit(ds, 'expense_payment', payment_id, 'cancel', before=payment,
              after=after, actor=actor, reason=reason)
        emit_event(ds, 'expense_payment.cancelled', 'expense_payment', payment_id,
                   {'reason': reason})
    return after


# ── action_runtime handlers ───────────────────────────────────────────────
def _handler_ds():
    from meta.core.action_audit import resolve_action_data_source
    return resolve_action_data_source()


def _handler_actor(context: Optional[Dict[str, Any]]):
    context = context or {}
    return context.get('actor') or context.get('user') or context.get('user_id')


def _record_id(params: Dict[str, Any], context: Optional[Dict[str, Any]]) -> Optional[int]:
    params = params or {}
    value = params.get('id') or params.get('payment_id') or params.get('record_id')
    if value in (None, '') and context:
        value = context.get('record_id') or (context.get('record') or {}).get('id')
    return int(value) if value not in (None, '') else None


def export_payment_handler(params, context=None):
    ds = _handler_ds()
    params = params or {}
    try:
        payment_id = _record_id(params, context)
        payment_ids = params.get('payment_ids')
        if payment_id is not None and not payment_ids:
            payment_ids = [payment_id]
        with ds.transaction():
            data = export_payments(
                ds, payment_ids=payment_ids,
                batch_no=params.get('batch_no') or params.get('export_batch_no'),
                claim_id=params.get('claim_id'),
                actor=_handler_actor(context))
        return {'success': True, 'data': data, 'message': '付款指令已导出'}
    except ExpenseError as exc:
        return {'success': False, 'error': {'code': exc.code, 'message': exc.message},
                'message': exc.message}


def record_payment_receipt_handler(params, context=None):
    ds = _handler_ds()
    params = params or {}
    try:
        payment_id = _record_id(params, context)
        if payment_id is None:
            fail('expense_payment_not_found', '缺少付款指令 id')
        with ds.transaction():
            data = record_payment_receipt(
                ds, payment_id,
                payment_reference=params.get('payment_reference'),
                paid_at=params.get('paid_at'),
                status=params.get('status') or 'paid',
                failure_reason=params.get('failure_reason'),
                actor=_handler_actor(context))
        return {'success': True, 'data': data, 'message': '付款回执已登记'}
    except ExpenseError as exc:
        return {'success': False, 'error': {'code': exc.code, 'message': exc.message},
                'message': exc.message}


def cancel_payment_handler(params, context=None):
    ds = _handler_ds()
    params = params or {}
    try:
        payment_id = _record_id(params, context)
        if payment_id is None:
            fail('expense_payment_not_found', '缺少付款指令 id')
        with ds.transaction():
            data = cancel_payment(ds, payment_id, reason=params.get('reason'),
                                  actor=_handler_actor(context))
        return {'success': True, 'data': data, 'message': '付款指令已取消'}
    except ExpenseError as exc:
        return {'success': False, 'error': {'code': exc.code, 'message': exc.message},
                'message': exc.message}
