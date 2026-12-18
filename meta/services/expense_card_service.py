# -*- coding: utf-8 -*-
"""公司卡与卡流水服务（D14 / L1）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §4.11-4.12 / §5.4 / §6.13.4
职责:
  · expense_corporate_card CRUD（card_ref 唯一，脱敏卡号）；
  · expense_card_transaction 批量幂等导入（tenant_id + provider + transaction_ref）、
    列表、匹配/认领/忽略/争议/冲正；认领到明细行时保证 matched_line_id 唯一；
  · 与 expense_claim_line.corporate_card_transaction_id 双向同步；
  · action_runtime handlers。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.expense_common import (
    TABLE_CLAIM,
    TABLE_LINE,
    ExpenseError,
    actor_label,
    audit,
    dumps_json,
    emit_event,
    fail,
    fetch_all,
    fetch_one,
    insert_row,
    now_iso,
    parse_json,
    resolve_base_currency_id,
    round_money,
    table_exists,
    update_row,
)

TABLE_CARD = 'expense_corporate_cards'
TABLE_TXN = 'expense_card_transactions'
PROVIDERS = ('amex', 'visa', 'mastercard', 'other')
CARD_STATUSES = ('active', 'suspended', 'closed')
TXN_STATUSES = ('imported', 'matched', 'claimed', 'ignored', 'disputed', 'reversed')
TXN_TRANSITIONS = {
    'match': 'matched',
    'claim': 'claimed',
    'ignore': 'ignored',
    'dispute': 'disputed',
    'reverse': 'reversed',
}


# ── 公司卡 CRUD ───────────────────────────────────────────────────────────
def _find_card(ds, card_id: int) -> Optional[Dict[str, Any]]:
    return fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_CARD,
                     (int(card_id),), TABLE_CARD)


def _require_card(ds, card_id: int) -> Dict[str, Any]:
    row = _find_card(ds, card_id)
    if not row:
        fail('expense_card_not_found', '公司卡不存在: %s' % card_id, 404)
    return row


def get_card(ds, card_id: int) -> Dict[str, Any]:
    return _require_card(ds, card_id)


def list_cards(ds, *, status: Optional[str] = None, provider: Optional[str] = None,
               cardholder_employee_id: Any = None, keyword: Optional[str] = None,
               limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM %s WHERE 1=1' % TABLE_CARD
    params: List[Any] = []
    if status:
        sql += ' AND status = ?'
        params.append(status)
    if provider:
        sql += ' AND provider = ?'
        params.append(provider)
    if cardholder_employee_id not in (None, ''):
        sql += ' AND cardholder_employee_id = ?'
        params.append(int(cardholder_employee_id))
    if keyword:
        sql += ' AND (card_ref LIKE ? OR card_last4 LIKE ?)'
        params.extend(['%' + keyword + '%', '%' + keyword + '%'])
    sql += ' ORDER BY id DESC LIMIT %d OFFSET %d' % (int(limit), int(offset))
    return fetch_all(ds, sql, params, TABLE_CARD)


def create_card(ds, data: Dict[str, Any], actor: Any = None) -> Dict[str, Any]:
    card_ref = str(data.get('card_ref') or '').strip()
    if not card_ref:
        fail('expense_validation_error', 'card_ref 必填')
    if fetch_one(ds, 'SELECT id FROM %s WHERE card_ref = ?' % TABLE_CARD,
                 (card_ref,), TABLE_CARD):
        fail('expense_validation_error', '卡引用已存在: %s' % card_ref, 409)
    provider = data.get('provider') or 'other'
    if provider not in PROVIDERS:
        fail('expense_validation_error', 'provider 非法: %s' % provider)
    status = data.get('status') or 'active'
    if status not in CARD_STATUSES:
        fail('expense_validation_error', '卡状态非法: %s' % status)
    last4 = str(data.get('card_last4') or '').strip() or None
    if last4 and len(last4) > 4:
        fail('expense_validation_error', 'card_last4 最长 4 位')
    payload = {
        'card_ref': card_ref,
        'card_last4': last4,
        'cardholder_employee_id': int(data['cardholder_employee_id'])
        if data.get('cardholder_employee_id') not in (None, '') else None,
        'legal_entity_id': int(data['legal_entity_id'])
        if data.get('legal_entity_id') not in (None, '') else None,
        'provider': provider,
        'currency_id': int(data['currency_id'])
        if data.get('currency_id') not in (None, '') else None,
        'credit_limit': round_money(data['credit_limit'], 4)
        if data.get('credit_limit') not in (None, '') else None,
        'status': status,
        'note': data.get('note'),
    }
    with ds.transaction():
        card_id = insert_row(ds, TABLE_CARD, payload)
        after = get_card(ds, card_id)
        audit(ds, 'expense_corporate_card', card_id, 'create', after=after, actor=actor)
        emit_event(ds, 'expense_corporate_card.created', 'expense_corporate_card',
                   card_id, {'card_ref': card_ref})
    return after


def update_card(ds, card_id: int, data: Dict[str, Any],
                actor: Any = None) -> Dict[str, Any]:
    before = _require_card(ds, card_id)
    updates: Dict[str, Any] = {}
    if 'card_last4' in data:
        last4 = str(data['card_last4'] or '').strip() or None
        if last4 and len(last4) > 4:
            fail('expense_validation_error', 'card_last4 最长 4 位')
        updates['card_last4'] = last4
    for key in ('cardholder_employee_id', 'legal_entity_id', 'currency_id'):
        if key in data:
            updates[key] = int(data[key]) if data[key] not in (None, '') else None
    if 'provider' in data:
        if data['provider'] not in PROVIDERS:
            fail('expense_validation_error', 'provider 非法: %s' % data['provider'])
        updates['provider'] = data['provider']
    if 'credit_limit' in data:
        updates['credit_limit'] = round_money(data['credit_limit'], 4) \
            if data['credit_limit'] not in (None, '') else None
    if 'status' in data:
        if data['status'] not in CARD_STATUSES:
            fail('expense_validation_error', '卡状态非法: %s' % data['status'])
        updates['status'] = data['status']
    if 'note' in data:
        updates['note'] = data['note']
    with ds.transaction():
        if updates:
            update_row(ds, TABLE_CARD, card_id, updates)
        after = get_card(ds, card_id)
        audit(ds, 'expense_corporate_card', card_id, 'update', before=before,
              after=after, actor=actor)
    return after


def delete_card(ds, card_id: int, actor: Any = None) -> Dict[str, Any]:
    before = _require_card(ds, card_id)
    txn_count = fetch_one(
        ds, 'SELECT COUNT(*) AS cnt FROM %s WHERE card_id = ?' % TABLE_TXN,
        (int(card_id),), TABLE_TXN)
    if txn_count and int(txn_count.get('cnt') or 0) > 0:
        fail('expense_card_in_use', '公司卡存在流水，禁止删除')
    with ds.transaction():
        ds.execute('DELETE FROM %s WHERE id = ? AND tenant_id = ?' % TABLE_CARD,
                   (int(card_id), before.get('tenant_id') or 1))
        audit(ds, 'expense_corporate_card', card_id, 'delete', before=before,
              actor=actor)
    return {'id': int(card_id), 'deleted': True}


# ── 卡流水导入 / 查询 ─────────────────────────────────────────────────────
def _find_txn(ds, txn_id: int) -> Optional[Dict[str, Any]]:
    return fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_TXN,
                     (int(txn_id),), TABLE_TXN)


def _require_txn(ds, txn_id: int) -> Dict[str, Any]:
    row = _find_txn(ds, txn_id)
    if not row:
        fail('expense_card_transaction_not_found', '公司卡流水不存在: %s' % txn_id, 404)
    return row


def get_transaction(ds, txn_id: int) -> Dict[str, Any]:
    return _require_txn(ds, txn_id)


def list_transactions(ds, *, status: Optional[str] = None,
                      provider: Optional[str] = None, card_id: Any = None,
                      matched_claim_id: Any = None, keyword: Optional[str] = None,
                      limit: int = 100, offset: int = 0) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM %s WHERE 1=1' % TABLE_TXN
    params: List[Any] = []
    if status:
        sql += ' AND status = ?'
        params.append(status)
    if provider:
        sql += ' AND provider = ?'
        params.append(provider)
    if card_id not in (None, ''):
        sql += ' AND card_id = ?'
        params.append(int(card_id))
    if matched_claim_id not in (None, ''):
        sql += ' AND matched_claim_id = ?'
        params.append(int(matched_claim_id))
    if keyword:
        sql += ' AND (transaction_ref LIKE ? OR merchant_name LIKE ?)'
        params.extend(['%' + keyword + '%', '%' + keyword + '%'])
    sql += ' ORDER BY id DESC LIMIT %d OFFSET %d' % (int(limit), int(offset))
    return fetch_all(ds, sql, params, TABLE_TXN)


def import_transactions(ds, payload: Dict[str, Any],
                        actor: Any = None) -> Dict[str, Any]:
    items = payload.get('items') if isinstance(payload, dict) else payload
    if not isinstance(items, list) or not items:
        fail('expense_validation_error', 'items 必须为非空数组')
    default_provider = payload.get('provider') if isinstance(payload, dict) else None
    imported: List[Dict[str, Any]] = []
    existing: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    with ds.transaction():
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                errors.append({'index': index, 'error': 'item 必须为对象'})
                continue
            provider = item.get('provider') or default_provider or 'other'
            if provider not in PROVIDERS:
                provider = 'other'
            ref = str(item.get('transaction_ref') or '').strip()
            if not ref:
                errors.append({'index': index, 'error': 'transaction_ref 必填'})
                continue
            found = fetch_one(
                ds,
                'SELECT * FROM %s WHERE provider = ? AND transaction_ref = ?' % TABLE_TXN,
                (provider, ref), TABLE_TXN)
            if found:
                existing.append(found)
                continue
            try:
                amount = round_money(float(item.get('original_amount')), 4)
            except (TypeError, ValueError):
                errors.append({'index': index, 'error': 'original_amount 非法'})
                continue
            transaction_date = str(item.get('transaction_date') or '')[:10]
            if not transaction_date:
                errors.append({'index': index, 'error': 'transaction_date 必填'})
                continue
            currency_id = item.get('original_currency_id')
            card_id = item.get('card_id')
            card = None
            if card_id not in (None, ''):
                card = _find_card(ds, int(card_id))
                if not card:
                    errors.append({'index': index, 'error': 'card_id 不存在: %s' % card_id})
                    continue
            if currency_id in (None, '') and card and card.get('currency_id'):
                currency_id = card.get('currency_id')
            if currency_id in (None, ''):
                currency_id = resolve_base_currency_id(ds)
            if currency_id in (None, ''):
                errors.append({'index': index, 'error': 'original_currency_id 缺失'})
                continue
            row = {
                'card_id': int(card_id) if card_id not in (None, '') else None,
                'provider': provider,
                'transaction_ref': ref,
                'transaction_date': transaction_date,
                'posting_date': str(item.get('posting_date') or '')[:10] or None,
                'merchant_name': item.get('merchant_name'),
                'original_amount': amount,
                'original_currency_id': int(currency_id),
                'description': item.get('description'),
                'status': 'imported',
                'receipt_attachment_id': int(item['receipt_attachment_id'])
                if item.get('receipt_attachment_id') not in (None, '') else None,
                'raw_payload': dumps_json(item),
                'imported_at': now_iso(),
            }
            txn_id = insert_row(ds, TABLE_TXN, row)
            after = _require_txn(ds, txn_id)
            imported.append(after)
            audit(ds, 'expense_card_transaction', txn_id, 'import', after=after,
                  actor=actor)
        if imported:
            emit_event(ds, 'expense.card.transaction.imported',
                       'expense_card_transaction', 0,
                       {'count': len(imported), 'existing': len(existing),
                        'errors': len(errors),
                        'transaction_ids': [item['id'] for item in imported]})
    return {
        'imported': len(imported),
        'existing': len(existing),
        'errors': errors,
        'items': imported,
        'duplicates': existing,
    }


def _release_line_card_link(ds, line: Dict[str, Any], actor: Any = None) -> None:
    txn_id = line.get('corporate_card_transaction_id')
    if txn_id in (None, '') or not table_exists(ds, TABLE_TXN):
        return
    txn = _find_txn(ds, int(txn_id))
    if not txn:
        return
    if int(txn.get('matched_line_id') or 0) == int(line['id']) \
            and txn.get('status') == 'claimed':
        from meta.services import expense_state
        expense_state.transition(
            ds, 'expense_card_transaction', TABLE_TXN, txn, 'imported',
            extra={'matched_claim_id': None, 'matched_line_id': None},
            label='公司卡流水', action='unclaim')
        audit(ds, 'expense_card_transaction', int(txn['id']), 'unclaim',
              before=txn, after=_find_txn(ds, int(txn['id'])), actor=actor)


def sync_line_card_transaction(ds, line: Dict[str, Any],
                               actor: Any = None) -> None:
    """报销明细行写入 corporate_card_transaction_id 后的卡流水侧同步。"""
    txn_id = line.get('corporate_card_transaction_id')
    if txn_id in (None, '') or not table_exists(ds, TABLE_TXN):
        return
    txn = _find_txn(ds, int(txn_id))
    if not txn:
        fail('expense_card_transaction_not_found',
             '公司卡流水不存在: %s' % txn_id, 404)
    if txn.get('status') in ('ignored', 'reversed'):
        fail('expense_card_transaction_matched',
             '流水状态 %s 不可认领' % txn.get('status'))
    if txn.get('matched_line_id') not in (None, '') \
            and int(txn.get('matched_line_id')) != int(line['id']):
        fail('expense_card_transaction_matched',
             '流水已被明细行 %s 认领' % txn.get('matched_line_id'))
    other = fetch_one(
        ds,
        'SELECT id FROM %s WHERE corporate_card_transaction_id = ? AND id <> ? '
        "AND COALESCE(line_status, 'active') NOT IN ('rejected', 'returned') LIMIT 1"
        % TABLE_LINE, (int(txn_id), int(line['id'])), TABLE_LINE)
    if other:
        fail('expense_card_transaction_matched',
             '流水已被其他明细行 %s 认领' % other.get('id'))
    if txn.get('status') == 'claimed' \
            and int(txn.get('matched_line_id') or 0) == int(line['id']) \
            and int(txn.get('matched_claim_id') or 0) == int(line.get('claim_id') or 0):
        return
    from meta.services import expense_state
    expense_state.transition(
        ds, 'expense_card_transaction', TABLE_TXN, txn, 'claimed',
        extra={
            'matched_claim_id': int(line.get('claim_id')) if line.get('claim_id') else None,
            'matched_line_id': int(line['id']),
        },
        label='公司卡流水', action='claim')
    audit(ds, 'expense_card_transaction', int(txn_id), 'claim',
          before=txn, after=_find_txn(ds, int(txn_id)), actor=actor)


def claim_transaction(ds, txn_id: int, claim_id: Any, line_id: Any,
                      actor: Any = None) -> Dict[str, Any]:
    txn = _require_txn(ds, txn_id)
    if txn.get('status') in ('ignored', 'reversed'):
        fail('expense_invalid_status_transition',
             '流水状态 %s 不可认领' % txn.get('status'))
    if txn.get('matched_line_id') not in (None, '') \
            and int(txn.get('matched_line_id')) != int(line_id or 0):
        fail('expense_card_transaction_matched',
             '流水已被其他明细行认领: %s' % txn.get('matched_line_id'))
    claim = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_CLAIM,
                      (int(claim_id),), TABLE_CLAIM)
    if not claim:
        fail('expense_claim_not_found', '报销单不存在: %s' % claim_id, 404)
    if claim.get('status') not in ('draft', 'returned'):
        fail('expense_claim_not_editable', '仅草稿/退回状态可修改报销明细')
    line = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_LINE,
                     (int(line_id),), TABLE_LINE)
    if not line or int(line.get('claim_id') or 0) != int(claim_id):
        fail('expense_line_not_found', '明细行不存在或不属于该报销单: %s' % line_id, 404)
    other = fetch_one(
        ds,
        'SELECT id FROM %s WHERE corporate_card_transaction_id = ? AND id <> ? '
        "AND COALESCE(line_status, 'active') NOT IN ('rejected', 'returned') LIMIT 1"
        % TABLE_LINE, (int(txn_id), int(line_id)), TABLE_LINE)
    if other:
        fail('expense_card_transaction_matched',
             '流水已被其他明细行 %s 认领' % other.get('id'))
    with ds.transaction():
        old_txn_id = line.get('corporate_card_transaction_id')
        if old_txn_id not in (None, '') and int(old_txn_id) != int(txn_id):
            _release_line_card_link(ds, line, actor=actor)
        update_row(ds, TABLE_LINE, int(line_id), {
            'funding_source': 'corporate_card',
            'source_type': 'card',
            'corporate_card_transaction_id': int(txn_id),
        })
        from meta.services import expense_state
        expense_state.transition(
            ds, 'expense_card_transaction', TABLE_TXN, txn, 'claimed',
            extra={'matched_claim_id': int(claim_id),
                   'matched_line_id': int(line_id)},
            label='公司卡流水', action='claim')
        audit(ds, 'expense_card_transaction', int(txn_id), 'claim',
              before=txn, after=_find_txn(ds, int(txn_id)), actor=actor)
        from meta.services.expense_service import recalculate_claim_totals
        recalculate_claim_totals(ds, int(claim_id))
        emit_event(ds, 'expense.card.transaction.claimed',
                   'expense_card_transaction', int(txn_id),
                   {'claim_id': int(claim_id), 'line_id': int(line_id)})
    return {
        'transaction': get_transaction(ds, txn_id),
        'claim_id': int(claim_id),
        'line_id': int(line_id),
    }


def match_transaction(ds, txn_id: int, action: str = 'match',
                      claim_id: Any = None, line_id: Any = None,
                      reason: Optional[str] = None,
                      actor: Any = None) -> Dict[str, Any]:
    action_norm = str(action or 'match').strip().lower()
    if action_norm in ('claim', 'link'):
        if claim_id in (None, '') or line_id in (None, ''):
            fail('expense_validation_error', '认领流水需要 claim_id 与 line_id')
        return claim_transaction(ds, txn_id, claim_id, line_id, actor=actor)
    if action_norm not in TXN_TRANSITIONS:
        fail('expense_validation_error', '未知流水动作: %s' % action)
    txn = _require_txn(ds, txn_id)
    target = TXN_TRANSITIONS[action_norm]
    extra: Dict[str, Any] = {}
    if action_norm == 'match':
        if claim_id not in (None, ''):
            extra['matched_claim_id'] = int(claim_id)
        if line_id not in (None, ''):
            extra['matched_line_id'] = int(line_id)
    from meta.services import expense_state
    with ds.transaction():
        if action_norm == 'reverse' and txn.get('status') == 'claimed' \
                and txn.get('matched_line_id') not in (None, ''):
            line = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_LINE,
                             (int(txn['matched_line_id']),), TABLE_LINE)
            if line and int(line.get('corporate_card_transaction_id') or 0) == int(txn_id):
                update_row(ds, TABLE_LINE, int(line['id']), {
                    'corporate_card_transaction_id': None,
                    'funding_source': 'employee_personal',
                })
                if line.get('claim_id'):
                    from meta.services.expense_service import recalculate_claim_totals
                    recalculate_claim_totals(ds, int(line['claim_id']))
        expense_state.transition(
            ds, 'expense_card_transaction', TABLE_TXN, txn, target,
            extra=extra, label='公司卡流水', action=action_norm)
        after = _require_txn(ds, txn_id)
        audit(ds, 'expense_card_transaction', txn_id, action_norm, before=txn,
              after=after, actor=actor, reason=reason)
        emit_event(ds, 'expense.card.transaction.%s' % action_norm,
                   'expense_card_transaction', txn_id,
                   {'action': action_norm, 'reason': reason})
    return after


# ── action_runtime handlers ───────────────────────────────────────────────
from meta.core.action_handler import (
    resolve_actor as _handler_actor,
    run_handler as _run_handler,
)


def import_transactions_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: import_transactions(ds, p, actor=_handler_actor(c)),
        params, context)


def match_transaction_handler(params, context=None):
    def _run(ds, p, c):
        txn_id = p.get('id') or p.get('transaction_id') or p.get('record_id')
        if txn_id in (None, '') and c:
            txn_id = c.get('record_id') or (c.get('record') or {}).get('id')
        if txn_id in (None, ''):
            fail('expense_validation_error', '缺少流水 id')
        return match_transaction(
            ds, int(txn_id), action=p.get('action') or 'match',
            claim_id=p.get('claim_id'), line_id=p.get('line_id'),
            reason=p.get('reason'), actor=_handler_actor(c))
    return _run_handler(_run, params, context)
