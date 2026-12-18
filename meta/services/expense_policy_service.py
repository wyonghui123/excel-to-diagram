# -*- coding: utf-8 -*-
"""费用政策服务（D14 / L1）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §4.1-4.3 / §6.2 / §6.12
职责:
  · 费用类别 / 费用政策 / 政策规则 CRUD 与启停；
  · 政策匹配（scope + 生效期 + 维度过滤）；
  · 生成提交时冻结的 policy_snapshot（规则按优先级排序、只读副本）；
  · action_runtime: expense_policy.activate / expense_policy.retire。
"""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional, Tuple

from meta.services.expense_common import (
    TABLE_CATEGORY,
    TABLE_POLICY,
    TABLE_RULE,
    ExpenseError,
    actor_label,
    audit,
    dumps_json,
    emit_event,
    fail,
    fetch_all,
    fetch_one,
    insert_row,
    parse_json,
    update_row,
)

VALID_GROUP = ('travel', 'lodging', 'meal', 'transport', 'office', 'entertainment', 'other')
VALID_SCOPE = ('global', 'legal_entity', 'org', 'position')
VALID_RULE_TYPE = (
    'limit_per_item', 'limit_per_day', 'limit_per_trip', 'limit_per_month',
    'receipt_required', 'duplicate_check', 'allow_personal_expense',
    'require_request', 'min_advance_age', 'max_amount_total', 'budget_check',
    'invoice_verification', 'cross_scene_check', 'auto_approve',
    'audit_sampling_rate',
)
VALID_SEVERITY = ('warn', 'block', 'short_pay', 'audit')
VALID_LIMIT_UNIT = ('item', 'day', 'trip', 'month', 'total')
VALID_STATUS = ('draft', 'active', 'retired')

_SCOPE_RANK = {'position': 40, 'org': 30, 'legal_entity': 20, 'global': 10}


# ── 费用类别 ──────────────────────────────────────────────────────────────
def get_category(ds, category_id: int) -> Dict[str, Any]:
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_CATEGORY,
                    (int(category_id),), TABLE_CATEGORY)
    if not row:
        fail('expense_validation_error', '费用类别不存在: %s' % category_id, 404)
    return row


def list_categories(ds, status: Optional[str] = None, keyword: Optional[str] = None,
                    include_inactive: bool = False) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM %s WHERE 1=1' % TABLE_CATEGORY
    params: List[Any] = []
    if status:
        sql += ' AND status = ?'
        params.append(status)
    elif not include_inactive:
        sql += " AND status = 'active'"
    if keyword:
        sql += ' AND (code LIKE ? OR name LIKE ?)'
        params.extend(['%' + keyword + '%', '%' + keyword + '%'])
    sql += ' ORDER BY sort_order ASC, id ASC'
    return fetch_all(ds, sql, params, TABLE_CATEGORY)


def create_category(ds, data: Dict[str, Any], actor: Any = None) -> Dict[str, Any]:
    code = str(data.get('code') or '').strip()
    name = str(data.get('name') or '').strip()
    if not code or not name:
        fail('expense_validation_error', 'code/name 必填')
    group = data.get('category_group') or 'other'
    if group not in VALID_GROUP:
        fail('expense_validation_error', 'category_group 非法: %s' % group)
    if fetch_one(ds, 'SELECT id FROM %s WHERE code = ?' % TABLE_CATEGORY,
                 (code,), TABLE_CATEGORY):
        fail('expense_validation_error', '费用类别编码已存在: %s' % code, 409)
    parent_id = data.get('parent_id')
    if parent_id not in (None, ''):
        parent_id = int(parent_id)
        parent = fetch_one(ds, 'SELECT id, parent_id FROM %s WHERE id = ?' % TABLE_CATEGORY,
                           (parent_id,), TABLE_CATEGORY)
        if not parent:
            fail('expense_validation_error', '上级费用类别不存在: %s' % parent_id)
        _check_category_cycle(ds, 0, parent_id)
    payload = {
        'code': code,
        'name': name,
        'category_group': group,
        'parent_id': int(parent_id) if parent_id not in (None, '') else None,
        'receipt_required': 1 if data.get('is_receipt_required', data.get('receipt_required', False)) else 0,
        'allow_personal_expense': 1 if data.get('is_allow_personal_expense', data.get('allow_personal_expense', False)) else 0,
        'is_prepaid': 1 if data.get('is_prepaid', False) else 0,
        'is_mileage': 1 if data.get('is_mileage', False) else 0,
        'is_per_diem': 1 if data.get('is_per_diem', False) else 0,
        'default_account_code': data.get('default_account_code'),
        'status': data.get('status') or 'active',
        'sort_order': int(data.get('sort_order') if data.get('sort_order') is not None else 100),
    }
    if payload['status'] not in ('active', 'inactive'):
        fail('expense_validation_error', 'status 非法')
    category_id = insert_row(ds, TABLE_CATEGORY, payload)
    row = get_category(ds, category_id)
    audit(ds, 'expense_category', category_id, 'create', after=row, actor=actor)
    emit_event(ds, 'expense_category.created', 'expense_category', category_id, row)
    return row


def _check_category_cycle(ds, category_id: int, parent_id: int) -> None:
    seen = set()
    cursor = parent_id
    while cursor:
        if cursor in seen or cursor == category_id:
            fail('expense_validation_error', '费用类别层级存在环')
        seen.add(cursor)
        row = fetch_one(ds, 'SELECT parent_id FROM %s WHERE id = ?' % TABLE_CATEGORY,
                        (cursor,), TABLE_CATEGORY)
        cursor = int(row['parent_id']) if row and row.get('parent_id') else 0


def update_category(ds, category_id: int, data: Dict[str, Any],
                    actor: Any = None) -> Dict[str, Any]:
    before = get_category(ds, category_id)
    allowed = {
        'name': 'name', 'category_group': 'category_group', 'parent_id': 'parent_id',
        'is_receipt_required': 'receipt_required', 'receipt_required': 'receipt_required',
        'is_allow_personal_expense': 'allow_personal_expense',
        'allow_personal_expense': 'allow_personal_expense',
        'is_prepaid': 'is_prepaid', 'is_mileage': 'is_mileage',
        'is_per_diem': 'is_per_diem',
        'default_account_code': 'default_account_code', 'status': 'status',
        'sort_order': 'sort_order',
    }
    updates: Dict[str, Any] = {}
    for src, dst in allowed.items():
        if src in data:
            value = data[src]
            if dst.startswith('is_') or dst in ('receipt_required', 'allow_personal_expense'):
                value = 1 if value else 0
            if dst == 'parent_id':
                if value in (None, ''):
                    value = None
                else:
                    value = int(value)
                    if value == int(category_id):
                        fail('expense_validation_error', '上级类别不能是自身')
                    target = fetch_one(ds, 'SELECT id FROM %s WHERE id = ?' % TABLE_CATEGORY,
                                       (value,), TABLE_CATEGORY)
                    if not target:
                        fail('expense_validation_error', '上级类别不存在: %s' % value)
                    _check_category_cycle(ds, int(category_id), value)
            updates[dst] = value
    if 'status' in updates and updates['status'] not in ('active', 'inactive'):
        fail('expense_validation_error', 'status 非法')
    if 'category_group' in updates and updates['category_group'] not in VALID_GROUP:
        fail('expense_validation_error', 'category_group 非法')
    if 'name' in updates and not str(updates['name']).strip():
        fail('expense_validation_error', 'name 不能为空')
    if updates:
        update_row(ds, TABLE_CATEGORY, category_id, updates)
    after = get_category(ds, category_id)
    audit(ds, 'expense_category', category_id, 'update', before=before, after=after,
          actor=actor)
    return after


def delete_category(ds, category_id: int, actor: Any = None) -> Dict[str, Any]:
    category = get_category(ds, category_id)
    for table, field in ((TABLE_RULE, 'expense_category_id'),
                         ('expense_claim_lines', 'expense_category_id'),
                         (TABLE_CATEGORY, 'parent_id')):
        row = fetch_one(
            ds, 'SELECT id FROM %s WHERE %s = ? LIMIT 1' % (table, field),
            (int(category_id),), table)
        if row:
            fail('expense_category_in_use', '费用类别仍被 %s 引用' % table)
    update_row(ds, TABLE_CATEGORY, category_id,
               {'status': 'inactive'})
    after = get_category(ds, category_id)
    audit(ds, 'expense_category', category_id, 'delete', before=category, after=after,
          actor=actor)
    return after


# ── 费用政策 ──────────────────────────────────────────────────────────────
def get_policy(ds, policy_id: int, with_rules: bool = True) -> Dict[str, Any]:
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_POLICY,
                    (int(policy_id),), TABLE_POLICY)
    if not row:
        fail('expense_policy_not_found', '费用政策不存在: %s' % policy_id, 404)
    if with_rules:
        row['rules'] = list_rules(ds, int(policy_id))
    return row


def list_policies(ds, status: Optional[str] = None, keyword: Optional[str] = None,
                  with_rules: bool = False) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM %s WHERE 1=1' % TABLE_POLICY
    params: List[Any] = []
    if status:
        sql += ' AND status = ?'
        params.append(status)
    if keyword:
        sql += ' AND (code LIKE ? OR name LIKE ?)'
        params.extend(['%' + keyword + '%', '%' + keyword + '%'])
    sql += ' ORDER BY id DESC'
    rows = fetch_all(ds, sql, params, TABLE_POLICY)
    if with_rules:
        for row in rows:
            row['rules'] = list_rules(ds, int(row['id']))
    return rows


def _validate_policy_payload(data: Dict[str, Any], existing: Optional[Dict[str, Any]] = None):
    source = dict(existing or {})
    source.update({k: v for k, v in data.items() if k in (
        'code', 'name', 'scope_type', 'scope_id', 'org_id', 'position_id',
        'currency_id', 'effective_from', 'effective_to', 'is_audit_required',
        'audit_required', 'receipt_threshold_amount', 'description')})
    missing = [key for key in ('code', 'name', 'effective_from')
               if not source.get(key)]
    if missing:
        fail('expense_validation_error', '政策必填字段缺失: %s' % ', '.join(missing))
    scope_type = source.get('scope_type') or 'global'
    if scope_type not in VALID_SCOPE:
        fail('expense_validation_error', 'scope_type 非法: %s' % scope_type)
    scope_id = source.get('scope_id')
    if scope_type != 'global' and scope_id in (None, ''):
        fail('expense_validation_error', 'scope_type=%s 时 scope_id 必填' % scope_type)
    effective_from = str(source['effective_from'])[:10]
    effective_to = source.get('effective_to')
    if effective_to:
        effective_to = str(effective_to)[:10]
        if effective_to < effective_from:
            fail('expense_validation_error', '生效日不能晚于失效日')
    return source


def create_policy(ds, data: Dict[str, Any], actor: Any = None,
                  rules: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    source = _validate_policy_payload(data)
    code = str(source['code']).strip()
    if fetch_one(ds, 'SELECT id FROM %s WHERE code = ?' % TABLE_POLICY,
                 (code,), TABLE_POLICY):
        fail('expense_validation_error', '政策编码已存在: %s' % code, 409)
    scope_type = source.get('scope_type') or 'global'
    payload = {
        'code': code,
        'name': source['name'],
        'scope_type': scope_type,
        'scope_id': int(source['scope_id']) if source.get('scope_id') not in (None, '') else None,
        'org_id': int(source['org_id']) if source.get('org_id') not in (None, '') else None,
        'position_id': int(source['position_id']) if source.get('position_id') not in (None, '') else None,
        'currency_id': int(source['currency_id']) if source.get('currency_id') not in (None, '') else None,
        'effective_from': str(source['effective_from'])[:10],
        'effective_to': str(source['effective_to'])[:10] if source.get('effective_to') else None,
        'status': 'draft',
        'audit_required': 1 if source.get('is_audit_required', source.get('audit_required', False)) else 0,
        'receipt_threshold_amount': source.get('receipt_threshold_amount'),
        'description': source.get('description'),
    }
    policy_id = insert_row(ds, TABLE_POLICY, payload)
    for index, rule in enumerate(rules or [], start=1):
        rule_data = dict(rule)
        rule_data.setdefault('rule_code', 'R%02d' % index)
        create_rule(ds, policy_id, rule_data, actor=actor)
    row = get_policy(ds, policy_id)
    audit(ds, 'expense_policy', policy_id, 'create', after=row, actor=actor)
    emit_event(ds, 'expense_policy.created', 'expense_policy', policy_id, row)
    return row


def update_policy(ds, policy_id: int, data: Dict[str, Any],
                  actor: Any = None) -> Dict[str, Any]:
    before = get_policy(ds, policy_id)
    if before['status'] == 'retired':
        fail('expense_policy_invalid_state', '已停用政策不可修改')
    allowed_fields = (
        'name', 'scope_type', 'scope_id', 'org_id', 'position_id', 'currency_id',
        'effective_from', 'effective_to', 'is_audit_required', 'audit_required',
        'receipt_threshold_amount', 'description', 'code')
    changes = {key: data[key] for key in allowed_fields if key in data}
    if before['status'] == 'active' and any(
            field in changes for field in ('code', 'scope_type', 'scope_id', 'effective_from')):
        fail('expense_policy_invalid_state', '生效中政策仅可修改生效范围之外字段，请先停用')
    source = _validate_policy_payload(changes, before)
    updates: Dict[str, Any] = {}
    for key in allowed_fields:
        if key in changes:
            value = changes[key]
            if key in ('scope_id', 'org_id', 'position_id', 'currency_id'):
                value = int(value) if value not in (None, '') else None
            elif key == 'is_audit_required':
                updates['audit_required'] = 1 if value else 0
                continue
            elif key == 'audit_required':
                updates['audit_required'] = 1 if value else 0
                continue
            elif key in ('effective_from', 'effective_to'):
                value = str(value)[:10] if value else None
            updates[key] = value
    if source.get('scope_type') != 'global' and updates.get('scope_id', source.get('scope_id')) in (None, ''):
        fail('expense_validation_error', 'scope_type=%s 时 scope_id 必填' % source.get('scope_type'))
    if updates:
        update_row(ds, TABLE_POLICY, policy_id, updates)
    after = get_policy(ds, policy_id)
    audit(ds, 'expense_policy', policy_id, 'update', before=before, after=after,
          actor=actor)
    return after


def delete_policy(ds, policy_id: int, actor: Any = None) -> Dict[str, Any]:
    policy = get_policy(ds, policy_id, with_rules=False)
    if policy['status'] != 'draft':
        fail('expense_policy_invalid_state', '仅草稿政策可删除')
    if fetch_one(ds, "SELECT id FROM %s WHERE policy_id = ? "
                     "AND COALESCE(status, 'active') <> 'inactive' LIMIT 1" % TABLE_RULE,
                 (int(policy_id),), TABLE_RULE):
        fail('expense_policy_in_use', '政策下仍有规则，请先删除规则')
    if fetch_one(ds, 'SELECT id FROM expense_claims WHERE policy_id = ? LIMIT 1',
                 (int(policy_id),), 'expense_claims'):
        fail('expense_policy_in_use', '政策已被报销单引用')
    update_row(ds, TABLE_POLICY, policy_id, {'status': 'retired'})
    after = get_policy(ds, policy_id, with_rules=False)
    audit(ds, 'expense_policy', policy_id, 'delete', before=policy, after=after,
          actor=actor)
    return after


def activate_policy(ds, policy_id: int, actor: Any = None) -> Dict[str, Any]:
    policy = get_policy(ds, policy_id)
    if policy['status'] != 'draft':
        fail('expense_policy_invalid_state',
             '状态非法跃迁: %s → active' % policy['status'])
    updates = {'status': 'active'}
    if fetch_one(ds, 'SELECT id FROM expense_claims WHERE status = ? AND policy_id = ?',
                 ('draft', int(policy_id)), 'expense_claims') is None:
        pass
    update_row(ds, TABLE_POLICY, policy_id, updates)
    after = get_policy(ds, policy_id)
    audit(ds, 'expense_policy', policy_id, 'activate', before=policy, after=after,
          actor=actor)
    emit_event(ds, 'expense_policy.activated', 'expense_policy', policy_id, after)
    return after


def retire_policy(ds, policy_id: int, actor: Any = None) -> Dict[str, Any]:
    before = get_policy(ds, policy_id)
    if before['status'] != 'active':
        fail('expense_policy_invalid_state',
             '状态非法跃迁: %s → retired' % before['status'])
    update_row(ds, TABLE_POLICY, policy_id, {'status': 'retired'})
    after = get_policy(ds, policy_id)
    audit(ds, 'expense_policy', policy_id, 'retire', before=before, after=after,
          actor=actor)
    emit_event(ds, 'expense_policy.retired', 'expense_policy', policy_id, after)
    return after


# ── 政策规则 ──────────────────────────────────────────────────────────────
def get_rule(ds, rule_id: int) -> Dict[str, Any]:
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_RULE,
                    (int(rule_id),), TABLE_RULE)
    if not row:
        fail('expense_validation_error', '政策规则不存在: %s' % rule_id, 404)
    return row


def list_rules(ds, policy_id: int) -> List[Dict[str, Any]]:
    return fetch_all(
        ds, 'SELECT * FROM %s WHERE policy_id = ? ORDER BY priority ASC, id ASC'
        % TABLE_RULE, (int(policy_id),), TABLE_RULE)


def _validate_rule(ds, data: Dict[str, Any]) -> Dict[str, Any]:
    rule_type = data.get('rule_type')
    if rule_type not in VALID_RULE_TYPE:
        fail('expense_validation_error', 'rule_type 非法: %s' % rule_type)
    severity = data.get('severity') or 'warn'
    if severity not in VALID_SEVERITY:
        fail('expense_validation_error', 'severity 非法: %s' % severity)
    limit_unit = data.get('limit_unit')
    if limit_unit and limit_unit not in VALID_LIMIT_UNIT:
        fail('expense_validation_error', 'limit_unit 非法: %s' % limit_unit)
    if data.get('expense_category_id') not in (None, ''):
        get_category(ds, int(data['expense_category_id']))
    params_value = data.get('params')
    if params_value is not None and not isinstance(params_value, (dict, str)):
        fail('expense_validation_error', 'params 必须为对象或 JSON 字符串')
    return data


def create_rule(ds, policy_id: int, data: Dict[str, Any],
                actor: Any = None) -> Dict[str, Any]:
    policy = get_policy(ds, policy_id, with_rules=False)
    if policy['status'] == 'retired':
        fail('expense_policy_invalid_state', '已停用政策不可新增规则')
    if not str(data.get('rule_code') or '').strip():
        fail('expense_validation_error', 'rule_code 必填')
    _validate_rule(ds, data)
    rule_code = str(data['rule_code']).strip()
    if fetch_one(ds, 'SELECT id FROM %s WHERE policy_id = ? AND rule_code = ?' % TABLE_RULE,
                 (int(policy_id), rule_code), TABLE_RULE):
        fail('expense_validation_error', '规则编码已存在: %s' % rule_code, 409)
    params_value = data.get('params')
    payload = {
        'policy_id': int(policy_id),
        'rule_code': rule_code,
        'rule_type': data['rule_type'],
        'expense_category_id': int(data['expense_category_id'])
        if data.get('expense_category_id') not in (None, '') else None,
        'limit_amount': float(data['limit_amount'])
        if data.get('limit_amount') not in (None, '') else None,
        'limit_unit': data.get('limit_unit'),
        'currency_id': int(data['currency_id'])
        if data.get('currency_id') not in (None, '') else None,
        'severity': data.get('severity') or 'warn',
        'params': dumps_json(params_value) if isinstance(params_value, (dict, list)) else params_value,
        'priority': int(data.get('priority') if data.get('priority') is not None else 100),
        'status': data.get('status') or 'active',
    }
    if payload['status'] not in ('active', 'inactive'):
        fail('expense_validation_error', 'status 非法')
    rule_id = insert_row(ds, TABLE_RULE, payload)
    row = get_rule(ds, rule_id)
    audit(ds, 'expense_policy_rule', rule_id, 'create', after=row, actor=actor)
    return row


def update_rule(ds, rule_id: int, data: Dict[str, Any],
                actor: Any = None) -> Dict[str, Any]:
    before = get_rule(ds, rule_id)
    policy = get_policy(ds, int(before['policy_id']), with_rules=False)
    if policy['status'] == 'retired':
        fail('expense_policy_invalid_state', '已停用政策规则不可修改')
    merged = dict(before)
    merged.update({k: v for k, v in data.items() if k in (
        'rule_code', 'rule_type', 'expense_category_id', 'limit_amount',
        'limit_unit', 'currency_id', 'severity', 'params', 'priority', 'status')})
    _validate_rule(ds, merged)
    updates: Dict[str, Any] = {}
    for key in ('rule_code', 'rule_type', 'limit_unit', 'severity', 'status'):
        if key in data:
            updates[key] = data[key]
    for key in ('expense_category_id', 'currency_id'):
        if key in data:
            updates[key] = int(data[key]) if data[key] not in (None, '') else None
    if 'limit_amount' in data:
        updates['limit_amount'] = float(data['limit_amount']) if data['limit_amount'] not in (None, '') else None
    if 'priority' in data:
        updates['priority'] = int(data['priority'])
    if 'params' in data:
        value = data['params']
        updates['params'] = dumps_json(value) if isinstance(value, (dict, list)) else value
    if updates:
        update_row(ds, TABLE_RULE, rule_id, updates)
    after = get_rule(ds, rule_id)
    audit(ds, 'expense_policy_rule', rule_id, 'update', before=before, after=after,
          actor=actor)
    return after


def delete_rule(ds, rule_id: int, actor: Any = None) -> Dict[str, Any]:
    before = get_rule(ds, rule_id)
    if fetch_one(ds, 'SELECT id FROM expense_compliance_findings '
                     'WHERE policy_rule_id = ? LIMIT 1', (int(rule_id),),
                 'expense_compliance_findings'):
        fail('expense_policy_rule_in_use', '规则已被合规发现引用')
    update_row(ds, TABLE_RULE, rule_id, {'status': 'inactive'})
    after = get_rule(ds, rule_id)
    audit(ds, 'expense_policy_rule', rule_id, 'delete', before=before, after=after,
          actor=actor)
    return after


# ── 匹配与快照 ────────────────────────────────────────────────────────────
def _employee_row(ds, employee_id: Any) -> Optional[Dict[str, Any]]:
    if employee_id in (None, ''):
        return None
    try:
        return fetch_one(ds, 'SELECT * FROM employees WHERE id = ?',
                         (int(employee_id),))
    except Exception:  # noqa: BLE001
        return None


def _scope_matches(policy: Dict[str, Any], *, org_id: Any, position_id: Any,
                   legal_entity_id: Any = None) -> bool:
    scope_type = policy.get('scope_type') or 'global'
    if scope_type == 'global':
        return True
    if scope_type == 'org':
        if org_id in (None, ''):
            return False
        if policy.get('org_id') not in (None, '') and int(policy['org_id']) == int(org_id):
            return True
        if policy.get('scope_id') not in (None, '') and int(policy['scope_id']) == int(org_id):
            return True
        return False
    if scope_type == 'position':
        if position_id in (None, ''):
            return False
        if policy.get('position_id') not in (None, '') and int(policy['position_id']) == int(position_id):
            return True
        if policy.get('scope_id') not in (None, '') and int(policy['scope_id']) == int(position_id):
            return True
        return False
    if scope_type == 'legal_entity':
        if legal_entity_id in (None, ''):
            return False
        return str(policy.get('scope_id')) == str(legal_entity_id)
    return False


def match_policies(ds, *, employee_id: Any = None, org_id: Any = None,
                   position_id: Any = None, legal_entity_id: Any = None,
                   as_of: Optional[str] = None) -> List[Dict[str, Any]]:
    """按 scope 优先级（position > org > legal_entity > global）+ 生效期匹配。"""
    as_of_date = (as_of or '')[:10]
    if not as_of_date:
        from meta.services.expense_common import today_iso
        as_of_date = today_iso()
    employee = _employee_row(ds, employee_id)
    if org_id in (None, '') and employee:
        org_id = employee.get('org_id')
    if position_id in (None, '') and employee:
        position_id = employee.get('position_id')
    rows = fetch_all(
        ds,
        "SELECT * FROM %s WHERE status = 'active' AND effective_from <= ? "
        "AND (effective_to IS NULL OR effective_to = '' OR effective_to >= ?)" % TABLE_POLICY,
        (as_of_date, as_of_date), TABLE_POLICY)
    matched = [
        row for row in rows
        if _scope_matches(row, org_id=org_id, position_id=position_id,
                          legal_entity_id=legal_entity_id)
    ]
    matched.sort(key=lambda row: (
        -_SCOPE_RANK.get(row.get('scope_type') or 'global', 0),
        -(len(str(row.get('effective_from') or ''))),
        -int(row.get('id') or 0),
    ))
    return matched


_DIMENSION_KEYS = ('grade', 'city_level', 'season', 'project_type',
                   'min_trip_days', 'max_trip_days')


def _dims_match(params: Dict[str, Any], context: Dict[str, Any]) -> bool:
    dims = (params or {}).get('dimensions') if isinstance(params, dict) else None
    if not isinstance(dims, dict) or not dims:
        return True
    for key in ('grade', 'city_level', 'season', 'project_type'):
        expected = dims.get(key)
        if expected in (None, '', []):
            continue
        actual = context.get(key)
        if isinstance(expected, (list, tuple)):
            if str(actual) not in [str(item) for item in expected]:
                return False
        elif str(actual) != str(expected):
            return False
    trip_days = context.get('trip_days')
    if dims.get('min_trip_days') not in (None, '') and trip_days is not None:
        if float(trip_days) < float(dims['min_trip_days']):
            return False
    if dims.get('max_trip_days') not in (None, '') and trip_days is not None:
        if float(trip_days) > float(dims['max_trip_days']):
            return False
    return True


def resolve_rule_context(ds, claim: Dict[str, Any],
                         lines: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    employee = _employee_row(ds, claim.get('requester_employee_id'))
    employee = employee or {}
    context: Dict[str, Any] = {
        'grade': claim.get('grade') or employee.get('job_grade'),
        'city_level': claim.get('city_level') or employee.get('city_level'),
        'season': claim.get('season'),
        'project_type': claim.get('project_type'),
        'employee_id': claim.get('requester_employee_id'),
        'org_id': claim.get('org_id'),
        'requester_employee_id': claim.get('requester_employee_id'),
        'job_grade': employee.get('job_grade'),
        'position_id': employee.get('position_id'),
        'org_id': claim.get('org_id') or employee.get('org_id'),
    }
    if lines:
        dates = sorted(str(line.get('expense_date'))[:10] for line in lines
                       if line.get('expense_date'))
        if dates:
            from datetime import date
            try:
                start = date.fromisoformat(dates[0])
                end = date.fromisoformat(dates[-1])
                context['trip_days'] = (end - start).days + 1
            except Exception:  # noqa: BLE001
                pass
    return context


def _policy_sort_key(policy: Dict[str, Any]):
    return (
        -_SCOPE_RANK.get(policy.get('scope_type') or 'global', 0),
        -int(str(policy.get('effective_from') or '0000').replace('-', '') or 0),
        -int(policy.get('id') or 0),
    )


def build_policy_snapshot(ds, claim: Dict[str, Any],
                          lines: Optional[List[Dict[str, Any]]] = None,
                          *, as_of: Optional[str] = None) -> Tuple[Optional[int], Dict[str, Any]]:
    """生成提交时冻结的政策快照；不改库，由调用方写入 claim.policy_snapshot。"""
    context = resolve_rule_context(ds, claim, lines)
    matched = match_policies(
        ds, employee_id=claim.get('requester_employee_id'),
        org_id=claim.get('org_id'), position_id=context.get('position_id'),
        legal_entity_id=claim.get('legal_entity_id'), as_of=as_of)
    matched_sorted = sorted(matched, key=_policy_sort_key)
    rules_snapshot: List[Dict[str, Any]] = []
    matched_meta: List[Dict[str, Any]] = []
    for policy in matched_sorted:
        matched_meta.append({
            'id': policy.get('id'), 'code': policy.get('code'),
            'name': policy.get('name'), 'scope_type': policy.get('scope_type'),
            'scope_id': policy.get('scope_id'),
            'effective_from': policy.get('effective_from'),
            'effective_to': policy.get('effective_to'),
            'receipt_threshold_amount': policy.get('receipt_threshold_amount'),
            'audit_required': policy.get('audit_required'),
        })
        rules = list_rules(ds, int(policy['id']))
        for rule in rules:
            if rule.get('status') != 'active':
                continue
            params = parse_json(rule.get('params'), {}) or {}
            if not _dims_match(params, context):
                continue
            rules_snapshot.append({
                'id': int(rule['id']),
                'policy_id': int(policy['id']),
                'policy_code': policy.get('code'),
                'rule_code': rule.get('rule_code'),
                'rule_type': rule.get('rule_type'),
                'expense_category_id': rule.get('expense_category_id'),
                'limit_amount': rule.get('limit_amount'),
                'limit_unit': rule.get('limit_unit'),
                'currency_id': rule.get('currency_id'),
                'severity': rule.get('severity'),
                'params': params,
                'priority': rule.get('priority'),
            })
    rules_snapshot.sort(key=lambda item: (
        -_SCOPE_RANK.get(next((p.get('scope_type') for p in matched_meta
                               if p['id'] == item['policy_id']), 'global'), 0),
        int(item.get('priority') or 100),
        int(item.get('id') or 0),
    ))
    primary_id = int(matched_sorted[0]['id']) if matched_sorted else None
    digest = hashlib.sha1(
        dumps_json({'policies': matched_meta, 'rules': rules_snapshot})
        .encode('utf-8')).hexdigest()[:16]
    snapshot = {
        'as_of': (as_of or '')[:10] or None,
        'policy_id': primary_id,
        'matched_policies': matched_meta,
        'rules': rules_snapshot,
        'rule_version': 'expense-policy-snapshot/' + digest,
        'context': {
            'grade': context.get('grade'),
            'city_level': context.get('city_level'),
            'season': context.get('season'),
            'project_type': context.get('project_type'),
            'trip_days': context.get('trip_days'),
        },
        'fx': {},
    }
    return primary_id, snapshot


def policy_requires_audit(ds, policy_id: Optional[int],
                          snapshot: Optional[Dict[str, Any]] = None) -> bool:
    if snapshot:
        for policy in snapshot.get('matched_policies') or []:
            if snapshot.get('policy_id') == policy.get('id') and policy.get('audit_required'):
                return True
    if policy_id in (None, ''):
        return bool(get_param_default_false(ds))
    policy = fetch_one(ds, 'SELECT audit_required FROM %s WHERE id = ?' % TABLE_POLICY,
                       (int(policy_id),), TABLE_POLICY)
    return bool(policy and policy.get('audit_required'))


def get_param_default_false(ds) -> bool:
    from meta.services.expense_common import get_param
    return bool(get_param(ds, 'expense_audit_required', False))


def match_policy_rules(ds, claim: Dict[str, Any]) -> List[Dict[str, Any]]:
    _pid, snapshot = build_policy_snapshot(ds, claim)
    return snapshot.get('rules') or []


# ── action_runtime handlers ───────────────────────────────────────────────
def _handler_ds():
    from meta.core.action_audit import resolve_action_data_source
    return resolve_action_data_source()


def _handler_record_id(params: Dict[str, Any], context: Optional[Dict[str, Any]]) -> int:
    record_id = (params or {}).get('id') or (params or {}).get('record_id')
    if record_id in (None, '') and context:
        record_id = context.get('record_id') or (context.get('record') or {}).get('id')
    if record_id in (None, ''):
        fail('expense_validation_error', '缺少政策 id')
    return int(record_id)


def _handler_actor(context: Optional[Dict[str, Any]]):
    context = context or {}
    return context.get('actor') or context.get('user') or context.get('user_id')


def _handler_response(func):
    def wrapper(params, context=None):
        ds = _handler_ds()
        try:
            with ds.transaction():
                row = func(ds, _handler_record_id(params or {}, context),
                           actor=_handler_actor(context))
            return {'success': True, 'data': row, 'message': '操作成功'}
        except ExpenseError as exc:
            return {'success': False,
                    'error': {'code': exc.code, 'message': exc.message},
                    'message': exc.message}
    wrapper.__name__ = func.__name__
    return wrapper


@_handler_response
def _activate_policy(ds, policy_id, actor=None):
    return activate_policy(ds, policy_id, actor=actor)


@_handler_response
def _retire_policy(ds, policy_id, actor=None):
    return retire_policy(ds, policy_id, actor=actor)


def activate_policy_handler(params, context=None):
    return _activate_policy(params, context)


def retire_policy_handler(params, context=None):
    return _retire_policy(params, context)
