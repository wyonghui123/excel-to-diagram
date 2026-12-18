# -*- coding: utf-8 -*-
"""事前申请 / 现金预支 / 预支核销服务（D14 / L1）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §4.4-4.6 / §5.3 / §6.7 / §6.11
职责:
  · expense_request：申请 CRUD、提交（差标/预算前置校验）、审批/拒绝/撤回/关闭/取消；
  · expense_advance：预支 CRUD、提交（申请门禁）、审批/拒绝/支付/取消；
  · expense_advance_application：核销唯一写入口 apply_to_claim / reverse_application，
    核销后同步派生 advance.settled/outstanding 与 claim 汇总、付款指令；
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
    get_param,
    insert_row,
    now_iso,
    parse_json,
    resolve_base_currency_id,
    round_money,
    table_exists,
    today_iso,
    update_row,
)

TABLE_REQUEST = 'expense_requests'
TABLE_ADVANCE = 'expense_advances'
TABLE_APPLICATION = 'expense_advance_applications'
TOLERANCE = 0.01


# ── 通用 helpers ──────────────────────────────────────────────────────────
def _default_type_id(ds, scope_bo: str, code: Optional[str] = None) -> Optional[int]:
    if not table_exists(ds, 'type_definitions'):
        return None
    if code:
        row = fetch_one(
            ds,
            "SELECT id FROM type_definitions WHERE scope_bo = ? AND level = 'header' "
            'AND code = ? ORDER BY id ASC LIMIT 1', (scope_bo, code))
        if row:
            return int(row['id'])
    row = fetch_one(
        ds,
        "SELECT id FROM type_definitions WHERE scope_bo = ? AND level = 'header' "
        'ORDER BY is_default DESC, id ASC LIMIT 1', (scope_bo,))
    return int(row['id']) if row else None


def _fallback_no(ds, table: str, prefix: str) -> str:
    from meta.services.document_number_service import fallback_number
    return fallback_number(ds, table, prefix)


def _create_approval_task(ds, object_type: str, object_id: int,
                          actor: Any = None,
                          policy_snapshot: Optional[Dict[str, Any]] = None,
                          strict: bool = False) -> Optional[str]:
    from meta.services import approval_workflow_service as approval_flow
    return approval_flow.create_approval_task(ds, object_type, object_id,
                                              actor=actor,
                                              policy_snapshot=policy_snapshot,
                                              strict=strict)


def _close_approval_tasks(ds, object_type: str, object_id: int,
                          actor: Any = None, strict: bool = False) -> None:
    from meta.services import approval_workflow_service as approval_flow
    approval_flow.close_open_tasks(ds, object_type, object_id, actor=actor,
                                   strict=strict)


def _sod_check(ds, subject_employee_id: Any, actor: Any) -> None:
    from meta.services.sod_service import assert_separated
    assert_separated(
        ds, subject_employee_id=subject_employee_id, actor=actor,
        rule_code='expense_advance_party_not_approver',
        error_code='expense_sod_violation',
        message='申请人/收款人与审批/审计人不可为同一人',
        enforce_param='expense_sod_enforce', default_enforce=True,
        error_cls=ExpenseError)


def _transition(ds, table: str, row: Dict[str, Any], new_status: str,
                *, extra: Optional[Dict[str, Any]] = None,
                label: str = '单据', action: Optional[str] = None) -> None:
    """统一状态写入：YAML 迁移边裁决 + 乐观锁（PF-01）。"""
    from meta.services import expense_state
    object_type = 'expense_request' if table == TABLE_REQUEST else 'expense_advance'
    expense_state.transition(
        ds, object_type, table, row, new_status, extra=extra,
        label=label, action=action)


# ══════════════════════════════════════════════════════════════════════════
# 事前申请 expense_request
# ══════════════════════════════════════════════════════════════════════════
def _find_request(ds, request_id: int) -> Optional[Dict[str, Any]]:
    return fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_REQUEST,
                     (int(request_id),), TABLE_REQUEST)


def _require_request(ds, request_id: int) -> Dict[str, Any]:
    row = _find_request(ds, request_id)
    if not row:
        fail('expense_request_not_found', '事前申请不存在: %s' % request_id, 404)
    return row


def get_request(ds, request_id: int) -> Dict[str, Any]:
    return _require_request(ds, request_id)


def list_requests(ds, *, requester_employee_id: Any = None, org_id: Any = None,
                  status: Optional[str] = None, keyword: Optional[str] = None,
                  limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM %s WHERE 1=1' % TABLE_REQUEST
    params: List[Any] = []
    if requester_employee_id not in (None, ''):
        sql += ' AND requester_employee_id = ?'
        params.append(int(requester_employee_id))
    if org_id not in (None, ''):
        sql += ' AND org_id = ?'
        params.append(int(org_id))
    if status:
        sql += ' AND status = ?'
        params.append(status)
    if keyword:
        sql += ' AND (request_no LIKE ? OR title LIKE ? OR destination LIKE ?)'
        params.extend(['%' + keyword + '%'] * 3)
    sql += ' ORDER BY id DESC LIMIT %d OFFSET %d' % (int(limit), int(offset))
    return fetch_all(ds, sql, params, TABLE_REQUEST)


def create_request(ds, data: Dict[str, Any], actor: Any = None) -> Dict[str, Any]:
    requester = data.get('requester_employee_id')
    org_id = data.get('org_id')
    if requester in (None, '') or org_id in (None, ''):
        fail('expense_validation_error', 'requester_employee_id / org_id 必填')
    if not str(data.get('title') or '').strip():
        fail('expense_validation_error', 'title 必填')
    currency_id = data.get('currency_id')
    if currency_id in (None, ''):
        currency_id = resolve_base_currency_id(ds)
    if currency_id in (None, ''):
        fail('expense_currency_mismatch', '缺少申请币种且无法解析本位币')
    start_date = str(data.get('start_date') or '')[:10] or None
    end_date = str(data.get('end_date') or '')[:10] or None
    if start_date and end_date and end_date < start_date:
        fail('expense_validation_error', 'end_date 不能早于 start_date')
    try:
        estimated = round_money(float(data.get('estimated_amount') or 0), 4)
    except (TypeError, ValueError):
        fail('expense_validation_error', 'estimated_amount 非法')
    if estimated < 0:
        fail('expense_validation_error', 'estimated_amount 不能小于 0')
    type_id = data.get('document_type_id')
    if type_id in (None, ''):
        type_id = _default_type_id(ds, 'expense_request', 'EXP_REQ_TRAVEL_AUTH') \
            or _default_type_id(ds, 'expense_request')
    else:
        type_id = int(type_id)
    created_at = now_iso()
    fallback = None if data.get('request_no') else _fallback_no(ds, TABLE_REQUEST, 'REQ')
    request_no = data.get('request_no') or allocate_document_number(
        ds, 'expense_request',
        {'request_no': None, 'created_at': created_at}, fallback=fallback)
    if fetch_one(ds, 'SELECT id FROM %s WHERE request_no = ?' % TABLE_REQUEST,
                 (request_no,), TABLE_REQUEST):
        fail('expense_validation_error', '申请单号已存在: %s' % request_no, 409)
    payload = {
        'request_no': request_no,
        'document_type_id': type_id,
        'requester_employee_id': int(requester),
        'org_id': int(org_id),
        'title': str(data.get('title')).strip(),
        'purpose': data.get('purpose'),
        'destination': data.get('destination'),
        'start_date': start_date,
        'end_date': end_date,
        'estimated_amount': estimated,
        'currency_id': int(currency_id),
        'project_id': int(data['project_id']) if data.get('project_id') not in (None, '') else None,
        'cost_owner_org_id': int(data['cost_owner_org_id'])
        if data.get('cost_owner_org_id') not in (None, '') else None,
        'status': 'draft',
        'version': 0,
    }
    with ds.transaction():
        request_id = insert_row(ds, TABLE_REQUEST, payload)
        after = get_request(ds, request_id)
        audit(ds, 'expense_request', request_id, 'create', after=after, actor=actor)
        emit_event(ds, 'expense_request.created', 'expense_request', request_id,
                   {'request_no': request_no})
    return get_request(ds, request_id)


def update_request(ds, request_id: int, data: Dict[str, Any],
                   actor: Any = None) -> Dict[str, Any]:
    before = _require_request(ds, request_id)
    if before['status'] != 'draft':
        fail('expense_invalid_status_transition',
             '仅草稿状态可修改事前申请，当前状态: %s' % before['status'])
    from meta.core.field_write_guard import assert_payload_writable
    assert_payload_writable(ds, 'expense_request', data,
                            state=before.get('status'))
    updates: Dict[str, Any] = {}
    for key in ('title', 'purpose', 'destination', 'purpose', 'project_id',
                'cost_owner_org_id', 'currency_id'):
        if key in data:
            if key in ('project_id', 'cost_owner_org_id', 'currency_id'):
                updates[key] = int(data[key]) if data[key] not in (None, '') else None
            else:
                updates[key] = data[key]
    if 'currency_id' in updates and updates['currency_id'] is None:
        updates.pop('currency_id')
    if 'start_date' in data:
        updates['start_date'] = str(data['start_date'] or '')[:10] or None
    if 'end_date' in data:
        updates['end_date'] = str(data['end_date'] or '')[:10] or None
    if 'estimated_amount' in data:
        try:
            estimated = round_money(float(data['estimated_amount'] or 0), 4)
        except (TypeError, ValueError):
            fail('expense_validation_error', 'estimated_amount 非法')
        if estimated < 0:
            fail('expense_validation_error', 'estimated_amount 不能小于 0')
        updates['estimated_amount'] = estimated
    start = updates.get('start_date', before.get('start_date'))
    end = updates.get('end_date', before.get('end_date'))
    if start and end and str(end)[:10] < str(start)[:10]:
        fail('expense_validation_error', 'end_date 不能早于 start_date')
    with ds.transaction():
        if updates:
            update_row(ds, TABLE_REQUEST, request_id, updates)
        after = get_request(ds, request_id)
        audit(ds, 'expense_request', request_id, 'update', before=before, after=after,
              actor=actor)
    return after


def delete_request(ds, request_id: int, actor: Any = None) -> Dict[str, Any]:
    before = _require_request(ds, request_id)
    if before['status'] != 'draft':
        fail('expense_invalid_status_transition', '仅草稿状态可删除事前申请')
    with ds.transaction():
        _transition(ds, TABLE_REQUEST, before, 'cancelled', 
                    label='事前申请')
        audit(ds, 'expense_request', request_id, 'delete', before=before,
              after=get_request(ds, request_id), actor=actor)
    return {'id': int(request_id), 'status': 'cancelled'}


def _request_policy_violations(ds, request: Dict[str, Any],
                               snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    """差标前置校验：评估 limit_per_trip / max_amount_total 规则。"""
    violations: List[Dict[str, Any]] = []
    amount = float(request.get('estimated_amount') or 0)
    for rule in snapshot.get('rules') or []:
        if rule.get('rule_type') not in ('limit_per_trip', 'max_amount_total'):
            continue
        if rule.get('expense_category_id') not in (None, ''):
            continue
        limit = rule.get('limit_amount')
        if limit in (None, ''):
            continue
        limit_value = float(limit)
        rule_currency = rule.get('currency_id')
        compare = amount
        if rule_currency not in (None, '') \
                and int(rule_currency) != int(request.get('currency_id') or 0):
            from meta.services.expense_common import fx_rate
            rate = fx_rate(ds, request.get('currency_id'), rule_currency,
                           str(request.get('start_date') or today_iso())[:10])
            compare = amount * rate if rate else amount
        if compare > limit_value + TOLERANCE:
            violations.append({
                'rule_id': int(rule.get('id') or 0),
                'policy_id': rule.get('policy_id'),
                'rule_code': rule.get('rule_code'),
                'rule_type': rule.get('rule_type'),
                'severity': rule.get('severity') or 'warn',
                'limit_amount': limit_value,
                'amount': round_money(compare, 4),
                'over_amount': round_money(compare - limit_value, 4),
                'message': '事前申请预估金额 %.2f 超出限额 %.2f（%s）'
                           % (compare, limit_value, rule.get('rule_code')),
            })
    return violations


def submit_request(ds, request_id: int, actor: Any = None) -> Dict[str, Any]:
    request = _require_request(ds, request_id)
    if request['status'] != 'draft':
        fail('expense_invalid_status_transition',
             '状态非法跃迁: %s → submitted' % request['status'])
    from meta.services.expense_policy_service import build_policy_snapshot
    pseudo_claim = {
        'id': 0,
        'requester_employee_id': request['requester_employee_id'],
        'org_id': request['org_id'],
        'currency_id': request['currency_id'],
        'request_id': None,
    }
    policy_id, snapshot = build_policy_snapshot(
        ds, pseudo_claim, [], as_of=today_iso())
    violations = _request_policy_violations(ds, request, snapshot)
    blocking_policy = [item for item in violations if item.get('severity') == 'block']
    if blocking_policy:
        fail('expense_policy_blocked',
             '存在阻断级差标发现，禁止提交（%d 项）' % len(blocking_policy),
             422, data={'findings': blocking_policy})
    from meta.services.expense_budget_service import check_request
    budget_result = check_request(ds, request, rules=snapshot.get('rules') or [])
    if budget_result.get('blocked'):
        blocking = [f for f in budget_result.get('findings') or []
                    if f.get('severity') == 'block']
        fail('expense_budget_exceeded',
             '预算不足，禁止提交申请（%d 项）' % len(blocking), 422,
             data={'findings': blocking})
    check_result = {
        'policy_violations': violations,
        'budget_check': budget_result,
        'checked_at': now_iso(),
    }
    submitted_at = now_iso()
    with ds.transaction():
        _transition(ds, TABLE_REQUEST, request, 'submitted',
                    extra={'submitted_at': submitted_at,
                           'policy_snapshot': dumps_json(snapshot),
                           'check_result': dumps_json(check_result)},
                    label='事前申请', action='submit')
        request = _require_request(ds, request_id)
        from meta.services import approval_workflow_service as approval_flow
        plan = approval_flow.resolve_approval_plan(
            ds, 'expense_request', request, trigger_action='submit')
        if plan.get('required'):
            strict = plan.get('source') == 'platform_policy'
            task_id = _create_approval_task(
                ds, 'expense_request', request_id, actor=actor,
                policy_snapshot=plan.get('policy_snapshot'), strict=strict)
            if strict and not task_id:
                fail('expense_approval_task_failed', '创建审批任务失败')
            extra = {}
            if task_id:
                extra['approval_task_id'] = int(task_id) if str(task_id).isdigit() else None
            _transition(ds, TABLE_REQUEST, request, 'pending_approval',
                        extra=extra, label='事前申请',
                        action='submit_route_to_approval')
        else:
            _transition(ds, TABLE_REQUEST, request, 'approved',
                        extra={'approved_at': now_iso()}, label='事前申请',
                        action='submit_route_no_approval_approved')
        after = get_request(ds, request_id)
        audit(ds, 'expense_request', request_id, 'submit', before=request, after=after,
              actor=actor)
        emit_event(ds, 'expense_request.submitted', 'expense_request', request_id,
                   {'estimated_amount': after.get('estimated_amount'),
                    'policy_id': policy_id})
    return get_request(ds, request_id)


def withdraw_request(ds, request_id: int, reason: Optional[str] = None,
                     actor: Any = None) -> Dict[str, Any]:
    request = _require_request(ds, request_id)
    with ds.transaction():
        _close_approval_tasks(ds, 'expense_request', request_id, actor=actor)
        _transition(ds, TABLE_REQUEST, request, 'withdrawn',  label='事前申请')
        after = get_request(ds, request_id)
        audit(ds, 'expense_request', request_id, 'withdraw', before=request,
              after=after, actor=actor, reason=reason)
        emit_event(ds, 'expense_request.withdrawn', 'expense_request', request_id,
                   {'reason': reason})
    return get_request(ds, request_id)


def approve_request(ds, request_id: int, comment: Optional[str] = None,
                    actor: Any = None) -> Dict[str, Any]:
    request = _require_request(ds, request_id)
    _sod_check(ds, request.get('requester_employee_id'), actor)
    with ds.transaction():
        _close_approval_tasks(ds, 'expense_request', request_id, actor=actor)
        _transition(ds, TABLE_REQUEST, request, 'approved',
                    extra={'approved_at': now_iso()}, label='事前申请',
                    action='approve')
        after = get_request(ds, request_id)
        audit(ds, 'expense_request', request_id, 'approve', before=request,
              after=after, actor=actor, reason=comment)
        emit_event(ds, 'expense_request.approved', 'expense_request', request_id,
                   {'comment': comment})
    return after


def reject_request(ds, request_id: int, reason: Optional[str] = None,
                   actor: Any = None) -> Dict[str, Any]:
    request = _require_request(ds, request_id)
    _sod_check(ds, request.get('requester_employee_id'), actor)
    with ds.transaction():
        _close_approval_tasks(ds, 'expense_request', request_id, actor=actor)
        _transition(ds, TABLE_REQUEST, request, 'rejected', 
                    label='事前申请')
        after = get_request(ds, request_id)
        audit(ds, 'expense_request', request_id, 'reject', before=request,
              after=after, actor=actor, reason=reason)
        emit_event(ds, 'expense_request.rejected', 'expense_request', request_id,
                   {'reason': reason})
    return after


def close_request(ds, request_id: int, actor: Any = None) -> Dict[str, Any]:
    request = _require_request(ds, request_id)
    with ds.transaction():
        _transition(ds, TABLE_REQUEST, request, 'closed',  label='事前申请')
        after = get_request(ds, request_id)
        audit(ds, 'expense_request', request_id, 'close', before=request,
              after=after, actor=actor)
    return after


def cancel_request(ds, request_id: int, reason: Optional[str] = None,
                   actor: Any = None) -> Dict[str, Any]:
    request = _require_request(ds, request_id)
    with ds.transaction():
        _close_approval_tasks(ds, 'expense_request', request_id, actor=actor)
        _transition(ds, TABLE_REQUEST, request, 'cancelled',  label='事前申请')
        after = get_request(ds, request_id)
        audit(ds, 'expense_request', request_id, 'cancel', before=request,
              after=after, actor=actor, reason=reason)
    return after


def require_approved_request(ds, request_id: Any, employee_id: Any = None) -> Optional[Dict[str, Any]]:
    """返回已批准且归属一致的事前申请；不满足返回 None。"""
    if request_id in (None, ''):
        return None
    row = _find_request(ds, int(request_id))
    if not row or row.get('status') != 'approved':
        return None
    if employee_id not in (None, '') \
            and int(row.get('requester_employee_id') or 0) != int(employee_id):
        return None
    return row


# ══════════════════════════════════════════════════════════════════════════
# 现金预支 expense_advance
# ══════════════════════════════════════════════════════════════════════════
def _find_advance(ds, advance_id: int) -> Optional[Dict[str, Any]]:
    return fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_ADVANCE,
                     (int(advance_id),), TABLE_ADVANCE)


def _require_advance(ds, advance_id: int) -> Dict[str, Any]:
    row = _find_advance(ds, advance_id)
    if not row:
        fail('expense_advance_not_found', '现金预支不存在: %s' % advance_id, 404)
    return row


def get_advance(ds, advance_id: int, with_applications: bool = True) -> Dict[str, Any]:
    row = _require_advance(ds, advance_id)
    if with_applications:
        row['applications'] = list_applications(ds, advance_id=advance_id)
    return row


def list_advances(ds, *, employee_id: Any = None, org_id: Any = None,
                  status: Optional[str] = None, keyword: Optional[str] = None,
                  limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM %s WHERE 1=1' % TABLE_ADVANCE
    params: List[Any] = []
    if employee_id not in (None, ''):
        sql += ' AND employee_id = ?'
        params.append(int(employee_id))
    if org_id not in (None, ''):
        sql += ' AND org_id = ?'
        params.append(int(org_id))
    if status:
        sql += ' AND status = ?'
        params.append(status)
    if keyword:
        sql += ' AND (advance_no LIKE ? OR purpose LIKE ?)'
        params.extend(['%' + keyword + '%', '%' + keyword + '%'])
    sql += ' ORDER BY id DESC LIMIT %d OFFSET %d' % (int(limit), int(offset))
    return fetch_all(ds, sql, params, TABLE_ADVANCE)


def create_advance(ds, data: Dict[str, Any], actor: Any = None) -> Dict[str, Any]:
    employee_id = data.get('employee_id')
    org_id = data.get('org_id')
    if employee_id in (None, '') or org_id in (None, ''):
        fail('expense_validation_error', 'employee_id / org_id 必填')
    try:
        amount = round_money(float(data.get('amount') or 0), 4)
    except (TypeError, ValueError):
        fail('expense_validation_error', 'amount 非法')
    if amount <= 0:
        fail('expense_validation_error', '预支金额必须大于 0')
    currency_id = data.get('currency_id')
    if currency_id in (None, ''):
        currency_id = resolve_base_currency_id(ds)
    if currency_id in (None, ''):
        fail('expense_currency_mismatch', '缺少预支币种且无法解析本位币')
    request_id = data.get('request_id')
    if request_id not in (None, ''):
        request = _find_request(ds, int(request_id))
        if not request:
            fail('expense_request_not_found', '关联事前申请不存在: %s' % request_id, 404)
        if int(request.get('requester_employee_id') or 0) != int(employee_id):
            fail('expense_validation_error', '关联申请与预支员工不一致')
    type_id = data.get('document_type_id')
    if type_id in (None, ''):
        type_id = _default_type_id(ds, 'expense_advance', 'EXP_ADV_STD') \
            or _default_type_id(ds, 'expense_advance')
    else:
        type_id = int(type_id)
    created_at = now_iso()
    fallback = None if data.get('advance_no') else _fallback_no(ds, TABLE_ADVANCE, 'ADV')
    advance_no = data.get('advance_no') or allocate_document_number(
        ds, 'expense_advance',
        {'advance_no': None, 'created_at': created_at}, fallback=fallback)
    if fetch_one(ds, 'SELECT id FROM %s WHERE advance_no = ?' % TABLE_ADVANCE,
                 (advance_no,), TABLE_ADVANCE):
        fail('expense_validation_error', '预支单号已存在: %s' % advance_no, 409)
    payload = {
        'advance_no': advance_no,
        'document_type_id': type_id,
        'employee_id': int(employee_id),
        'request_id': int(request_id) if request_id not in (None, '') else None,
        'org_id': int(org_id),
        'amount': amount,
        'currency_id': int(currency_id),
        'purpose': data.get('purpose'),
        'expected_settlement_date': str(data.get('expected_settlement_date') or '')[:10] or None,
        'status': 'draft',
        'settled_amount': 0,
        'outstanding_amount': amount,
        'version': 0,
    }
    with ds.transaction():
        advance_id = insert_row(ds, TABLE_ADVANCE, payload)
        after = get_advance(ds, advance_id)
        audit(ds, 'expense_advance', advance_id, 'create', after=after, actor=actor)
        emit_event(ds, 'expense_advance.created', 'expense_advance', advance_id,
                   {'advance_no': advance_no, 'amount': amount})
    return get_advance(ds, advance_id)


def update_advance(ds, advance_id: int, data: Dict[str, Any],
                   actor: Any = None) -> Dict[str, Any]:
    before = _require_advance(ds, advance_id)
    if before['status'] != 'draft':
        fail('expense_invalid_status_transition',
             '仅草稿状态可修改预支，当前状态: %s' % before['status'])
    from meta.core.field_write_guard import assert_payload_writable
    assert_payload_writable(ds, 'expense_advance', data,
                            state=before.get('status'))
    updates: Dict[str, Any] = {}
    if 'purpose' in data:
        updates['purpose'] = data['purpose']
    if 'expected_settlement_date' in data:
        updates['expected_settlement_date'] = \
            str(data['expected_settlement_date'] or '')[:10] or None
    if 'request_id' in data:
        request_id = data['request_id']
        if request_id not in (None, ''):
            request = _find_request(ds, int(request_id))
            if not request:
                fail('expense_request_not_found', '关联事前申请不存在: %s' % request_id, 404)
        updates['request_id'] = int(request_id) if request_id not in (None, '') else None
    if 'amount' in data:
        try:
            amount = round_money(float(data['amount'] or 0), 4)
        except (TypeError, ValueError):
            fail('expense_validation_error', 'amount 非法')
        if amount <= 0:
            fail('expense_validation_error', '预支金额必须大于 0')
        updates['amount'] = amount
        updates['outstanding_amount'] = amount
    with ds.transaction():
        if updates:
            update_row(ds, TABLE_ADVANCE, advance_id, updates)
        after = get_advance(ds, advance_id)
        audit(ds, 'expense_advance', advance_id, 'update', before=before, after=after,
              actor=actor)
    return after


def delete_advance(ds, advance_id: int, actor: Any = None) -> Dict[str, Any]:
    before = _require_advance(ds, advance_id)
    if before['status'] != 'draft':
        fail('expense_invalid_status_transition', '仅草稿状态可删除预支')
    with ds.transaction():
        _transition(ds, TABLE_ADVANCE, before, 'cancelled', 
                    label='预支')
        audit(ds, 'expense_advance', advance_id, 'delete', before=before,
              after=get_advance(ds, advance_id), actor=actor)
    return {'id': int(advance_id), 'status': 'cancelled'}


def submit_advance(ds, advance_id: int, actor: Any = None) -> Dict[str, Any]:
    advance = _require_advance(ds, advance_id)
    if advance['status'] != 'draft':
        fail('expense_invalid_status_transition',
             '状态非法跃迁: %s → submitted' % advance['status'])
    if advance.get('request_id') not in (None, ''):
        request = require_approved_request(
            ds, advance['request_id'], employee_id=advance['employee_id'])
        if not request:
            fail('expense_policy_blocked',
                 '预支关联的事前申请未批准（request_id=%s）' % advance['request_id'])
    from meta.services.expense_policy_service import build_policy_snapshot
    pseudo_claim = {
        'id': 0,
        'requester_employee_id': advance['employee_id'],
        'org_id': advance['org_id'],
        'currency_id': advance['currency_id'],
    }
    policy_id, snapshot = build_policy_snapshot(
        ds, pseudo_claim, [], as_of=today_iso())
    require_rules = [r for r in snapshot.get('rules') or []
                     if r.get('rule_type') == 'require_request'
                     and r.get('severity') == 'block']
    if require_rules and not advance.get('request_id'):
        fail('expense_policy_blocked', '政策要求预支必须关联已批准的事前申请')
    with ds.transaction():
        _transition(ds, TABLE_ADVANCE, advance, 'submitted',  label='预支')
        current = _require_advance(ds, advance_id)
        from meta.services import approval_workflow_service as approval_flow
        plan = approval_flow.resolve_approval_plan(
            ds, 'expense_advance', current, trigger_action='submit')
        if plan.get('required'):
            strict = plan.get('source') == 'platform_policy'
            task_id = _create_approval_task(
                ds, 'expense_advance', advance_id, actor=actor,
                policy_snapshot=plan.get('policy_snapshot'), strict=strict)
            if strict and not task_id:
                fail('expense_approval_task_failed', '创建审批任务失败')
            extra = {}
            if task_id:
                extra['approval_task_id'] = int(task_id) if str(task_id).isdigit() else None
            _transition(ds, TABLE_ADVANCE, current, 'pending_approval',
                        extra=extra, label='预支',
                        action='submit_route_to_approval')
        else:
            _transition(ds, TABLE_ADVANCE, current, 'approved',
                        label='预支', action='submit_route_no_approval_approved')
        after = get_advance(ds, advance_id)
        after['policy_id'] = policy_id
        audit(ds, 'expense_advance', advance_id, 'submit', before=advance,
              after=after, actor=actor)
        emit_event(ds, 'expense_advance.submitted', 'expense_advance', advance_id,
                   {'amount': after.get('amount')})
    return get_advance(ds, advance_id)


def approve_advance(ds, advance_id: int, comment: Optional[str] = None,
                    actor: Any = None) -> Dict[str, Any]:
    advance = _require_advance(ds, advance_id)
    _sod_check(ds, advance.get('employee_id'), actor)
    with ds.transaction():
        _close_approval_tasks(ds, 'expense_advance', advance_id, actor=actor)
        _transition(ds, TABLE_ADVANCE, advance, 'approved', 
                    label='预支')
        after = get_advance(ds, advance_id)
        audit(ds, 'expense_advance', advance_id, 'approve', before=advance,
              after=after, actor=actor, reason=comment)
        emit_event(ds, 'expense_advance.approved', 'expense_advance', advance_id,
                   {'comment': comment})
    return after


def reject_advance(ds, advance_id: int, reason: Optional[str] = None,
                   actor: Any = None) -> Dict[str, Any]:
    advance = _require_advance(ds, advance_id)
    _sod_check(ds, advance.get('employee_id'), actor)
    with ds.transaction():
        _close_approval_tasks(ds, 'expense_advance', advance_id, actor=actor)
        _transition(ds, TABLE_ADVANCE, advance, 'rejected', 
                    label='预支')
        after = get_advance(ds, advance_id)
        audit(ds, 'expense_advance', advance_id, 'reject', before=advance,
              after=after, actor=actor, reason=reason)
        emit_event(ds, 'expense_advance.rejected', 'expense_advance', advance_id,
                   {'reason': reason})
    return after


def pay_advance(ds, advance_id: int, payment_reference: Optional[str] = None,
                actor: Any = None) -> Dict[str, Any]:
    advance = _require_advance(ds, advance_id)
    if advance['status'] == 'paid':
        return get_advance(ds, advance_id)
    if advance['status'] != 'approved':
        fail('expense_invalid_status_transition',
             '仅已批准预支可标记支付，当前状态: %s' % advance['status'])
    with ds.transaction():
        _transition(ds, TABLE_ADVANCE, advance, 'paid',
                    extra={'paid_at': now_iso(), 'outstanding_amount':
                           round_money(advance.get('amount') or 0, 4)},
                    label='预支', action='pay')
        after = get_advance(ds, advance_id)
        audit(ds, 'expense_advance', advance_id, 'pay', before=advance,
              after=after, actor=actor, reason=payment_reference)
        emit_event(ds, 'expense.advance.paid', 'expense_advance', advance_id,
                   {'advance_id': int(advance_id),
                    'employee_id': after.get('employee_id'),
                    'amount': after.get('amount'),
                    'payment_reference': payment_reference})
    return after


def cancel_advance(ds, advance_id: int, reason: Optional[str] = None,
                   actor: Any = None) -> Dict[str, Any]:
    advance = _require_advance(ds, advance_id)
    with ds.transaction():
        _close_approval_tasks(ds, 'expense_advance', advance_id, actor=actor)
        _transition(ds, TABLE_ADVANCE, advance, 'cancelled',  label='预支')
        after = get_advance(ds, advance_id)
        audit(ds, 'expense_advance', advance_id, 'cancel', before=advance,
              after=after, actor=actor, reason=reason)
    return after


# ══════════════════════════════════════════════════════════════════════════
# 预支核销 expense_advance_application
# ══════════════════════════════════════════════════════════════════════════
def _require_claim(ds, claim_id: int) -> Dict[str, Any]:
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_CLAIM,
                    (int(claim_id),), TABLE_CLAIM)
    if not row:
        fail('expense_claim_not_found', '报销单不存在: %s' % claim_id, 404)
    return row


def _applications(ds, *, advance_id: Any = None, claim_id: Any = None,
                  active_only: bool = False) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM %s WHERE 1=1' % TABLE_APPLICATION
    params: List[Any] = []
    if advance_id not in (None, ''):
        sql += ' AND advance_id = ?'
        params.append(int(advance_id))
    if claim_id not in (None, ''):
        sql += ' AND claim_id = ?'
        params.append(int(claim_id))
    if active_only:
        sql += " AND status NOT IN ('reversed', 'cancelled')"
    sql += ' ORDER BY id ASC'
    return fetch_all(ds, sql, params, TABLE_APPLICATION)


def list_applications(ds, *, advance_id: Any = None,
                      claim_id: Any = None) -> List[Dict[str, Any]]:
    return _applications(ds, advance_id=advance_id, claim_id=claim_id)


def recalculate_advance(ds, advance_id: int) -> Dict[str, Any]:
    """从有效核销记录派生 settled_amount / outstanding_amount 与核销状态。"""
    advance = _require_advance(ds, advance_id)
    rows = _applications(ds, advance_id=advance_id, active_only=True)
    settled = round_money(sum(float(row.get('applied_amount') or 0) for row in rows), 4)
    amount = round_money(advance.get('amount') or 0, 4)
    outstanding = round_money(max(0.0, amount - settled), 4)
    updates: Dict[str, Any] = {
        'settled_amount': settled,
        'outstanding_amount': outstanding,
    }
    current_status = advance.get('status')
    if current_status in ('paid', 'partially_settled', 'settled'):
        if outstanding <= 0.005 and amount > 0:
            new_status = 'settled'
        elif settled > 0.005:
            new_status = 'partially_settled'
        else:
            new_status = 'paid'
        if new_status != current_status:
            from meta.services import expense_state
            expense_state.transition(
                ds, 'expense_advance', TABLE_ADVANCE, advance, new_status,
                extra={'settled_amount': settled,
                       'outstanding_amount': outstanding},
                label='预支', action=(
                    'settle_full' if new_status == 'settled'
                    else ('settle_partially' if current_status == 'paid'
                          else ('reverse_settlement_to_partial' if current_status == 'settled'
                                else 'reverse_settlement_to_paid'))))
            updates = None
    if updates is not None:
        update_row(ds, TABLE_ADVANCE, advance_id, updates)
    after = _require_advance(ds, advance_id)
    if current_status != after.get('status'):
        emit_event(ds, 'expense.advance.settled' if after.get('status') == 'settled'
                   else 'expense.advance.partially_settled',
                   'expense_advance', advance_id,
                   {'advance_id': int(advance_id),
                    'settled_amount': settled,
                    'outstanding_amount': outstanding},
                   dedupe_suffix=after.get('status'))
    return after


def apply_to_claim(ds, advance_id: int, claim_id: int, amount: Any,
                   note: Optional[str] = None, actor: Any = None) -> Dict[str, Any]:
    """预支核销唯一写入口：校验余额/净应付/币种后写 application 并派生重算。"""
    try:
        apply_amount = round_money(float(amount), 4)
    except (TypeError, ValueError):
        fail('expense_validation_error', '核销金额非法')
    if apply_amount <= 0:
        fail('expense_validation_error', '核销金额必须大于 0')
    advance = _require_advance(ds, advance_id)
    claim = _require_claim(ds, claim_id)
    if advance.get('status') not in ('paid', 'partially_settled'):
        fail('expense_invalid_status_transition',
             '仅已支付/部分核销的预支可核销，当前状态: %s' % advance.get('status'))
    if str(advance.get('currency_id')) != str(claim.get('currency_id')):
        fail('expense_advance_currency_mismatch',
             '预支币种与报销单币种不一致，暂不支持跨币种核销')
    if claim.get('status') not in ('pending_approval', 'audit_pending', 'approved',
                                   'ready_for_payment'):
        fail('expense_invalid_status_transition',
             '当前报销单状态不可核销预支: %s' % claim.get('status'))
    existing_pair = fetch_one(
        ds,
        'SELECT * FROM %s WHERE advance_id = ? AND claim_id = ?' % TABLE_APPLICATION,
        (int(advance_id), int(claim_id)), TABLE_APPLICATION)
    other_adv_applied = round_money(sum(
        float(row.get('applied_amount') or 0)
        for row in _applications(ds, advance_id=advance_id, active_only=True)
        if int(row.get('claim_id') or 0) != int(claim_id)
        or (existing_pair and int(row['id']) != int(existing_pair['id']))), 4)
    if apply_amount > round_money(float(advance['amount']) - other_adv_applied, 4) + TOLERANCE:
        fail('expense_advance_insufficient',
             '预支未核销余额不足：可用 %.4f，申请核销 %.4f'
             % (round_money(float(advance['amount']) - other_adv_applied, 4), apply_amount))
    from meta.services.expense_projection_service import recalculate_claim_totals
    recalced = recalculate_claim_totals(ds, claim_id)
    employee_payable = round_money(float(recalced.get('employee_payable_amount') or 0), 4)
    other_claim_applied = round_money(sum(
        float(row.get('applied_amount') or 0)
        for row in _applications(ds, claim_id=claim_id, active_only=True)
        if not (existing_pair and int(row['id']) == int(existing_pair['id']))), 4)
    if apply_amount > round_money(employee_payable - other_claim_applied, 4) + TOLERANCE:
        fail('expense_advance_over_applied',
             '核销金额 %.4f 超过报销单员工应付余额 %.4f'
             % (apply_amount, round_money(employee_payable - other_claim_applied, 4)))
    with ds.transaction():
        if existing_pair:
            if existing_pair.get('status') == 'applied' \
                    and abs(float(existing_pair.get('applied_amount') or 0) - apply_amount) <= TOLERANCE:
                application_id = int(existing_pair['id'])
            else:
                update_row(ds, TABLE_APPLICATION, int(existing_pair['id']), {
                    'applied_amount': apply_amount,
                    'status': 'applied',
                    'applied_at': now_iso(),
                    'note': note if note is not None else existing_pair.get('note'),
                    'currency_id': int(advance['currency_id']),
                })
                application_id = int(existing_pair['id'])
        else:
            application_id = insert_row(ds, TABLE_APPLICATION, {
                'advance_id': int(advance_id),
                'claim_id': int(claim_id),
                'applied_amount': apply_amount,
                'currency_id': int(advance['currency_id']),
                'status': 'applied',
                'applied_at': now_iso(),
                'note': note,
            })
        recalculate_advance(ds, advance_id)
        recalculate_claim_totals(ds, claim_id)
        current_claim = _require_claim(ds, claim_id)
        if current_claim.get('status') in ('approved', 'ready_for_payment'):
            from meta.services.expense_payment_service import resync_claim_payments
            resync_claim_payments(ds, claim_id, actor=actor)
        application = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_APPLICATION,
                                (application_id,), TABLE_APPLICATION)
        audit(ds, 'expense_advance_application', application_id, 'apply',
              after=application, actor=actor,
              reason='advance=%s claim=%s' % (advance_id, claim_id))
        emit_event(ds, 'expense_advance.applied', 'expense_advance_application',
                   application_id,
                   {'advance_id': int(advance_id), 'claim_id': int(claim_id),
                    'amount': apply_amount})
    return {
        'application': application,
        'advance': get_advance(ds, advance_id),
        'claim': recalculate_claim_totals(ds, claim_id),
    }


def reverse_application(ds, application_id: int, reason: Optional[str] = None,
                        actor: Any = None) -> Dict[str, Any]:
    application = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_APPLICATION,
                            (int(application_id),), TABLE_APPLICATION)
    if not application:
        fail('expense_advance_application_not_found',
             '预支核销记录不存在: %s' % application_id, 404)
    if application.get('status') != 'applied':
        fail('expense_invalid_status_transition',
             '仅有效核销记录可冲销，当前状态: %s' % application.get('status'))
    from meta.services.expense_projection_service import recalculate_claim_totals
    with ds.transaction():
        update_row(ds, TABLE_APPLICATION, application_id, {
            'status': 'reversed',
            'note': reason or application.get('note'),
        })
        recalculate_advance(ds, int(application['advance_id']))
        recalculate_claim_totals(ds, int(application['claim_id']))
        claim = _require_claim(ds, int(application['claim_id']))
        if claim.get('status') in ('approved', 'ready_for_payment'):
            from meta.services.expense_payment_service import resync_claim_payments
            resync_claim_payments(ds, int(application['claim_id']), actor=actor)
        audit(ds, 'expense_advance_application', application_id, 'reverse',
              before=application,
              after=fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_APPLICATION,
                              (application_id,), TABLE_APPLICATION),
              actor=actor, reason=reason)
        emit_event(ds, 'expense_advance.application_reversed',
                   'expense_advance_application', application_id,
                   {'advance_id': application['advance_id'],
                    'claim_id': application['claim_id']})
    return {
        'application': fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_APPLICATION,
                                 (application_id,), TABLE_APPLICATION),
        'advance': get_advance(ds, int(application['advance_id'])),
        'claim': recalculate_claim_totals(ds, int(application['claim_id'])),
    }


# ── action_runtime handlers ───────────────────────────────────────────────
from meta.core.action_handler import (
    resolve_actor as _handler_actor,
    run_handler as _run_handler,
)


def _handler_id(params: Dict[str, Any], context: Optional[Dict[str, Any]]) -> Optional[int]:
    params = params or {}
    value = params.get('id') or params.get('record_id')
    if value in (None, '') and context:
        value = context.get('record_id') or (context.get('record') or {}).get('id')
    return int(value) if value not in (None, '') else None


def submit_request_handler(params, context=None):
    def _run(ds, p, c):
        with ds.transaction():
            return submit_request(ds, _handler_id(p, c), actor=_handler_actor(c))
    return _run_handler(_run, params, context)


def withdraw_request_handler(params, context=None):
    def _run(ds, p, c):
        with ds.transaction():
            return withdraw_request(ds, _handler_id(p, c), reason=p.get('reason'),
                                    actor=_handler_actor(c))
    return _run_handler(_run, params, context)


def approve_request_handler(params, context=None):
    def _run(ds, p, c):
        with ds.transaction():
            return approve_request(ds, _handler_id(p, c), comment=p.get('comment'),
                                   actor=_handler_actor(c))
    return _run_handler(_run, params, context)


def reject_request_handler(params, context=None):
    def _run(ds, p, c):
        with ds.transaction():
            return reject_request(ds, _handler_id(p, c), reason=p.get('reason'),
                                  actor=_handler_actor(c))
    return _run_handler(_run, params, context)


def submit_advance_handler(params, context=None):
    def _run(ds, p, c):
        with ds.transaction():
            return submit_advance(ds, _handler_id(p, c), actor=_handler_actor(c))
    return _run_handler(_run, params, context)


def approve_advance_handler(params, context=None):
    def _run(ds, p, c):
        with ds.transaction():
            return approve_advance(ds, _handler_id(p, c), comment=p.get('comment'),
                                   actor=_handler_actor(c))
    return _run_handler(_run, params, context)


def reject_advance_handler(params, context=None):
    def _run(ds, p, c):
        with ds.transaction():
            return reject_advance(ds, _handler_id(p, c), reason=p.get('reason'),
                                  actor=_handler_actor(c))
    return _run_handler(_run, params, context)


def pay_advance_handler(params, context=None):
    def _run(ds, p, c):
        with ds.transaction():
            return pay_advance(ds, _handler_id(p, c),
                               payment_reference=p.get('payment_reference'),
                               actor=_handler_actor(c))
    return _run_handler(_run, params, context)
