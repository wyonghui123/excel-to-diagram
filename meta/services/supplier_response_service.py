# -*- coding: utf-8 -*-
"""供应商报价（响应）服务：代录 / 修订 / 撤回。

依据: spec.md §6.2（实现契约）
      docs/specs/spec-supplier-sourcing-object-model-2026-11-20.md v1.2（N-24 有效修订）

口径:
  · 允许报价的谈判状态：published / closed / evaluating；
  · 供应商必须在受邀名单内；报价行必须属于本谈判且未取消；
  · `due_at` 之后是否接受迟到报价由谈判头 `allow_late_response` 决定；
  · `revision_no = COALESCE(MAX(revision_no),0)+1`（同谈判同供应商），
    `response_no = {negotiation_no}-S{supplier_party_id}-R{revision_no}`
    （`UNIQUE(response_no)` 要求含供应商段，否则多供应商首版编号会撞唯一索引）；
  · 有效响应（N-24）复用谈判服务的实现，避免两份口径漂移；
  · 每次写后写 audit_logs（object_type='supplier_response'）。
"""

from typing import Any, Dict, List, Optional

from meta.core.transition_service import TransitionConflict, TransitionService
from meta.services.supplier_negotiation_service import (
    NEGOTIATION_LINE_TABLE,
    RESPONSE_TABLE,
    RESPONSE_LINE_TABLE,
    SUPPLIER_TABLE,
    SupplierSourcingError,
    _load,
    _now_text,
    _parse_datetime,
    _transaction,
    _write_audit,
    _inserted_id,
    effective_responses as _effective_responses,
)

AUDIT_OBJECT_TYPE = 'supplier_response'

#: 允许提交报价的谈判状态
RESPONSE_ALLOWED_STATUSES = ('published', 'closed', 'evaluating')

#: 允许撤回的响应状态
WITHDRAWABLE_STATUSES = ('submitted', 'shortlisted')


def _number(value: Any) -> Optional[float]:
    """转数字；空值 / 非法值返回 None。"""
    if value in (None, ''):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_or_none(value: Any) -> Optional[int]:
    if value in (None, ''):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _load_response_lines(ds, negotiation_id: Any) -> Dict[int, Dict[str, Any]]:
    rows = ds.query(
        'SELECT * FROM {0} WHERE negotiation_id = ?'.format(
            NEGOTIATION_LINE_TABLE), [negotiation_id])
    return {int(row['id']): row for row in rows}


def submit_response(ds, negotiation_id: Any, payload: Dict[str, Any], *,
                    user_id: Any = None, now: Any = None) -> Dict[str, Any]:
    """代录 / 提交一份报价（自动生成下一修订号）。"""
    negotiation = _load(ds, negotiation_id)
    status = str(negotiation.get('status'))
    if status not in RESPONSE_ALLOWED_STATUSES:
        raise SupplierSourcingError(
            'NEGOTIATION_NOT_ACCEPTING_RESPONSES',
            '谈判 {0} 当前状态 {1} 不接受报价'.format(
                negotiation.get('negotiation_no'), status),
            status_code=409)

    supplier_party_id = _int_or_none(payload.get('supplier_party_id'))
    if not supplier_party_id:
        raise SupplierSourcingError('SUPPLIER_REQUIRED', '缺少 supplier_party_id')

    invited = ds.query(
        'SELECT id, invitation_status FROM {0} '
        ' WHERE negotiation_id = ? AND supplier_party_id = ?'.format(SUPPLIER_TABLE),
        [negotiation_id, supplier_party_id])
    if not invited or str(invited[0].get('invitation_status')) == 'withdrawn':
        raise SupplierSourcingError(
            'SUPPLIER_NOT_INVITED',
            '供应商 {0} 不在谈判 {1} 的受邀名单中'.format(
                supplier_party_id, negotiation.get('negotiation_no')),
            status_code=403)

    stamp = _now_text(now)
    due_at = _parse_datetime(negotiation.get('due_at'))
    if due_at is not None:
        current = _parse_datetime(stamp) or _parse_datetime(_now_text())
        allow_late = bool(_int_or_none(negotiation.get('allow_late_response')) or 0)
        if current is not None and current > due_at and not allow_late:
            raise SupplierSourcingError(
                'LATE_RESPONSE_NOT_ALLOWED',
                '谈判 {0} 已于 {1} 截止，且不允许迟到报价'.format(
                    negotiation.get('negotiation_no'), negotiation.get('due_at')),
                status_code=409)

    raw_lines = payload.get('lines') or []
    if not isinstance(raw_lines, list) or not raw_lines:
        raise SupplierSourcingError('RESPONSE_LINES_REQUIRED', '报价至少需要 1 行')

    neg_lines = _load_response_lines(ds, negotiation_id)
    prepared: List[Dict[str, Any]] = []
    for raw in raw_lines:
        if not isinstance(raw, dict):
            raise SupplierSourcingError('RESPONSE_LINE_INVALID', '报价行格式非法')
        line_id = _int_or_none(raw.get('negotiation_line_id'))
        neg_line = neg_lines.get(line_id) if line_id else None
        if not neg_line:
            raise SupplierSourcingError(
                'NEGOTIATION_LINE_NOT_FOUND',
                '报价行 {0} 不属于谈判 {1}'.format(
                    raw.get('negotiation_line_id'), negotiation_id),
                status_code=422)
        if str(neg_line.get('status')) != 'open':
            raise SupplierSourcingError(
                'NEGOTIATION_LINE_CLOSED',
                '谈判行 {0} 已取消，不能报价'.format(neg_line.get('line_no')))
        qty = _number(raw.get('qty'))
        if qty is None or qty <= 0:
            raise SupplierSourcingError(
                'RESPONSE_QTY_INVALID',
                '谈判行 {0} 的报价数量必须大于 0'.format(neg_line.get('line_no')))
        unit_price = _number(raw.get('unit_price'))
        if unit_price is None or unit_price < 0:
            raise SupplierSourcingError(
                'RESPONSE_PRICE_INVALID',
                '谈判行 {0} 的报价单价必须为非负数'.format(neg_line.get('line_no')))
        prepared.append({
            'negotiation_line_id': line_id,
            'qty': qty,
            'unit_price': unit_price,
            'qty_from': _number(raw.get('qty_from')),
            'qty_to': _number(raw.get('qty_to')),
            'uom_id': _int_or_none(raw.get('uom_id')) or neg_line.get('uom_id'),
            'lead_time_days': _int_or_none(raw.get('lead_time_days')),
            'moq': _number(raw.get('moq')),
            'valid_from': raw.get('valid_from') or payload.get('valid_from'),
            'valid_to': raw.get('valid_to') or payload.get('valid_to'),
            'tax_code_id': _int_or_none(raw.get('tax_code_id')),
            'remarks': raw.get('remarks'),
        })

    current_revision = ds.query(
        'SELECT COALESCE(MAX(revision_no), 0) AS revision FROM {0} '
        ' WHERE negotiation_id = ? AND supplier_party_id = ?'.format(RESPONSE_TABLE),
        [negotiation_id, supplier_party_id])
    revision_no = int((current_revision[0].get('revision') if current_revision else 0) or 0) + 1
    response_no = '{0}-S{1}-R{2}'.format(
        negotiation.get('negotiation_no'), supplier_party_id, revision_no)

    with _transaction(ds):
        cursor = ds.execute(
            'INSERT INTO {0} (response_no, negotiation_id, supplier_party_id, '
            ' revision_no, status, submitted_at, currency_id, fx_rate, '
            ' incoterm_code, payment_term_id, valid_from, valid_to, remarks, '
            ' created_by, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'.format(
                RESPONSE_TABLE),
            [response_no, negotiation_id, supplier_party_id, revision_no,
             'submitted', stamp,
             _int_or_none(payload.get('currency_id')) or negotiation.get('currency_id'),
             _number(payload.get('fx_rate')),
             payload.get('incoterm_code'), _int_or_none(payload.get('payment_term_id')),
             payload.get('valid_from'), payload.get('valid_to'),
             payload.get('remarks'), user_id, stamp, stamp])
        response_id = _inserted_id(cursor)

        for line in prepared:
            ds.execute(
                'INSERT INTO {0} (response_id, negotiation_line_id, qty, '
                ' unit_price, qty_from, qty_to, uom_id, lead_time_days, moq, '
                ' valid_from, valid_to, tax_code_id, award_status, awarded_qty, '
                ' remarks, created_by, created_at, updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
                .format(RESPONSE_LINE_TABLE),
                [response_id, line['negotiation_line_id'], line['qty'],
                 line['unit_price'], line['qty_from'], line['qty_to'],
                 line['uom_id'], line['lead_time_days'], line['moq'],
                 line['valid_from'], line['valid_to'], line['tax_code_id'],
                 'none', 0, line['remarks'], user_id, stamp, stamp])

        _write_audit(ds, AUDIT_OBJECT_TYPE, response_id, 'submit',
                     user_id=user_id,
                     extra={'negotiation_id': negotiation_id,
                            'supplier_party_id': supplier_party_id,
                            'response_no': response_no,
                            'revision_no': revision_no,
                            'line_count': len(prepared)}, now=stamp)

    return {'response_id': response_id, 'response_no': response_no,
            'revision_no': revision_no}


def withdraw_response(ds, response_id: Any, *, user_id: Any = None) -> Dict[str, Any]:
    """撤回报价：仅 submitted / shortlisted 可撤回。"""
    rows = ds.query('SELECT * FROM {0} WHERE id = ?'.format(RESPONSE_TABLE),
                    [response_id])
    if not rows:
        raise SupplierSourcingError(
            'RESPONSE_NOT_FOUND', '报价 {0} 不存在'.format(response_id),
            status_code=404)
    response = rows[0]
    status = str(response.get('status'))
    if status not in WITHDRAWABLE_STATUSES:
        raise SupplierSourcingError(
            'RESPONSE_NOT_WITHDRAWABLE',
            '报价 {0} 当前状态 {1} 不允许撤回'.format(
                response.get('response_no'), status),
            status_code=409)

    stamp = _now_text()
    with _transaction(ds):
        try:
            # [P3-2b] 撤回走 CAS（supplier_response.yaml transitions 已声明）
            TransitionService(ds, 'supplier_response', RESPONSE_TABLE,
                              updated_at_column=None).apply(
                'withdraw', response_id, from_state=status, to_state='withdrawn',
                extra_sets={'updated_at': stamp})
        except TransitionConflict as error:
            raise SupplierSourcingError(
                'RESPONSE_NOT_WITHDRAWABLE',
                '报价状态已被并发修改，请刷新后重试', status_code=409) from error
        _write_audit(ds, AUDIT_OBJECT_TYPE, response_id, 'withdraw',
                     user_id=user_id,
                     extra={'negotiation_id': response.get('negotiation_id'),
                            'from_status': status,
                            'response_no': response.get('response_no')},
                     now=stamp)

    updated = ds.query('SELECT * FROM {0} WHERE id = ?'.format(RESPONSE_TABLE),
                       [response_id])
    return updated[0] if updated else response


def effective_responses(ds, negotiation_id: Any, *,
                        now: Any = None) -> List[Dict[str, Any]]:
    """N-24 有效响应列表（复用谈判服务口径，含有效期过滤）。"""
    return _effective_responses(ds, negotiation_id, now=now)


def effective_response_for_supplier(ds, negotiation_id: Any,
                                    supplier_party_id: Any,
                                    *, now: Any = None) -> Optional[Dict[str, Any]]:
    """某供应商在谈判下的有效响应（N-24）；无则返回 None。"""
    supplier_id = _int_or_none(supplier_party_id)
    for response in _effective_responses(ds, negotiation_id, now=now):
        if _int_or_none(response.get('supplier_party_id')) == supplier_id:
            return response
    return None
