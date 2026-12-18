# -*- coding: utf-8 -*-
"""费用预算服务（D14 / L1）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §4.14 / §6.11
口径:
  · expense_budgets 只存预算定义，不存 used/reserved/available 列；
  · 用量只由 compute_usage 动态聚合（已用=期间内匹配范围有效行 approved_amount；
    占用=期间内匹配范围 pending_approval/approved 事前申请 estimated_amount，
    EXP_REQ_ADVANCE 不计入占用避免双计）；
  · check_claim / check_request 为预算校验唯一计算入口；
  · 多条预算均需校验，严格结果（超限/更高严重度）决定 finding。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.expense_common import (
    TABLE_CLAIM,
    TABLE_LINE,
    actor_label,
    audit,
    emit_event,
    fail,
    fetch_all,
    fetch_one,
    fx_rate,
    get_param,
    insert_row,
    now_iso,
    round_money,
    table_exists,
    today_iso,
    update_row,
)

TABLE_BUDGET = 'expense_budgets'
TABLE_REQUEST = 'expense_requests'
USED_CLAIM_STATUSES = ('approved', 'ready_for_payment', 'paid', 'closed')
RESERVED_REQUEST_STATUSES = ('pending_approval', 'approved')
RESERVED_REQUEST_TYPES = ('EXP_REQ_TRAVEL_AUTH', 'EXP_REQ_GENERAL')
TOLERANCE = 0.01


# ── CRUD ──────────────────────────────────────────────────────────────────
def _find_budget(ds, budget_id: int) -> Optional[Dict[str, Any]]:
    return fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_BUDGET,
                     (int(budget_id),), TABLE_BUDGET)


def _require_budget(ds, budget_id: int) -> Dict[str, Any]:
    row = _find_budget(ds, budget_id)
    if not row:
        fail('expense_budget_not_found', '费用预算不存在: %s' % budget_id, 404)
    return row


def get_budget(ds, budget_id: int) -> Dict[str, Any]:
    return _require_budget(ds, budget_id)


def list_budgets(ds, *, status: Optional[str] = None, budget_type: Optional[str] = None,
                 org_id: Any = None, project_id: Any = None,
                 category_id: Any = None, keyword: Optional[str] = None,
                 limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM %s WHERE 1=1' % TABLE_BUDGET
    params: List[Any] = []
    if status:
        sql += ' AND status = ?'
        params.append(status)
    if budget_type:
        sql += ' AND budget_type = ?'
        params.append(budget_type)
    if org_id not in (None, ''):
        sql += ' AND org_id = ?'
        params.append(int(org_id))
    if project_id not in (None, ''):
        sql += ' AND project_id = ?'
        params.append(int(project_id))
    if category_id not in (None, ''):
        sql += ' AND category_id = ?'
        params.append(int(category_id))
    if keyword:
        sql += ' AND (budget_code LIKE ? OR name LIKE ?)'
        params.extend(['%' + keyword + '%', '%' + keyword + '%'])
    sql += ' ORDER BY id DESC LIMIT %d OFFSET %d' % (int(limit), int(offset))
    return fetch_all(ds, sql, params, TABLE_BUDGET)


def _validate_budget(ds, data: Dict[str, Any],
                     existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    merged = dict(existing or {})
    merged.update(data)
    if not str(merged.get('budget_code') or '').strip():
        fail('expense_validation_error', 'budget_code 必填')
    if not str(merged.get('name') or '').strip():
        fail('expense_validation_error', 'name 必填')
    budget_type = merged.get('budget_type') or 'global'
    if budget_type not in ('global', 'legal_entity', 'org', 'project', 'category'):
        fail('expense_validation_error', 'budget_type 非法: %s' % budget_type)
    merged['budget_type'] = budget_type
    if budget_type == 'legal_entity' and merged.get('legal_entity_id') in (None, ''):
        fail('expense_validation_error', 'legal_entity 预算必须填写 legal_entity_id')
    if budget_type == 'org' and merged.get('org_id') in (None, ''):
        fail('expense_validation_error', 'org 预算必须填写 org_id')
    if budget_type == 'project' and merged.get('project_id') in (None, ''):
        fail('expense_validation_error', 'project 预算必须填写 project_id')
    if budget_type == 'category' and merged.get('category_id') in (None, ''):
        fail('expense_validation_error', 'category 预算必须填写 category_id')
    start = str(merged.get('period_start') or '')[:10]
    end = str(merged.get('period_end') or '')[:10]
    if not start or not end:
        fail('expense_validation_error', 'period_start / period_end 必填')
    if end < start:
        fail('expense_validation_error', 'period_end 不能早于 period_start')
    merged['period_start'] = start
    merged['period_end'] = end
    try:
        amount = round_money(float(merged.get('budget_amount') or 0), 4)
    except (TypeError, ValueError):
        fail('expense_validation_error', 'budget_amount 非法')
    if amount < 0:
        fail('expense_validation_error', 'budget_amount 不能小于 0')
    merged['budget_amount'] = amount
    if merged.get('currency_id') in (None, ''):
        fail('expense_validation_error', 'currency_id 必填')
    merged['currency_id'] = int(merged['currency_id'])
    try:
        threshold = float(merged.get('warning_threshold_pct')
                          if merged.get('warning_threshold_pct') not in (None, '') else 80)
    except (TypeError, ValueError):
        threshold = 80.0
    merged['warning_threshold_pct'] = threshold
    for key in ('legal_entity_id', 'org_id', 'project_id', 'category_id'):
        if merged.get(key) not in (None, ''):
            merged[key] = int(merged[key])
        else:
            merged[key] = None
    return merged


def create_budget(ds, data: Dict[str, Any], actor: Any = None) -> Dict[str, Any]:
    payload = _validate_budget(ds, data)
    code = str(payload['budget_code']).strip()
    if fetch_one(ds, 'SELECT id FROM %s WHERE budget_code = ?' % TABLE_BUDGET,
                 (code,), TABLE_BUDGET):
        fail('expense_validation_error', '预算编码已存在: %s' % code, 409)
    status = data.get('status') or 'draft'
    if status not in ('draft', 'active', 'closed'):
        fail('expense_validation_error', '预算状态非法: %s' % status)
    row = {
        'budget_code': code,
        'name': str(payload['name']).strip(),
        'budget_type': payload['budget_type'],
        'legal_entity_id': payload.get('legal_entity_id'),
        'org_id': payload.get('org_id'),
        'project_id': payload.get('project_id'),
        'category_id': payload.get('category_id'),
        'period_start': payload['period_start'],
        'period_end': payload['period_end'],
        'currency_id': payload['currency_id'],
        'budget_amount': payload['budget_amount'],
        'warning_threshold_pct': payload['warning_threshold_pct'],
        'status': status,
        'description': data.get('description'),
    }
    with ds.transaction():
        budget_id = insert_row(ds, TABLE_BUDGET, row)
        after = get_budget(ds, budget_id)
        audit(ds, 'expense_budget', budget_id, 'create', after=after, actor=actor)
        emit_event(ds, 'expense_budget.created', 'expense_budget', budget_id,
                   {'budget_code': code})
    return {**get_budget(ds, budget_id), 'usage': None}


def update_budget(ds, budget_id: int, data: Dict[str, Any],
                  actor: Any = None) -> Dict[str, Any]:
    before = _require_budget(ds, budget_id)
    merged = _validate_budget(ds, data, existing=before)
    updates: Dict[str, Any] = {
        'name': str(merged['name']).strip(),
        'budget_type': merged['budget_type'],
        'legal_entity_id': merged.get('legal_entity_id'),
        'org_id': merged.get('org_id'),
        'project_id': merged.get('project_id'),
        'category_id': merged.get('category_id'),
        'period_start': merged['period_start'],
        'period_end': merged['period_end'],
        'currency_id': merged['currency_id'],
        'budget_amount': merged['budget_amount'],
        'warning_threshold_pct': merged['warning_threshold_pct'],
        'description': data.get('description', before.get('description')),
    }
    from meta.core.field_write_guard import assert_payload_writable
    # status 在 update_budget 中由状态迁移消费（非直接写列），故忽略只读守卫
    assert_payload_writable(ds, 'expense_budget', data,
                            state=before.get('status'), ignore=('status',))
    new_status = data.get('status')
    if new_status in ('draft', 'active', 'closed') and new_status != before.get('status'):
        status_change = new_status
    else:
        status_change = None
    with ds.transaction():
        update_row(ds, TABLE_BUDGET, budget_id, updates)
        if status_change:
            from meta.services import expense_state
            current = get_budget(ds, budget_id)
            expense_state.transition(
                ds, 'expense_budget', TABLE_BUDGET, current, status_change,
                label='预算',
                action=('activate' if status_change == 'active'
                        else ('close' if status_change == 'closed'
                              else 'update')))
        after = get_budget(ds, budget_id)
        audit(ds, 'expense_budget', budget_id, 'update', before=before, after=after,
              actor=actor)
        emit_event(ds, 'expense_budget.updated', 'expense_budget', budget_id,
                   {'status': after['status']})
    return after


def delete_budget(ds, budget_id: int, actor: Any = None) -> Dict[str, Any]:
    before = _require_budget(ds, budget_id)
    with ds.transaction():
        ds.execute('DELETE FROM %s WHERE id = ? AND tenant_id = ?' % TABLE_BUDGET,
                   (int(budget_id), before.get('tenant_id') or 1))
        audit(ds, 'expense_budget', budget_id, 'delete', before=before, actor=actor)
    return {'id': int(budget_id), 'deleted': True}


def close_budget(ds, budget_id: int, actor: Any = None) -> Dict[str, Any]:
    before = _require_budget(ds, budget_id)
    if before['status'] != 'active':
        fail('expense_invalid_status_transition',
             '仅生效中预算可关闭，当前状态: %s' % before['status'])
    with ds.transaction():
        from meta.services import expense_state
        expense_state.transition(
            ds, 'expense_budget', TABLE_BUDGET, before, 'closed',
            label='预算', action='close')
        after = get_budget(ds, budget_id)
        audit(ds, 'expense_budget', budget_id, 'close', before=before, after=after,
              actor=actor)
    return after


def activate_budget(ds, budget_id: int, actor: Any = None) -> Dict[str, Any]:
    before = _require_budget(ds, budget_id)
    if before['status'] != 'draft':
        fail('expense_invalid_status_transition',
             '仅草稿预算可生效，当前状态: %s' % before['status'])
    with ds.transaction():
        from meta.services import expense_state
        expense_state.transition(
            ds, 'expense_budget', TABLE_BUDGET, before, 'active',
            label='预算', action='activate')
        after = get_budget(ds, budget_id)
        audit(ds, 'expense_budget', budget_id, 'activate', before=before, after=after,
              actor=actor)
    return after


# ── 动态用量 ──────────────────────────────────────────────────────────────
def _convert(ds, amount: Any, from_currency_id: Any, to_currency_id: Any,
             date_text: Optional[str]) -> Optional[float]:
    if amount in (None, ''):
        return 0.0
    try:
        value = float(amount)
    except (TypeError, ValueError):
        return None
    if from_currency_id in (None, '') or to_currency_id in (None, ''):
        return round_money(value, 4)
    if int(from_currency_id) == int(to_currency_id):
        return round_money(value, 4)
    rate = fx_rate(ds, from_currency_id, to_currency_id, date_text)
    if rate is None:
        return None
    return round_money(value * rate, 4)


def _claim_lines(ds, claim_id: int) -> List[Dict[str, Any]]:
    return fetch_all(
        ds, 'SELECT * FROM %s WHERE claim_id = ? ORDER BY line_no ASC, id ASC'
        % TABLE_LINE, (int(claim_id),), TABLE_LINE)


def _eligible(line: Dict[str, Any]) -> bool:
    if line.get('is_personal_expense'):
        return False
    return (line.get('line_status') or 'active') not in ('rejected', 'returned')


def _period_contains(budget: Dict[str, Any], date_text: Optional[str]) -> bool:
    if not date_text:
        return False
    day = str(date_text)[:10]
    return str(budget['period_start'])[:10] <= day <= str(budget['period_end'])[:10]


def _period_overlaps(budget: Dict[str, Any], start_text: Optional[str],
                     end_text: Optional[str]) -> bool:
    start = str(start_text or end_text or '')[:10]
    end = str(end_text or start_text or '')[:10]
    if not start or not end:
        return False
    return start <= str(budget['period_end'])[:10] and end >= str(budget['period_start'])[:10]


def _matched_claim_lines(budget: Dict[str, Any], claim: Dict[str, Any],
                         lines: List[Dict[str, Any]]) -> Optional[List[Dict[str, Any]]]:
    """返回匹配预算范围的明细；None 表示关系字段缺失应跳过该预算。"""
    budget_type = budget.get('budget_type') or 'global'
    eligible = [line for line in lines if _eligible(line)]
    if budget_type == 'global':
        return eligible
    if budget_type == 'legal_entity':
        claim_le = claim.get('legal_entity_id')
        if budget.get('legal_entity_id') in (None, '') or claim_le in (None, ''):
            return None
        if int(claim_le) != int(budget['legal_entity_id']):
            return []
        return eligible
    if budget_type == 'org':
        if budget.get('org_id') in (None, '') or claim.get('org_id') in (None, ''):
            return None
        if int(claim['org_id']) != int(budget['org_id']):
            return []
        return eligible
    if budget_type == 'project':
        if budget.get('project_id') in (None, ''):
            return None
        if not any(line.get('project_id') not in (None, '') for line in eligible):
            return None
        return [line for line in eligible
                if int(line.get('project_id') or 0) == int(budget['project_id'])]
    if budget_type == 'category':
        if budget.get('category_id') in (None, ''):
            return None
        return [line for line in eligible
                if int(line.get('expense_category_id') or 0) == int(budget['category_id'])]
    return None


def _request_applies(budget: Dict[str, Any], request: Dict[str, Any]) -> Optional[bool]:
    """None=关系字段缺失跳过；True=匹配；False=不匹配。"""
    budget_type = budget.get('budget_type') or 'global'
    if budget_type == 'global':
        return True
    if budget_type == 'legal_entity':
        # 申请单无 legal_entity_id 字段：缺失跳过
        return None
    if budget_type == 'org':
        if budget.get('org_id') in (None, '') or request.get('org_id') in (None, ''):
            return None
        return int(request['org_id']) == int(budget['org_id'])
    if budget_type == 'project':
        if budget.get('project_id') in (None, '') or request.get('project_id') in (None, ''):
            return None
        return int(request['project_id']) == int(budget['project_id'])
    if budget_type == 'category':
        # 申请单无费用类别字段：跳过
        return None
    return None


def _type_code_map(ds) -> Dict[int, str]:
    if not table_exists(ds, 'type_definitions'):
        return {}
    rows = fetch_all(
        ds, "SELECT id, code FROM type_definitions WHERE scope_bo = 'expense_request'",
        ())
    return {int(row['id']): row.get('code') for row in rows if row.get('id') is not None}


def compute_usage(ds, budget: Dict[str, Any], as_of: Optional[str] = None) -> Dict[str, Any]:
    """动态聚合预算已用/占用/可用（唯一取数入口，不依赖存储的 used 列）。"""
    budget = dict(budget)
    budget_currency = budget.get('currency_id')
    used = 0.0
    # 已用：期间内匹配范围、状态 ∈ USED_CLAIM_STATUSES 的有效行 approved_amount
    if table_exists(ds, TABLE_CLAIM):
        claim_placeholders = ', '.join('?' for _ in USED_CLAIM_STATUSES)
        claims = fetch_all(
            ds,
            'SELECT * FROM %s WHERE status IN (%s)' % (TABLE_CLAIM, claim_placeholders),
            list(USED_CLAIM_STATUSES), TABLE_CLAIM)
        for claim in claims:
            lines = _claim_lines(ds, int(claim['id']))
            matched = _matched_claim_lines(budget, claim, lines)
            if not matched:
                continue
            for line in matched:
                date_text = str(line.get('expense_date') or '')[:10]
                if not _period_contains(budget, date_text):
                    continue
                amount = line.get('approved_amount')
                if amount in (None, ''):
                    amount = line.get('claim_amount')
                converted = _convert(ds, amount, claim.get('currency_id'),
                                     budget_currency, date_text)
                if converted is None:
                    continue
                used += converted
    # 占用：期间内匹配范围、pending_approval/approved 申请 estimated_amount
    reserved = 0.0
    if table_exists(ds, TABLE_REQUEST):
        type_codes = _type_code_map(ds)
        req_placeholders = ', '.join('?' for _ in RESERVED_REQUEST_STATUSES)
        requests = fetch_all(
            ds,
            'SELECT * FROM %s WHERE status IN (%s)'
            % (TABLE_REQUEST, req_placeholders),
            list(RESERVED_REQUEST_STATUSES), TABLE_REQUEST)
        for request in requests:
            type_code = type_codes.get(int(request.get('document_type_id') or 0))
            if type_code and type_code not in RESERVED_REQUEST_TYPES:
                continue
            applies = _request_applies(budget, request)
            if not applies:
                continue
            start = str(request.get('start_date') or request.get('created_at') or '')[:10]
            end = str(request.get('end_date') or start)[:10]
            if not _period_overlaps(budget, start, end):
                continue
            converted = _convert(ds, request.get('estimated_amount'),
                                 request.get('currency_id'), budget_currency,
                                 start or today_iso())
            if converted is None:
                continue
            reserved += converted
    used = round_money(used, 4)
    reserved = round_money(reserved, 4)
    budget_amount = round_money(budget.get('budget_amount') or 0, 4)
    available = round_money(budget_amount - used - reserved, 4)
    return {
        'budget_id': int(budget['id']),
        'budget_code': budget.get('budget_code'),
        'budget_type': budget.get('budget_type'),
        'currency_id': budget_currency,
        'period_start': budget.get('period_start'),
        'period_end': budget.get('period_end'),
        'budget_amount': budget_amount,
        'used_amount': used,
        'reserved_amount': reserved,
        'available_amount': available,
        'as_of': as_of or today_iso(),
    }


def _active_budgets(ds) -> List[Dict[str, Any]]:
    return fetch_all(
        ds, "SELECT * FROM %s WHERE status = 'active' ORDER BY id ASC" % TABLE_BUDGET,
        (), TABLE_BUDGET)


def _budget_rule(rules: Optional[List[Dict[str, Any]]],
                 category_id: Any = None) -> Optional[Dict[str, Any]]:
    for rule in rules or []:
        if rule.get('rule_type') != 'budget_check':
            continue
        rule_cat = rule.get('expense_category_id')
        if rule_cat in (None, '') or category_id in (None, ''):
            return rule
        if int(rule_cat) == int(category_id):
            return rule
    return None


def _severity_for(ds, rules: Optional[List[Dict[str, Any]]],
                  category_id: Any = None):
    rule = _budget_rule(rules, category_id=category_id)
    if rule:
        return rule, (rule.get('severity') or 'audit')
    default = str(get_param(ds, 'expense_budget_default_severity', 'audit') or 'audit')
    if default not in ('warn', 'block', 'short_pay', 'audit'):
        default = 'audit'
    return None, default


class ExpenseBudgetUsageProvider:
    """费控预算用量 Provider：动态聚合报销已用 + 申请占用（不落计数器）。"""

    provider_id = 'expense'

    def compute_usage(self, ds, budget: Dict[str, Any],
                      as_of: Optional[str] = None) -> Dict[str, Any]:
        return compute_usage(ds, budget, as_of)


def budget_limit_service(ds):
    from meta.services.budget_limit_service import BudgetLimitService
    return BudgetLimitService(
        ds, budget_table=TABLE_BUDGET,
        providers={'expense': ExpenseBudgetUsageProvider()})


def _evaluate(ds, budget: Dict[str, Any], current: float) -> Dict[str, Any]:
    return budget_limit_service(ds).check(
        budget, current, provider_id='expense',
        threshold_pct=budget.get('warning_threshold_pct'), tolerance=TOLERANCE)


def check_claim(ds, claim: Dict[str, Any], lines: Optional[List[Dict[str, Any]]] = None,
                rules: Optional[List[Dict[str, Any]]] = None,
                as_of: Optional[str] = None) -> Dict[str, Any]:
    """报销单预算前置校验：返回 findings 候选与阻断标记。"""
    lines = lines if lines is not None else _claim_lines(ds, int(claim['id']))
    results: List[Dict[str, Any]] = []
    findings: List[Dict[str, Any]] = []
    blocked = False
    for budget in _active_budgets(ds):
        matched = _matched_claim_lines(budget, claim, lines)
        if not matched:
            continue
        current = 0.0
        applicable = False
        for line in matched:
            date_text = str(line.get('expense_date') or '')[:10]
            if not _period_contains(budget, date_text):
                continue
            applicable = True
            converted = _convert(ds, line.get('claim_amount'), claim.get('currency_id'),
                                 budget.get('currency_id'), date_text)
            if converted is None:
                continue
            current += converted
        if not applicable:
            continue
        evaluation = _evaluate(ds, budget, current)
        results.append(evaluation)
        if not (evaluation['exceeded'] or evaluation['warning']):
            continue
        category_id = matched[0].get('expense_category_id') if matched else None
        rule, severity = _severity_for(ds, rules, category_id=category_id)
        if evaluation['warning'] and not evaluation['exceeded']:
            severity = 'warn'
        if evaluation['exceeded'] and severity == 'block':
            blocked = True
        finding_code = '%s:%s' % (
            'budget_exceeded' if evaluation['exceeded'] else 'budget_warning',
            budget.get('budget_code') or budget.get('id'))
        message = ('超预算：%s 预算 %.2f，已用 %.2f + 占用 %.2f + 本次 %.2f = %.2f'
                   % (budget.get('budget_code'), float(budget['budget_amount']),
                      evaluation['used_amount'], evaluation['reserved_amount'],
                      evaluation['current_amount'], evaluation['consumed_amount'])
                   if evaluation['exceeded'] else
                   '接近预算阈值：%s 预算 %.2f，已消耗 %.2f'
                   % (budget.get('budget_code'), float(budget['budget_amount']),
                      evaluation['consumed_amount']))
        findings.append({
            'line_id': 0,
            'rule': rule,
            'finding_type': 'budget_exceeded',
            'finding_code': finding_code,
            'severity': severity,
            'message': message,
            'suggested_amount': evaluation['over_amount'],
            'evidence': {
                'budget_id': int(budget['id']),
                'budget_code': budget.get('budget_code'),
                'budget_amount': float(budget['budget_amount']),
                'used_amount': evaluation['used_amount'],
                'reserved_amount': evaluation['reserved_amount'],
                'current_amount': evaluation['current_amount'],
                'consumed_amount': evaluation['consumed_amount'],
                'available_amount': evaluation['available_amount'],
                'as_of': evaluation.get('as_of'),
            },
        })
    return {'budgets': results, 'findings': findings, 'blocked': blocked}


def check_request(ds, request: Dict[str, Any],
                  rules: Optional[List[Dict[str, Any]]] = None,
                  as_of: Optional[str] = None) -> Dict[str, Any]:
    """事前申请预算前置校验。"""
    results: List[Dict[str, Any]] = []
    findings: List[Dict[str, Any]] = []
    blocked = False
    start = str(request.get('start_date') or request.get('created_at') or '')[:10]
    end = str(request.get('end_date') or start)[:10]
    for budget in _active_budgets(ds):
        applies = _request_applies(budget, request)
        if not applies:
            continue
        if not _period_overlaps(budget, start, end):
            continue
        converted = _convert(ds, request.get('estimated_amount'),
                             request.get('currency_id'), budget.get('currency_id'),
                             start or today_iso())
        if converted is None:
            continue
        evaluation = _evaluate(ds, budget, converted)
        results.append(evaluation)
        if not (evaluation['exceeded'] or evaluation['warning']):
            continue
        rule, severity = _severity_for(ds, rules, category_id=None)
        if evaluation['warning'] and not evaluation['exceeded']:
            severity = 'warn'
        if evaluation['exceeded'] and severity == 'block':
            blocked = True
        finding_code = '%s:%s' % (
            'budget_exceeded' if evaluation['exceeded'] else 'budget_warning',
            budget.get('budget_code') or budget.get('id'))
        findings.append({
            'finding_type': 'budget_exceeded',
            'finding_code': finding_code,
            'severity': severity,
            'message': ('预算不足：%s 可用 %.2f，本次申请 %.2f'
                        % (budget.get('budget_code'),
                           evaluation['available_amount'],
                           evaluation['current_amount']))
            if evaluation['exceeded'] else
            ('接近预算阈值：%s 预算 %.2f，已消耗 %.2f'
             % (budget.get('budget_code'), float(budget['budget_amount']),
                evaluation['consumed_amount'])),
            'suggested_amount': evaluation['over_amount'],
            'evidence': {
                'budget_id': int(budget['id']),
                'budget_code': budget.get('budget_code'),
                'used_amount': evaluation['used_amount'],
                'reserved_amount': evaluation['reserved_amount'],
                'current_amount': evaluation['current_amount'],
                'available_amount': evaluation['available_amount'],
                'as_of': evaluation.get('as_of'),
            },
            'rule_id': int(rule['id']) if rule else 0,
            'policy_id': rule.get('policy_id') if rule else None,
        })
    return {'budgets': results, 'findings': findings, 'blocked': blocked}


# ── action_runtime handlers ───────────────────────────────────────────────
from meta.core.action_handler import (  # noqa: E402
    resolve_actor as _handler_actor,
    resolve_int_param as _handler_int,
    run_handler as _run_handler,
)


def _budget_handler_id(params: Dict[str, Any], context: Optional[Dict[str, Any]]) -> int:
    return _handler_int(params, context, ('id', 'budget_id', 'record_id'), 'id')


def _budget_handler_payload(params: Dict[str, Any]) -> Dict[str, Any]:
    return {key: value for key, value in (params or {}).items()
            if key not in ('id', 'budget_id', 'record_id', 'actor')}


def create_budget_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: create_budget(
            ds, _budget_handler_payload(p),
            actor=_handler_actor(c) or _handler_actor(p)),
        params, context)


def update_budget_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: update_budget(
            ds, _budget_handler_id(p, c), _budget_handler_payload(p),
            actor=_handler_actor(c) or _handler_actor(p)),
        params, context)


def delete_budget_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: delete_budget(
            ds, _budget_handler_id(p, c),
            actor=_handler_actor(c) or _handler_actor(p)),
        params, context)


def activate_budget_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: activate_budget(
            ds, _budget_handler_id(p, c),
            actor=_handler_actor(c) or _handler_actor(p)),
        params, context)


def close_budget_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: close_budget(
            ds, _budget_handler_id(p, c),
            actor=_handler_actor(c) or _handler_actor(p)),
        params, context)
