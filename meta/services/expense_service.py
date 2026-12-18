# -*- coding: utf-8 -*-
"""费用报销服务（D14 / L1）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §5.1 / §5.3 / §6.1 / §6.6 / §6.7
职责:
  · 报销单聚合根 CRUD、明细/分摊维护、汇总派生（recalculate_claim_totals）；
  · 提交前置：FX 折算、默认分摊补齐、政策快照冻结、合规校验（finding 门禁）、
    审批任务创建 / 免审自动分支；
  · 审批回调、审计动作（豁免票据/调整金额/少付/退回/拒绝/批准）、撤回、重检、AI 建议；
  · 状态机唯一真源：expense_claims.status（version 乐观锁）；
  · action_runtime handlers。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.expense_common import (
    TABLE_ALLOCATION,
    TABLE_CLAIM,
    TABLE_FINDING,
    TABLE_LINE,
    TABLE_POLICY,
    ExpenseError,
    actor_label,
    allocate_document_number,
    audit,
    currency_places,
    dumps_json,
    emit_event,
    fail,
    fetch_all,
    fetch_one,
    fx_rate,
    has_column,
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
from meta.services.expense_compliance_service import (
    evaluate_claim_compliance,
    get_finding,
    list_findings,
    open_blocking_findings,
    reproject_claim_projections,
    resolve_finding,
)
from meta.services.expense_policy_service import (
    build_policy_snapshot,
    policy_requires_audit,
)

EDITABLE_STATUSES = ('draft', 'returned')
VALID_FUNDING_SOURCE = ('employee_personal', 'corporate_card', 'corporate_paid')
VALID_LINE_STATUS = ('active', 'adjusted', 'returned', 'short_paid', 'rejected')
TOLERANCE = 0.01


def _find_claim(ds, claim_id: int) -> Optional[Dict[str, Any]]:
    return fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_CLAIM,
                     (int(claim_id),), TABLE_CLAIM)


def _require_claim(ds, claim_id: int) -> Dict[str, Any]:
    claim = _find_claim(ds, claim_id)
    if not claim:
        fail('expense_claim_not_found', '报销单不存在: %s' % claim_id, 404)
    return claim


def _require_line(ds, line_id: int) -> Dict[str, Any]:
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_LINE,
                    (int(line_id),), TABLE_LINE)
    if not row:
        fail('expense_line_not_found', '报销明细不存在: %s' % line_id, 404)
    return row


def _claim_lines(ds, claim_id: int) -> List[Dict[str, Any]]:
    return fetch_all(
        ds, 'SELECT * FROM %s WHERE claim_id = ? ORDER BY line_no ASC, id ASC'
        % TABLE_LINE, (int(claim_id),), TABLE_LINE)


def _claim_allocations(ds, claim_id: int) -> List[Dict[str, Any]]:
    return fetch_all(
        ds, 'SELECT * FROM %s WHERE claim_id = ? ORDER BY line_id ASC, seq ASC'
        % TABLE_ALLOCATION, (int(claim_id),), TABLE_ALLOCATION)


def _claim_payments(ds, claim_id: int) -> List[Dict[str, Any]]:
    return fetch_all(
        ds, 'SELECT * FROM expense_payments WHERE claim_id = ? ORDER BY id ASC',
        (int(claim_id),), 'expense_payments')


def _category_map(ds) -> Dict[int, Dict[str, Any]]:
    rows = fetch_all(ds, 'SELECT * FROM expense_categories', (), 'expense_categories')
    return {int(row['id']): row for row in rows}


def _set_claim_status(ds, claim_id: int, expected_version: int, new_status: str,
                      extra: Optional[Dict[str, Any]] = None,
                      allowed_from: Optional[List[str]] = None,
                      action: Optional[str] = None) -> None:
    """唯一状态写入入口：YAML 迁移边裁决 + 乐观锁（PF-01）。"""
    current = _require_claim(ds, claim_id)
    if expected_version is not None and int(current.get('version') or 0) != int(expected_version):
        fail('expense_concurrent_modification', '报销单已被其他操作修改，请刷新后重试')
    from meta.services import expense_state
    expense_state.transition(
        ds, 'expense_claim', TABLE_CLAIM, current, new_status,
        extra=extra, allowed_from=allowed_from, action=action, label='报销单')


def _default_claim_type_id(ds) -> Optional[int]:
    if not table_exists(ds, 'type_definitions'):
        return None
    row = fetch_one(
        ds,
        "SELECT id FROM type_definitions WHERE scope_bo = 'expense_claim' "
        "AND level = 'header' ORDER BY is_default DESC, id ASC LIMIT 1", ())
    return int(row['id']) if row else None


def _fallback_claim_no(ds, claim_type_id: Optional[int] = None) -> str:
    from meta.services.document_number_service import fallback_number
    return fallback_number(ds, TABLE_CLAIM, 'EXP')


# ── 报销单 CRUD ──────────────────────────────────────────────────────────
def create_claim(ds, data: Dict[str, Any], lines: Optional[List[Dict[str, Any]]] = None,
                 allocations: Optional[List[Dict[str, Any]]] = None,
                 actor: Any = None) -> Dict[str, Any]:
    requester = data.get('requester_employee_id')
    org_id = data.get('org_id')
    if requester in (None, '') or org_id in (None, ''):
        fail('expense_validation_error', 'requester_employee_id / org_id 必填')
    currency_id = data.get('currency_id')
    if currency_id in (None, ''):
        currency_id = resolve_base_currency_id(ds)
    if currency_id in (None, ''):
        fail('expense_currency_mismatch', '缺少报销币种且无法解析本位币')
    currency_id = int(currency_id)
    type_id = data.get('document_type_id')
    if type_id in (None, ''):
        type_id = _default_claim_type_id(ds)
    else:
        type_id = int(type_id)
    created_at = now_iso()
    payload = {
        'claim_no': data.get('claim_no'),
        'document_type_id': type_id,
        'created_at': created_at,
        'requester_employee_id': int(requester),
        'org_id': int(org_id),
    }
    fallback_claim_no = None if data.get('claim_no') else _fallback_claim_no(ds, type_id)
    claim_no = data.get('claim_no') or allocate_document_number(
        ds, 'expense_claim', payload, fallback=fallback_claim_no)
    if fetch_one(ds, 'SELECT id FROM %s WHERE claim_no = ?' % TABLE_CLAIM,
                 (claim_no,), TABLE_CLAIM):
        fail('expense_validation_error', '报销单号已存在: %s' % claim_no, 409)
    claim_id = None
    with ds.transaction():
        claim_id = insert_row(ds, TABLE_CLAIM, {
            'claim_no': claim_no,
            'document_type_id': type_id,
            'title': data.get('title'),
            'requester_employee_id': int(requester),
            'org_id': int(org_id),
            'request_id': int(data['request_id'])
            if data.get('request_id') not in (None, '') else None,
            'currency_id': currency_id,
            'policy_id': None,
            'policy_snapshot': None,
            'business_purpose': data.get('business_purpose'),
            'source': data.get('source') or 'self',
            'status': 'draft',
            'approval_status': 'not_required',
            'audit_status': 'pending',
            'total_claimed_amount': 0,
            'total_approved_amount': 0,
            'total_short_paid_amount': 0,
            'employee_payable_amount': 0,
            'card_issuer_payable_amount': 0,
            'corporate_paid_amount': 0,
            'advance_applied_amount': 0,
            'net_payable_amount': 0,
            'total_paid_amount': 0,
            'audit_required': 1 if data.get('is_audit_required', data.get('audit_required', False)) else 0,
            'version': 0,
        })
        claim = _require_claim(ds, claim_id)
        for index, line_data in enumerate(lines or [], start=1):
            _insert_line(ds, claim, line_data, line_no=line_data.get('line_no') or index,
                         actor=actor)
        if allocations:
            _apply_allocations_spec(ds, claim, allocations)
        _ensure_default_allocations(ds, _require_claim(ds, claim_id))
        recalculate_claim_totals(ds, claim_id)
        after = get_claim(ds, claim_id)
        audit(ds, 'expense_claim', claim_id, 'create', after=after, actor=actor)
        emit_event(ds, 'expense_claim.created', 'expense_claim', claim_id, after)
    return get_claim(ds, claim_id)


def update_claim(ds, claim_id: int, data: Dict[str, Any],
                 actor: Any = None) -> Dict[str, Any]:
    before = _require_claim(ds, claim_id)
    if before['status'] not in EDITABLE_STATUSES:
        fail('expense_claim_not_editable', '当前状态不可修改: %s' % before['status'])
    allowed = ('title', 'business_purpose', 'org_id', 'currency_id', 'request_id',
               'is_audit_required', 'audit_required')
    updates: Dict[str, Any] = {}
    for key in allowed:
        if key not in data:
            continue
        if key == 'org_id':
            updates[key] = int(data[key])
        elif key == 'request_id':
            updates[key] = int(data[key]) if data[key] not in (None, '') else None
        elif key == 'currency_id':
            updates[key] = int(data[key])
            for line in _claim_lines(ds, claim_id):
                _recompute_line_amounts(ds, {**before, 'currency_id': int(data[key])}, line)
        elif key in ('is_audit_required', 'audit_required'):
            updates['audit_required'] = 1 if data[key] else 0
        else:
            updates[key] = data[key]
    with ds.transaction():
        if updates:
            update_row(ds, TABLE_CLAIM, claim_id, updates)
        recalculate_claim_totals(ds, claim_id)
        after = get_claim(ds, claim_id)
        audit(ds, 'expense_claim', claim_id, 'update', before=before, after=after,
              actor=actor)
    return get_claim(ds, claim_id)


def get_claim(ds, claim_id: int, with_children: bool = True) -> Dict[str, Any]:
    claim = _require_claim(ds, claim_id)
    if with_children:
        claim['lines'] = _claim_lines(ds, claim_id)
        claim['allocations'] = _claim_allocations(ds, claim_id)
        claim['findings'] = list_findings(ds, claim_id=claim_id)
        claim['payments'] = _claim_payments(ds, claim_id)
    return claim


def list_claims(ds, *, requester_employee_id: Any = None, org_id: Any = None,
                status: Optional[str] = None, statuses: Optional[List[str]] = None,
                keyword: Optional[str] = None, date_from: Optional[str] = None,
                date_to: Optional[str] = None, limit: int = 50,
                offset: int = 0) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM %s WHERE 1=1' % TABLE_CLAIM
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
    if statuses:
        placeholders = ', '.join('?' for _ in statuses)
        sql += ' AND status IN (%s)' % placeholders
        params.extend(list(statuses))
    if keyword:
        sql += ' AND (claim_no LIKE ? OR title LIKE ?)'
        params.extend(['%' + keyword + '%', '%' + keyword + '%'])
    if date_from:
        sql += ' AND substr(COALESCE(submitted_at, created_at), 1, 10) >= ?'
        params.append(str(date_from)[:10])
    if date_to:
        sql += ' AND substr(COALESCE(submitted_at, created_at), 1, 10) <= ?'
        params.append(str(date_to)[:10])
    sql += ' ORDER BY id DESC LIMIT %d OFFSET %d' % (max(1, int(limit)),
                                                     max(0, int(offset)))
    return fetch_all(ds, sql, params, TABLE_CLAIM)


def team_summary(ds, *, manager_employee_id: Any = None, org_id: Any = None,
                 date_from: Optional[str] = None, date_to: Optional[str] = None) -> Dict[str, Any]:
    """主管团队费用视图/基础报表（数据范围：直接下属+本人；可按组织过滤）。"""
    employees: Dict[int, Dict[str, Any]] = {}
    if table_exists(ds, 'employees'):
        for row in fetch_all(
                ds, 'SELECT id, name, org_id, manager_employee_id FROM employees', (),
                'employees'):
            employees[int(row['id'])] = row
    visible_ids: Optional[set] = None
    if manager_employee_id not in (None, ''):
        from meta.services.data_scope_resolver import visible_employee_ids
        visible_ids = visible_employee_ids(
            ds, manager_employee_id=manager_employee_id)
    claims = list_claims(ds, org_id=org_id, date_from=date_from, date_to=date_to,
                         limit=100000, offset=0)
    if visible_ids is not None:
        claims = [c for c in claims
                  if int(c.get('requester_employee_id') or 0) in visible_ids]
    if org_id not in (None, ''):
        claims = [c for c in claims if int(c.get('org_id') or 0) == int(org_id)]
    claim_ids = {int(c['id']) for c in claims}
    category_names: Dict[int, str] = {}
    if table_exists(ds, 'expense_categories'):
        category_names = {
            int(row['id']): row.get('name')
            for row in fetch_all(ds, 'SELECT id, name FROM expense_categories', ())}
    by_status: Dict[str, Dict[str, Any]] = {}
    by_org: Dict[int, Dict[str, Any]] = {}
    by_employee: Dict[int, Dict[str, Any]] = {}
    by_category: Dict[int, Dict[str, Any]] = {}
    total_claimed = 0.0
    total_approved = 0.0
    total_net = 0.0
    total_paid = 0.0
    for claim in claims:
        status = claim.get('status') or 'unknown'
        claimed = round_money(claim.get('total_claimed_amount') or 0, 4)
        approved = round_money(claim.get('total_approved_amount') or 0, 4)
        total_claimed += claimed
        total_approved += approved
        total_net += round_money(claim.get('net_payable_amount') or 0, 4)
        total_paid += round_money(claim.get('total_paid_amount') or 0, 4)
        bucket = by_status.setdefault(status, {
            'status': status, 'claim_count': 0, 'claimed_amount': 0.0,
            'approved_amount': 0.0})
        bucket['claim_count'] += 1
        bucket['claimed_amount'] += claimed
        bucket['approved_amount'] += approved
        org_key = int(claim.get('org_id') or 0)
        org_bucket = by_org.setdefault(org_key, {
            'org_id': org_key, 'claim_count': 0, 'claimed_amount': 0.0,
            'approved_amount': 0.0})
        org_bucket['claim_count'] += 1
        org_bucket['claimed_amount'] += claimed
        org_bucket['approved_amount'] += approved
        emp_key = int(claim.get('requester_employee_id') or 0)
        emp_info = employees.get(emp_key) or {}
        emp_bucket = by_employee.setdefault(emp_key, {
            'requester_employee_id': emp_key,
            'employee_name': emp_info.get('name'),
            'claim_count': 0, 'claimed_amount': 0.0, 'approved_amount': 0.0})
        emp_bucket['claim_count'] += 1
        emp_bucket['claimed_amount'] += claimed
        emp_bucket['approved_amount'] += approved
    for claim_id in claim_ids:
        for line in _claim_lines(ds, claim_id):
            if line.get('is_personal_expense'):
                continue
            if (line.get('line_status') or 'active') in ('rejected', 'returned'):
                continue
            cat_id = int(line.get('expense_category_id') or 0)
            bucket = by_category.setdefault(cat_id, {
                'category_id': cat_id,
                'category_name': category_names.get(cat_id),
                'line_count': 0, 'claimed_amount': 0.0, 'approved_amount': 0.0})
            bucket['line_count'] += 1
            bucket['claimed_amount'] += round_money(line.get('claim_amount') or 0, 4)
            bucket['approved_amount'] += round_money(
                line.get('approved_amount') if line.get('approved_amount') not in (None, '')
                else line.get('claim_amount') or 0, 4)
    open_findings = 0
    open_warnings = 0
    claims_with_findings = set()
    if table_exists(ds, 'expense_compliance_findings'):
        for claim_id in claim_ids:
            rows = fetch_all(
                ds,
                'SELECT claim_id, severity FROM %s '
                "WHERE claim_id = ? AND status = 'open'" % TABLE_FINDING,
                (int(claim_id),), TABLE_FINDING)
            for row in rows:
                open_findings += 1
                if row.get('severity') == 'warn':
                    open_warnings += 1
                claims_with_findings.add(int(row.get('claim_id') or claim_id))
    for bucket in list(by_status.values()) + list(by_org.values()) \
            + list(by_employee.values()) + list(by_category.values()):
        bucket['claimed_amount'] = round_money(bucket['claimed_amount'], 2)
        bucket['approved_amount'] = round_money(bucket['approved_amount'], 2)
    claim_count = len(claims)
    violation_rate = round((len(claims_with_findings) / claim_count * 100.0), 2) \
        if claim_count else 0.0
    return {
        'totals': {
            'claim_count': claim_count,
            'claimed_amount': round_money(total_claimed, 2),
            'approved_amount': round_money(total_approved, 2),
            'net_payable_amount': round_money(total_net, 2),
            'total_paid_amount': round_money(total_paid, 2),
            'open_findings': open_findings,
            'open_warnings': open_warnings,
            'violation_rate': violation_rate,
        },
        'by_status': sorted(by_status.values(), key=lambda item: item['status']),
        'by_org': sorted(by_org.values(), key=lambda item: item['org_id']),
        'by_employee': sorted(by_employee.values(),
                              key=lambda item: -item['claimed_amount']),
        'by_category': sorted(by_category.values(),
                              key=lambda item: -item['claimed_amount']),
        'data_scope': {
            'manager_employee_id': int(manager_employee_id)
            if manager_employee_id not in (None, '') else None,
            'org_id': int(org_id) if org_id not in (None, '') else None,
            'visible_employee_ids': sorted(visible_ids) if visible_ids is not None else None,
        },
    }


def recalculate_claim_totals(ds, claim_id: int) -> Dict[str, Any]:
    """汇总派生缓存重算（唯一写入口）。"""
    claim = _require_claim(ds, claim_id)
    lines = _claim_lines(ds, claim_id)
    total_claimed = 0.0
    total_approved = 0.0
    total_short = 0.0
    employee_payable = 0.0
    card_payable = 0.0
    corporate_paid = 0.0
    for line in lines:
        if line.get('is_personal_expense'):
            continue
        if (line.get('line_status') or 'active') in ('rejected', 'returned'):
            continue
        claimed = float(line.get('claim_amount') or 0)
        approved_raw = line.get('approved_amount')
        approved = float(approved_raw) if approved_raw not in (None, '') else claimed
        approved = round_money(approved, 4)
        claimed = round_money(claimed, 4)
        total_claimed += claimed
        total_approved += approved
        total_short += max(0.0, round_money(claimed - approved, 4))
        source = line.get('funding_source') or ''
        if source == 'employee_personal':
            employee_payable += approved
        elif source == 'corporate_card':
            card_payable += approved
        elif source == 'corporate_paid':
            corporate_paid += approved
    advance_applied = 0.0
    if table_exists(ds, 'expense_advance_applications'):
        try:
            row = fetch_one(
                ds,
                'SELECT COALESCE(SUM(applied_amount), 0) AS total '
                'FROM expense_advance_applications WHERE claim_id = ? '
                "AND status NOT IN ('reversed', 'cancelled')",
                (int(claim_id),), 'expense_advance_applications')
            advance_applied = round_money(row['total'] if row else 0, 4)
        except Exception:  # noqa: BLE001
            advance_applied = 0.0
    net_payable = round_money(max(0.0, employee_payable - advance_applied), 4)
    total_paid = 0.0
    if table_exists(ds, 'expense_payments'):
        row = fetch_one(
            ds,
            "SELECT COALESCE(SUM(payment_amount), 0) AS total FROM expense_payments "
            "WHERE claim_id = ? AND status = 'paid'",
            (int(claim_id),), 'expense_payments')
        total_paid = round_money(row['total'] if row else 0, 4)
    totals = {
        'total_claimed_amount': round_money(total_claimed, 4),
        'total_approved_amount': round_money(total_approved, 4),
        'total_short_paid_amount': round_money(total_short, 4),
        'employee_payable_amount': round_money(employee_payable, 4),
        'card_issuer_payable_amount': round_money(card_payable, 4),
        'corporate_paid_amount': round_money(corporate_paid, 4),
        'advance_applied_amount': round_money(advance_applied, 4),
        'net_payable_amount': net_payable,
        'total_paid_amount': total_paid,
    }
    update_row(ds, TABLE_CLAIM, claim_id, totals)
    return {**claim, **totals}


# ── 明细行 ────────────────────────────────────────────────────────────────
def _normalize_amounts(ds, claim: Dict[str, Any], data: Dict[str, Any],
                       existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    merged = dict(existing or {})
    merged.update(data)
    has_amount = merged.get('original_amount') not in (None, '')
    has_qty = merged.get('quantity') not in (None, '') and merged.get('unit_rate') not in (None, '')
    if not has_amount and not has_qty:
        fail('expense_validation_error', 'original_amount 或 quantity+unit_rate 必填')
    if has_qty:
        computed = round_money(float(merged['quantity']) * float(merged['unit_rate']), 4)
        if has_amount:
            if abs(round_money(float(merged['original_amount']), 4) - computed) > TOLERANCE:
                fail('expense_line_amount_conflict',
                     'original_amount 与 quantity×unit_rate 冲突: %.4f != %.4f'
                     % (float(merged['original_amount']), computed))
            original_amount = round_money(float(merged['original_amount']), 4)
        else:
            original_amount = computed
            merged['original_amount'] = computed
    else:
        original_amount = round_money(float(merged['original_amount']), 4)
    if original_amount <= 0:
        fail('expense_validation_error', 'original_amount 必须大于 0')
    original_currency = merged.get('original_currency_id')
    if original_currency in (None, ''):
        merged['original_currency_id'] = int(claim['currency_id'])
        original_currency = claim['currency_id']
    original_currency = int(original_currency)
    expense_date = str(merged.get('expense_date') or '')[:10]
    rate = fx_rate(ds, original_currency, claim.get('currency_id'), expense_date)
    if rate is None:
        exchange_rate = 0.0
        claim_amount = 0.0
    else:
        exchange_rate = round(float(rate), 12)
        claim_amount = round_money(original_amount * exchange_rate, 4)
    merged['original_amount'] = original_amount
    merged['exchange_rate'] = exchange_rate
    merged['claim_amount'] = claim_amount
    return merged


def _recompute_line_amounts(ds, claim: Dict[str, Any], line: Dict[str, Any]) -> Dict[str, Any]:
    normalized = _normalize_amounts(ds, claim, {}, existing=line)
    update_payload = {
        'original_amount': normalized['original_amount'],
        'original_currency_id': normalized['original_currency_id'],
        'exchange_rate': normalized['exchange_rate'],
        'claim_amount': normalized['claim_amount'],
        'approved_amount': normalized['claim_amount'],
        'short_paid_amount': 0,
    }
    update_row(ds, TABLE_LINE, int(line['id']), update_payload)
    return {**line, **update_payload}


def _insert_line(ds, claim: Dict[str, Any], data: Dict[str, Any], *,
                 line_no: Optional[int] = None, actor: Any = None) -> Dict[str, Any]:
    category_id = data.get('expense_category_id')
    if category_id in (None, ''):
        fail('expense_validation_error', 'expense_category_id 必填')
    if data.get('expense_date') in (None, ''):
        fail('expense_validation_error', 'expense_date 必填')
    funding_source = data.get('funding_source')
    if not funding_source:
        fail('expense_funding_source_required', 'funding_source 必填')
    if funding_source not in VALID_FUNDING_SOURCE:
        fail('expense_validation_error', 'funding_source 非法: %s' % funding_source)
    if data.get('corporate_card_transaction_id') not in (None, '') \
            and funding_source != 'corporate_card':
        fail('expense_validation_error',
             '关联公司卡流水的明细 funding_source 必须为 corporate_card')
    normalized = _normalize_amounts(ds, claim, data)
    if line_no in (None, ''):
        row = ds.execute(
            'SELECT COALESCE(MAX(line_no), 0) FROM expense_claim_lines '
            'WHERE claim_id = ? AND tenant_id = ?',
            (int(claim['id']), claim.get('tenant_id') or 1)).fetchone()
        line_no = int(row[0] or 0) + 1 if row else 1
    payload = {
        'claim_id': int(claim['id']),
        'line_no': int(line_no),
        'expense_category_id': int(category_id),
        'expense_date': str(data.get('expense_date'))[:10],
        'description': data.get('description'),
        'merchant_name': data.get('merchant_name'),
        'original_amount': normalized['original_amount'],
        'original_currency_id': normalized['original_currency_id'],
        'exchange_rate': normalized['exchange_rate'],
        'claim_amount': normalized['claim_amount'],
        'approved_amount': normalized['claim_amount'],
        'short_paid_amount': 0,
        'quantity': float(data['quantity']) if data.get('quantity') not in (None, '') else None,
        'unit': data.get('unit'),
        'unit_rate': float(data['unit_rate']) if data.get('unit_rate') not in (None, '') else None,
        'funding_source': funding_source,
        'source_type': data.get('source_type') or 'manual',
        'source_id': data.get('source_id'),
        'is_personal_expense': 1 if data.get('is_personal_expense') else 0,
        'is_prepaid': 1 if data.get('is_prepaid') else 0,
        'receipt_required': 1 if data.get('is_receipt_required', data.get('receipt_required', False)) else 0,
        'receipt_waived': 0,
        'receipt_status': 'missing',
        'receipt_attachment_id': int(data['receipt_attachment_id'])
        if data.get('receipt_attachment_id') not in (None, '') else None,
        'purpose': data.get('purpose'),
        'project_id': int(data['project_id']) if data.get('project_id') not in (None, '') else None,
        'project_task_id': int(data['project_task_id'])
        if data.get('project_task_id') not in (None, '') else None,
        'corporate_card_transaction_id': int(data['corporate_card_transaction_id'])
        if data.get('corporate_card_transaction_id') not in (None, '') else None,
        'policy_status': 'unchecked',
        'policy_snapshot': None,
        'line_status': data.get('line_status') or 'active',
        'itemization_parent_line_id': int(data['itemization_parent_line_id'])
        if data.get('itemization_parent_line_id') not in (None, '') else None,
    }
    line_id = insert_row(ds, TABLE_LINE, payload)
    line = _require_line(ds, line_id)
    if line.get('corporate_card_transaction_id') \
            and table_exists(ds, 'expense_card_transactions'):
        from meta.services.expense_card_service import sync_line_card_transaction
        sync_line_card_transaction(ds, line, actor=actor)
    if data.get('allocations'):
        _replace_line_allocations(ds, claim, line, data['allocations'], actor=actor)
    return _require_line(ds, line_id)


def add_claim_line(ds, claim_id: int, data: Dict[str, Any],
                   actor: Any = None) -> Dict[str, Any]:
    claim = _require_claim(ds, claim_id)
    if claim['status'] not in EDITABLE_STATUSES:
        fail('expense_claim_not_editable', '当前状态不可新增明细: %s' % claim['status'])
    with ds.transaction():
        line = _insert_line(ds, claim, data, actor=actor)
        _ensure_default_allocations(ds, claim)
        recalculate_claim_totals(ds, claim_id)
        audit(ds, 'expense_claim_line', line['id'], 'create', after=line, actor=actor)
    return get_claim(ds, claim_id)


def update_claim_line(ds, line_id: int, data: Dict[str, Any],
                      actor: Any = None) -> Dict[str, Any]:
    before = _require_line(ds, line_id)
    claim = _require_claim(ds, int(before['claim_id']))
    if claim['status'] not in EDITABLE_STATUSES:
        fail('expense_claim_not_editable', '当前状态不可修改明细: %s' % claim['status'])
    merged = dict(before)
    for key in ('expense_category_id', 'expense_date', 'description', 'merchant_name',
                'original_amount', 'original_currency_id', 'quantity', 'unit',
                'unit_rate', 'funding_source', 'source_type', 'source_id',
                'is_personal_expense', 'is_prepaid', 'receipt_attachment_id',
                'purpose', 'project_id', 'project_task_id',
                'corporate_card_transaction_id', 'line_status',
                'itemization_parent_line_id'):
        if key in data:
            merged[key] = data[key]
    if merged.get('corporate_card_transaction_id') not in (None, '') \
            and merged.get('funding_source') != 'corporate_card':
        fail('expense_validation_error',
             '关联公司卡流水的明细 funding_source 必须为 corporate_card')
    normalized = _normalize_amounts(ds, claim, {}, existing=merged)
    update_payload = {
        'expense_category_id': int(merged['expense_category_id']),
        'expense_date': str(merged.get('expense_date'))[:10],
        'description': merged.get('description'),
        'merchant_name': merged.get('merchant_name'),
        'original_amount': normalized['original_amount'],
        'original_currency_id': normalized['original_currency_id'],
        'exchange_rate': normalized['exchange_rate'],
        'claim_amount': normalized['claim_amount'],
        'approved_amount': normalized['claim_amount'],
        'short_paid_amount': 0,
        'quantity': float(merged['quantity']) if merged.get('quantity') not in (None, '') else None,
        'unit': merged.get('unit'),
        'unit_rate': float(merged['unit_rate']) if merged.get('unit_rate') not in (None, '') else None,
        'funding_source': merged.get('funding_source'),
        'source_type': merged.get('source_type') or 'manual',
        'source_id': merged.get('source_id'),
        'is_personal_expense': 1 if merged.get('is_personal_expense') else 0,
        'is_prepaid': 1 if merged.get('is_prepaid') else 0,
        'receipt_attachment_id': int(merged['receipt_attachment_id'])
        if merged.get('receipt_attachment_id') not in (None, '') else None,
        'purpose': merged.get('purpose'),
        'project_id': int(merged['project_id']) if merged.get('project_id') not in (None, '') else None,
        'project_task_id': int(merged['project_task_id'])
        if merged.get('project_task_id') not in (None, '') else None,
        'corporate_card_transaction_id': int(merged['corporate_card_transaction_id'])
        if merged.get('corporate_card_transaction_id') not in (None, '') else None,
        'line_status': merged.get('line_status') or 'active',
        'itemization_parent_line_id': int(merged['itemization_parent_line_id'])
        if merged.get('itemization_parent_line_id') not in (None, '') else None,
    }
    with ds.transaction():
        update_row(ds, TABLE_LINE, line_id, update_payload)
        updated_line = _require_line(ds, line_id)
        if table_exists(ds, 'expense_card_transactions'):
            from meta.services.expense_card_service import (
                _release_line_card_link, sync_line_card_transaction)
            old_txn = before.get('corporate_card_transaction_id')
            new_txn = updated_line.get('corporate_card_transaction_id')
            if old_txn not in (None, '') and (
                    new_txn in (None, '') or int(new_txn) != int(old_txn)):
                _release_line_card_link(ds, before, actor=actor)
            if new_txn not in (None, ''):
                sync_line_card_transaction(ds, updated_line, actor=actor)
        _rebalance_line_allocations(ds, _require_line(ds, line_id),
                                    normalized['claim_amount'])
        recalculate_claim_totals(ds, int(claim['id']))
        after = _require_line(ds, line_id)
        audit(ds, 'expense_claim_line', line_id, 'update', before=before, after=after,
              actor=actor)
    return get_claim(ds, int(claim['id']))


def delete_claim_line(ds, line_id: int, actor: Any = None) -> Dict[str, Any]:
    before = _require_line(ds, line_id)
    claim = _require_claim(ds, int(before['claim_id']))
    if claim['status'] not in EDITABLE_STATUSES:
        fail('expense_claim_not_editable', '当前状态不可删除明细: %s' % claim['status'])
    with ds.transaction():
        ds.execute('DELETE FROM expense_claim_allocations WHERE line_id = ? AND tenant_id = ?',
                   (int(line_id), claim.get('tenant_id') or 1))
        if before.get('corporate_card_transaction_id') \
                and table_exists(ds, 'expense_card_transactions'):
            from meta.services.expense_card_service import _release_line_card_link
            _release_line_card_link(ds, before, actor=actor)
        update_row(ds, TABLE_LINE, line_id, {'line_status': 'rejected'})
        recalculate_claim_totals(ds, int(claim['id']))
        audit(ds, 'expense_claim_line', line_id, 'delete', before=before, actor=actor)
    return get_claim(ds, int(claim['id']))


# ── 分摊 ──────────────────────────────────────────────────────────────────
def _default_allocation_payload(claim: Dict[str, Any], line: Dict[str, Any],
                                amount: Optional[float] = None) -> Dict[str, Any]:
    amount_value = round_money(
        amount if amount is not None else
        (line.get('approved_amount') if line.get('approved_amount') not in (None, '')
         else line.get('claim_amount')), 4)
    if line.get('project_id'):
        allocation_type = 'project'
    elif line.get('project_task_id'):
        allocation_type = 'project'
    else:
        allocation_type = 'org'
    return {
        'claim_id': int(claim['id']),
        'line_id': int(line['id']),
        'seq': 1,
        'allocation_type': allocation_type,
        'org_id': int(claim['org_id']) if claim.get('org_id') not in (None, '') else None,
        'project_id': line.get('project_id'),
        'project_task_id': line.get('project_task_id'),
        'allocated_amount': amount_value,
        'note': '默认分摊',
        'tenant_id': claim.get('tenant_id') or 1,
    }


def _ensure_default_allocations(ds, claim: Dict[str, Any]) -> None:
    for line in _claim_lines(ds, int(claim['id'])):
        if line.get('is_personal_expense'):
            continue
        if (line.get('line_status') or 'active') in ('rejected', 'returned'):
            continue
        existing = fetch_all(
            ds, 'SELECT id FROM %s WHERE line_id = ?' % TABLE_ALLOCATION,
            (int(line['id']),), TABLE_ALLOCATION)
        if existing:
            continue
        insert_row(ds, TABLE_ALLOCATION, _default_allocation_payload(claim, line))


def _rebalance_line_allocations(ds, line: Dict[str, Any], new_amount: float) -> None:
    line_id = int(line['id'])
    claim = _require_claim(ds, int(line['claim_id']))
    rows = fetch_all(
        ds, 'SELECT * FROM %s WHERE line_id = ? ORDER BY seq ASC' % TABLE_ALLOCATION,
        (line_id,), TABLE_ALLOCATION)
    new_amount = round_money(new_amount, 4)
    if not rows:
        if not line.get('is_personal_expense'):
            insert_row(ds, TABLE_ALLOCATION,
                       _default_allocation_payload(claim, line, new_amount))
        return
    if len(rows) == 1:
        update_row(ds, TABLE_ALLOCATION, int(rows[0]['id']),
                   {'allocated_amount': new_amount})
        return
    old_total = sum(float(row.get('allocated_amount') or 0) for row in rows)
    allocated_so_far = 0.0
    for index, row in enumerate(rows):
        if index == len(rows) - 1:
            share = round_money(new_amount - allocated_so_far, 4)
        elif old_total > 0:
            share = round_money(new_amount * float(row.get('allocated_amount') or 0) / old_total, 4)
        else:
            share = 0.0
        allocated_so_far = round_money(allocated_so_far + share, 4)
        update_row(ds, TABLE_ALLOCATION, int(row['id']), {'allocated_amount': share})


def _replace_line_allocations(ds, claim: Dict[str, Any], line: Dict[str, Any],
                              allocations: List[Dict[str, Any]],
                              actor: Any = None) -> None:
    target = line.get('approved_amount')
    if target in (None, ''):
        target = line.get('claim_amount') or 0
    total = round_money(sum(float(item.get('allocated_amount') or 0)
                            for item in allocations), 4)
    if abs(total - round_money(target, 4)) > TOLERANCE:
        fail('expense_allocation_sum_mismatch',
             '分摊合计 %.4f 必须等于明细可付金额 %.4f' % (total, float(target)))
    ds.execute('DELETE FROM expense_claim_allocations WHERE line_id = ? AND tenant_id = ?',
               (int(line['id']), claim.get('tenant_id') or 1))
    for seq, item in enumerate(allocations, start=1):
        allocation_type = item.get('allocation_type') or ('project' if item.get('project_id') else 'org')
        insert_row(ds, TABLE_ALLOCATION, {
            'claim_id': int(claim['id']),
            'line_id': int(line['id']),
            'seq': int(item.get('seq') or seq),
            'allocation_type': allocation_type,
            'org_id': int(item['org_id']) if item.get('org_id') not in (None, '')
            else int(claim['org_id']),
            'project_id': int(item['project_id']) if item.get('project_id') not in (None, '') else None,
            'project_task_id': int(item['project_task_id'])
            if item.get('project_task_id') not in (None, '') else None,
            'cost_center_code': item.get('cost_center_code'),
            'account_code': item.get('account_code'),
            'allocated_amount': round_money(item.get('allocated_amount'), 4),
            'note': item.get('note'),
            'tenant_id': claim.get('tenant_id') or 1,
        })
    audit(ds, 'expense_claim_allocation', line['id'], 'replace', after=allocations,
          actor=actor)


def save_line_allocations(ds, claim_id: int, line_id: int,
                          allocations: List[Dict[str, Any]],
                          actor: Any = None) -> Dict[str, Any]:
    claim = _require_claim(ds, claim_id)
    if claim['status'] not in EDITABLE_STATUSES:
        fail('expense_claim_not_editable', '当前状态不可修改分摊: %s' % claim['status'])
    line = _require_line(ds, line_id)
    if int(line['claim_id']) != int(claim_id):
        fail('expense_validation_error', '明细不属于该报销单')
    with ds.transaction():
        if not allocations:
            ds.execute(
                'DELETE FROM expense_claim_allocations WHERE line_id = ? AND tenant_id = ?',
                (int(line_id), claim.get('tenant_id') or 1))
            _ensure_default_allocations(ds, claim)
        else:
            _replace_line_allocations(ds, claim, line, allocations, actor=actor)
        audit(ds, 'expense_claim', claim_id, 'update_allocations', after=allocations,
              actor=actor)
    return get_claim(ds, claim_id)


def _apply_allocations_spec(ds, claim: Dict[str, Any],
                            allocations: List[Dict[str, Any]]) -> None:
    lines = _claim_lines(ds, int(claim['id']))
    by_id = {int(line['id']): line for line in lines}
    by_no = {int(line['line_no']): line for line in lines}
    grouped: Dict[int, List[Dict[str, Any]]] = {}
    for item in allocations:
        line = None
        if item.get('line_id') in by_id:
            line = by_id[int(item['line_id'])]
        elif item.get('line_no') in by_no:
            line = by_no[int(item['line_no'])]
        elif item.get('index') not in (None, ''):
            target_index = int(item['index'])
            if 1 <= target_index <= len(lines):
                line = lines[target_index - 1]
        if not line:
            fail('expense_validation_error', '分摊记录缺少有效 line_id/line_no/index')
        grouped.setdefault(int(line['id']), []).append(item)
    for line_id, items in grouped.items():
        _replace_line_allocations(ds, claim, by_id[line_id], items)


# ── 提交 / 撤回 / 审批 / 审计 ─────────────────────────────────────────────
def _refresh_line_amounts_for_submit(ds, claim: Dict[str, Any],
                                     lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    refreshed: List[Dict[str, Any]] = []
    for line in lines:
        if (line.get('line_status') or 'active') in ('rejected', 'returned'):
            refreshed.append(line)
            continue
        normalized = _normalize_amounts(ds, claim, {}, existing=line)
        update_payload = {
            'exchange_rate': normalized['exchange_rate'],
            'claim_amount': normalized['claim_amount'],
            'approved_amount': normalized['claim_amount'],
            'short_paid_amount': 0,
        }
        update_row(ds, TABLE_LINE, int(line['id']), update_payload)
        refreshed.append({**line, **update_payload})
    return refreshed


def _claim_audit_required(claim: Dict[str, Any]) -> bool:
    return bool(claim.get('audit_required') or claim.get('is_audit_required'))


def _approver_for_claim(ds, claim: Dict[str, Any]) -> Optional[str]:
    from meta.services.approval_workflow_service import resolve_approver
    return resolve_approver(ds, claim.get('requester_employee_id'))


def _create_approval_task(ds, claim: Dict[str, Any], actor: Any = None) -> Optional[str]:
    from meta.services import approval_workflow_service as approval_flow
    return approval_flow.create_approval_task(
        ds, 'expense_claim', int(claim['id']), actor=actor,
        origin_key='expense_claim:%s' % claim['id'])


def _close_approval_tasks(ds, claim_id: int, actor: Any = None) -> None:
    from meta.services import approval_workflow_service as approval_flow
    approval_flow.close_open_tasks(ds, 'expense_claim', int(claim_id), actor=actor)


def submit_claim(ds, claim_id: int, actor: Any = None) -> Dict[str, Any]:
    claim = _require_claim(ds, claim_id)
    if claim['status'] not in EDITABLE_STATUSES:
        fail('expense_invalid_status_transition',
             '状态非法跃迁: %s → submitted' % claim['status'])
    lines = _claim_lines(ds, claim_id)
    active_lines = [line for line in lines
                    if (line.get('line_status') or 'active') not in ('rejected', 'returned')]
    if not active_lines:
        fail('expense_line_required', '报销单至少需要一条有效明细')
    if not any(not line.get('is_personal_expense') for line in active_lines):
        fail('expense_line_required', '报销单至少需要一条非个人消费明细')
    currency_places(ds, claim.get('currency_id'))
    with ds.transaction():
        lines = _refresh_line_amounts_for_submit(ds, claim, lines)
        for refreshed_line in lines:
            if refreshed_line.get('is_personal_expense'):
                continue
            if (refreshed_line.get('line_status') or 'active') in ('rejected', 'returned'):
                continue
            target_amount = round_money(float(refreshed_line.get('claim_amount') or 0), 4)
            allocs = fetch_all(
                ds, 'SELECT allocated_amount FROM %s WHERE line_id = ?' % TABLE_ALLOCATION,
                (int(refreshed_line['id']),), TABLE_ALLOCATION)
            alloc_total = round_money(
                sum(float(item.get('allocated_amount') or 0) for item in allocs), 4)
            if not allocs or abs(alloc_total - target_amount) > TOLERANCE:
                _rebalance_line_allocations(ds, refreshed_line, target_amount)
        _ensure_default_allocations(ds, claim)
        policy_id, snapshot = build_policy_snapshot(
            ds, claim, lines, as_of=today_iso())
        audit_required = policy_requires_audit(ds, policy_id, snapshot)
        if _claim_audit_required(claim):
            audit_required = True
        submitted_at = now_iso()
        _set_claim_status(
            ds, claim_id, int(claim.get('version') or 0), 'submitted',
            extra={'policy_id': policy_id,
                   'policy_snapshot': dumps_json(snapshot),
                   'submitted_at': submitted_at,
                   'audit_required': 1 if audit_required else 0},
            allowed_from=list(EDITABLE_STATUSES))
        claim = _require_claim(ds, claim_id)
        result = evaluate_claim_compliance(
            ds, claim, lines, snapshot=snapshot, persist=True, actor=actor)
        if result.get('blocked'):
            blocking = [f for f in result.get('findings') or []
                        if f.get('status') == 'open' and f.get('severity') == 'block']
            if any(f.get('finding_type') == 'budget_exceeded' for f in blocking):
                fail('expense_budget_exceeded',
                     '预算不足，禁止提交（%d 项）' % len(blocking),
                     422, data={'findings': blocking})
            fail('expense_policy_blocked',
                 '存在阻断级合规发现，禁止提交（%d 项）' % len(blocking),
                 422, data={'findings': blocking})
        recalculate_claim_totals(ds, claim_id)
        claim = _require_claim(ds, claim_id)
        from meta.services.expense_ai_review_service import evaluate_automation
        automation = evaluate_automation(
            ds, claim, findings=result.get('findings') or [])
        automation_handled = False
        if automation.get('eligible') and automation.get('mode') in ('half_auto', 'full_auto'):
            if automation.get('audit_required'):
                _set_claim_status(
                    ds, claim_id, int(claim.get('version') or 0), 'audit_pending',
                    extra={'approval_status': 'approved',
                           'audit_status': 'in_review',
                           'audit_required': 1},
                    allowed_from=['submitted'])
            else:
                _finalize_approved(ds, claim, actor=actor)
            from meta.services.automation_governance_service import (
                AutomationGovernanceService,
            )
            AutomationGovernanceService(ds, object_type='expense_claim').record_decision(
                object_id=claim_id,
                result=automation,
                sampled=bool(automation.get('sampled')),
                input_snapshot=automation.get('input_snapshot') or {},
                rule_hits=automation.get('rule_hits') or [],
                actor=actor or 'automation',
                extra={'findings': [f.get('finding_code') for f in
                                    result.get('findings') or []]})
            emit_event(ds, 'expense_claim.automation_decided', 'expense_claim',
                       claim_id, automation)
            automation_handled = True
        if not automation_handled:
            approver = _approver_for_claim(ds, claim)
            task_id = None
            if approver:
                task_id = _create_approval_task(ds, claim, actor=actor)
            if approver:
                _set_claim_status(
                    ds, claim_id, int(claim.get('version') or 0), 'pending_approval',
                    extra={'approval_status': 'pending'},
                    allowed_from=['submitted'])
            elif audit_required:
                _set_claim_status(
                    ds, claim_id, int(claim.get('version') or 0), 'audit_pending',
                    extra={'approval_status': 'not_required', 'audit_status': 'in_review'},
                    allowed_from=['submitted'])
            else:
                _finalize_approved(ds, claim, actor=actor)
        after = get_claim(ds, claim_id)
        audit(ds, 'expense_claim', claim_id, 'submit', before=claim, after=after,
              actor=actor)
        emit_event(ds, 'expense_claim.submitted', 'expense_claim', claim_id,
                   {'policy_id': policy_id, 'audit_required': audit_required,
                    'findings': result.get('violations', 0)})
    return get_claim(ds, claim_id)


def withdraw_claim(ds, claim_id: int, reason: Optional[str] = None,
                   actor: Any = None) -> Dict[str, Any]:
    claim = _require_claim(ds, claim_id)
    if claim['status'] not in ('submitted', 'pending_approval'):
        fail('expense_invalid_status_transition',
             '状态非法跃迁: %s → withdrawn' % claim['status'])
    with ds.transaction():
        _close_approval_tasks(ds, claim_id, actor=actor)
        _set_claim_status(
            ds, claim_id, int(claim.get('version') or 0), 'withdrawn',
            extra={'approval_status': 'withdrawn'},
            allowed_from=['submitted', 'pending_approval'])
        after = get_claim(ds, claim_id)
        audit(ds, 'expense_claim', claim_id, 'withdraw', before=claim, after=after,
              actor=actor, reason=reason)
        emit_event(ds, 'expense_claim.withdrawn', 'expense_claim', claim_id,
                   {'reason': reason})
    return get_claim(ds, claim_id)


def return_claim(ds, claim_id: int, reason: Optional[str] = None,
                 actor: Any = None) -> Dict[str, Any]:
    claim = _require_claim(ds, claim_id)
    if claim['status'] not in ('pending_approval', 'audit_pending'):
        fail('expense_invalid_status_transition',
             '状态非法跃迁: %s → returned' % claim['status'])
    with ds.transaction():
        _close_approval_tasks(ds, claim_id, actor=actor)
        extra = {'approval_status': 'not_required'}
        if claim['status'] == 'audit_pending':
            extra['audit_status'] = 'pending'
        _set_claim_status(
            ds, claim_id, int(claim.get('version') or 0), 'returned',
            extra=extra, allowed_from=['pending_approval', 'audit_pending'])
        after = get_claim(ds, claim_id)
        audit(ds, 'expense_claim', claim_id, 'return', before=claim, after=after,
              actor=actor, reason=reason)
        emit_event(ds, 'expense_claim.returned', 'expense_claim', claim_id,
                   {'reason': reason})
    return get_claim(ds, claim_id)


def reject_claim(ds, claim_id: int, reason: Optional[str] = None,
                 actor: Any = None) -> Dict[str, Any]:
    claim = _require_claim(ds, claim_id)
    if claim['status'] not in ('pending_approval', 'audit_pending'):
        fail('expense_invalid_status_transition',
             '状态非法跃迁: %s → rejected' % claim['status'])
    with ds.transaction():
        _close_approval_tasks(ds, claim_id, actor=actor)
        _set_claim_status(
            ds, claim_id, int(claim.get('version') or 0), 'rejected',
            extra={'approval_status': 'rejected'},
            allowed_from=['pending_approval', 'audit_pending'])
        after = get_claim(ds, claim_id)
        audit(ds, 'expense_claim', claim_id, 'reject', before=claim, after=after,
              actor=actor, reason=reason)
        emit_event(ds, 'expense_claim.rejected', 'expense_claim', claim_id,
                   {'reason': reason})
    return get_claim(ds, claim_id)


def _check_sod(ds, claim: Dict[str, Any], actor: Any) -> None:
    from meta.services.sod_service import assert_separated
    assert_separated(
        ds, subject_employee_id=claim.get('requester_employee_id'), actor=actor,
        rule_code='expense_claim_approver_not_requester',
        error_code='expense_sod_violation',
        message='报销人与审批/审计人不可为同一人',
        enforce_param='expense_sod_enforce', default_enforce=True,
        error_cls=ExpenseError)


def _finalize_approved(ds, claim: Dict[str, Any], actor: Any = None) -> Dict[str, Any]:
    claim_id = int(claim['id'])
    recalculate_claim_totals(ds, claim_id)
    current = _require_claim(ds, claim_id)
    net_payable = round_money(float(current.get('net_payable_amount') or 0), 4)
    card_payable = round_money(float(current.get('card_issuer_payable_amount') or 0), 4)
    audit_status = 'completed' if _claim_audit_required(current) else 'waived'
    _set_claim_status(
        ds, claim_id, int(current.get('version') or 0), 'approved',
        extra={'approved_at': now_iso(), 'approval_status': 'approved',
               'audit_status': audit_status},
        allowed_from=[current['status']])
    current = _require_claim(ds, claim_id)
    audit(ds, 'expense_claim', claim_id, 'approve', after=current, actor=actor)
    emit_event(ds, 'expense_claim.approved', 'expense_claim', claim_id,
               {'net_payable_amount': net_payable,
                'card_issuer_payable_amount': card_payable})
    if net_payable <= 0.005 and card_payable <= 0.005:
        _set_claim_status(
            ds, claim_id, int(current.get('version') or 0), 'paid',
            extra={'paid_at': now_iso()}, allowed_from=['approved'])
        audit(ds, 'expense_claim', claim_id, 'paid_without_payment',
              after=_require_claim(ds, claim_id), actor=actor)
        emit_event(ds, 'expense_claim.paid', 'expense_claim', claim_id,
                   {'zero_payable': True})
    else:
        from meta.services.expense_payment_service import generate_claim_payments
        generate_claim_payments(ds, claim_id, actor=actor)
    return get_claim(ds, claim_id)


def approve_claim(ds, claim_id: int, comment: Optional[str] = None,
                  actor: Any = None) -> Dict[str, Any]:
    claim = _require_claim(ds, claim_id)
    if claim['status'] != 'pending_approval':
        fail('expense_invalid_status_transition',
             '状态非法跃迁: %s → approve' % claim['status'])
    _check_sod(ds, claim, actor)
    with ds.transaction():
        _close_approval_tasks(ds, claim_id, actor=actor)
        if _claim_audit_required(claim):
            _set_claim_status(
                ds, claim_id, int(claim.get('version') or 0), 'audit_pending',
                extra={'approval_status': 'approved', 'audit_status': 'in_review'},
                allowed_from=['pending_approval'])
            audit(ds, 'expense_claim', claim_id, 'approve', before=claim,
                  after=_require_claim(ds, claim_id), actor=actor, reason=comment)
        else:
            _finalize_approved(ds, claim, actor=actor)
        emit_event(ds, 'expense_claim.approval_decision', 'expense_claim', claim_id,
                   {'decision': 'approve', 'comment': comment})
    return get_claim(ds, claim_id)


def approval_decision(ds, claim_id: int, decision: str = 'approve',
                      comment: Optional[str] = None,
                      actor: Any = None) -> Dict[str, Any]:
    decision = str(decision or 'approve').lower()
    if decision in ('approve', 'approved'):
        return approve_claim(ds, claim_id, comment=comment, actor=actor)
    if decision in ('reject', 'rejected'):
        return reject_claim(ds, claim_id, reason=comment, actor=actor)
    if decision in ('return', 'returned'):
        return return_claim(ds, claim_id, reason=comment, actor=actor)
    fail('expense_validation_error', '未知审批决策: %s' % decision)


def audit_actions(ds, claim_id: int, action: str, *, line_id: Any = None,
                  finding_id: Any = None, amount: Any = None,
                  reason: Optional[str] = None, actor: Any = None) -> Dict[str, Any]:
    claim = _require_claim(ds, claim_id)
    if claim['status'] != 'audit_pending':
        fail('expense_invalid_status_transition',
             '仅待审计报销单可执行审计动作，当前状态: %s' % claim['status'])
    _check_sod(ds, claim, actor)
    action_norm = str(action or '').strip().lower()
    with ds.transaction():
        if action_norm in ('waive_receipt', 'waive'):
            target_finding_id = finding_id
            if target_finding_id in (None, '') and line_id not in (None, ''):
                rows = fetch_all(
                    ds,
                    "SELECT * FROM %s WHERE claim_id = ? AND line_id = ? "
                    "AND status = 'open' AND finding_type IN ('receipt_missing','receipt_invalid') "
                    "ORDER BY id ASC LIMIT 1" % TABLE_FINDING,
                    (int(claim_id), int(line_id)), TABLE_FINDING)
                if rows:
                    target_finding_id = rows[0]['id']
            if target_finding_id in (None, ''):
                fail('expense_finding_not_found', '未找到可豁免的票据发现')
            finding = get_finding(ds, int(target_finding_id))
            if int(finding['claim_id']) != int(claim_id):
                fail('expense_validation_error', '发现不属于该报销单')
            resolve_finding(ds, int(target_finding_id), 'waive', reason=reason, actor=actor)
            audit(ds, 'expense_claim', claim_id, 'audit_waive_receipt',
                  before=claim, after=_require_claim(ds, claim_id), actor=actor,
                  reason=reason)
        elif action_norm in ('adjust_amount', 'short_pay'):
            if line_id in (None, ''):
                fail('expense_validation_error', 'adjust_amount/short_pay 需要 line_id')
            if amount in (None, ''):
                fail('expense_validation_error', '缺少 amount')
            line = _require_line(ds, int(line_id))
            if int(line['claim_id']) != int(claim_id):
                fail('expense_validation_error', '明细不属于该报销单')
            claimed = round_money(float(line.get('claim_amount') or 0), 4)
            amount_value = round_money(float(amount), 4)
            if action_norm == 'adjust_amount':
                if amount_value < 0 or amount_value > claimed + TOLERANCE:
                    fail('expense_line_invalid_approved_amount',
                         'approved_amount 必须在 0~%.4f 之间' % claimed)
                new_approved = amount_value
                line_status = 'adjusted' if new_approved != claimed else 'active'
            else:
                if amount_value < 0 or amount_value > claimed + TOLERANCE:
                    fail('expense_line_invalid_approved_amount',
                         '少付金额必须在 0~%.4f 之间' % claimed)
                new_approved = round_money(claimed - amount_value, 4)
                line_status = 'short_paid' if new_approved != claimed else 'active'
            short_paid = round_money(claimed - new_approved, 4)
            update_row(ds, TABLE_LINE, int(line['id']), {
                'approved_amount': new_approved,
                'short_paid_amount': short_paid,
                'line_status': line_status,
            })
            _rebalance_line_allocations(ds, _require_line(ds, int(line['id'])), new_approved)
            recalculate_claim_totals(ds, claim_id)
            if short_paid > 0:
                for finding in fetch_all(
                        ds, "SELECT * FROM %s WHERE claim_id = ? AND line_id = ? "
                            "AND status = 'open' AND severity = 'short_pay'" % TABLE_FINDING,
                        (int(claim_id), int(line['id'])), TABLE_FINDING):
                    resolve_finding(ds, int(finding['id']), 'resolve',
                                    reason=reason or '审计少付处理', actor=actor)
            audit(ds, 'expense_claim_line', int(line['id']), 'audit_' + action_norm,
                  before=line, after=_require_line(ds, int(line['id'])), actor=actor,
                  reason=reason)
        elif action_norm == 'return':
            if not str(reason or '').strip():
                fail('expense_validation_error', '退回必须填写原因')
            _close_approval_tasks(ds, claim_id, actor=actor)
            _set_claim_status(
                ds, claim_id, int(claim.get('version') or 0), 'returned',
                extra={'audit_status': 'pending'},
                allowed_from=['audit_pending'])
            audit(ds, 'expense_claim', claim_id, 'audit_return', before=claim,
                  after=_require_claim(ds, claim_id), actor=actor, reason=reason)
        elif action_norm == 'reject':
            if not str(reason or '').strip():
                fail('expense_validation_error', '拒绝必须填写原因')
            _close_approval_tasks(ds, claim_id, actor=actor)
            _set_claim_status(
                ds, claim_id, int(claim.get('version') or 0), 'rejected',
                extra={'audit_status': 'completed'},
                allowed_from=['audit_pending'])
            audit(ds, 'expense_claim', claim_id, 'audit_reject', before=claim,
                  after=_require_claim(ds, claim_id), actor=actor, reason=reason)
        elif action_norm in ('approve', 'approve_after_audit'):
            blocking = open_blocking_findings(ds, claim_id)
            if blocking:
                fail('expense_audit_open_findings',
                     '仍有阻断级发现未处理（%d 项），不可批准' % len(blocking),
                     422, data={'findings': blocking})
            _finalize_approved(ds, claim, actor=actor)
            audit(ds, 'expense_claim', claim_id, 'audit_approve',
                  after=_require_claim(ds, claim_id), actor=actor, reason=reason)
        else:
            fail('expense_validation_error', '未知审计动作: %s' % action)
        emit_event(ds, 'expense_claim.audit_action', 'expense_claim', claim_id,
                   {'action': action_norm, 'line_id': line_id,
                    'finding_id': finding_id, 'amount': amount,
                    'reason': reason})
    return get_claim(ds, claim_id)


def recheck_claim(ds, claim_id: int, actor: Any = None) -> Dict[str, Any]:
    claim = _require_claim(ds, claim_id)
    if claim['status'] in ('draft', 'returned'):
        fail('expense_invalid_status_transition', '草稿/退回状态请提交时校验')
    snapshot = parse_json(claim.get('policy_snapshot'), None)
    if not snapshot:
        _pid, snapshot = build_policy_snapshot(
            ds, claim, _claim_lines(ds, claim_id), as_of=today_iso())
    with ds.transaction():
        lines = _claim_lines(ds, claim_id)
        result = evaluate_claim_compliance(
            ds, claim, lines, snapshot=snapshot, persist=True, actor=actor)
        recalculate_claim_totals(ds, claim_id)
        audit(ds, 'expense_claim', claim_id, 'recheck',
              after={'findings': len(result.get('findings') or []),
                     'blocked': result.get('blocked')}, actor=actor)
        emit_event(ds, 'expense_claim.rechecked', 'expense_claim', claim_id,
                   {'blocked': result.get('blocked')})
    claim = get_claim(ds, claim_id)
    claim['compliance'] = {
        'blocked': bool(result.get('blocked')),
        'findings': result.get('findings') or [],
    }
    return claim


def ai_review_claim(ds, claim_id: int, actor: Any = None) -> Dict[str, Any]:
    """AI 辅助审核（委托 expense_ai_review_service：只写 source=ai 建议、不改状态）。"""
    from meta.services import expense_ai_review_service as ai_svc
    result = ai_svc.suggest_claim_review(ds, claim_id, actor=actor)
    claim = get_claim(ds, claim_id)
    claim['ai_suggestions'] = result.get('suggestions') or []
    return claim


def delete_draft_claim(ds, claim_id: int, actor: Any = None) -> Dict[str, Any]:
    """自助删除草稿：仅 draft 可取消（逻辑取消 + 状态取消，不物理删历史）。"""
    claim = _require_claim(ds, claim_id)
    if claim['status'] != 'draft':
        fail('expense_claim_not_editable', '仅草稿报销单可删除')
    with ds.transaction():
        _set_claim_status(
            ds, claim_id, int(claim.get('version') or 0), 'cancelled',
            allowed_from=['draft'])
        audit(ds, 'expense_claim', claim_id, 'delete', before=claim,
              after=_require_claim(ds, claim_id), actor=actor)
        emit_event(ds, 'expense_claim.cancelled', 'expense_claim', claim_id,
                   {'reason': 'draft_deleted'})
    return {'id': int(claim_id), 'status': 'cancelled'}


def bind_receipt(ds, claim_id: int, line_id: int, attachment_id: int,
                 actor: Any = None) -> Dict[str, Any]:
    """绑定既有附件为票据（写 attachment_links + 行指针，不重复存文件）。"""
    claim = _require_claim(ds, claim_id)
    if claim['status'] not in EDITABLE_STATUSES:
        fail('expense_claim_not_editable', '当前状态不可绑定票据: %s' % claim['status'])
    line = _require_line(ds, line_id)
    if int(line['claim_id']) != int(claim_id):
        fail('expense_validation_error', '明细不属于该报销单')
    if attachment_id in (None, '') or int(attachment_id) <= 0:
        fail('expense_validation_error', 'attachment_id 必填')
    attachment_id = int(attachment_id)
    if table_exists(ds, 'attachments'):
        row = fetch_one(ds, 'SELECT id FROM attachments WHERE id = ?',
                        (attachment_id,), 'attachments')
        if not row:
            fail('expense_validation_error', '附件不存在: %s' % attachment_id, 404)
    else:
        fail('expense_validation_error', '附件域未初始化', 503)
    with ds.transaction():
        update_row(ds, TABLE_LINE, line_id, {'receipt_attachment_id': attachment_id})
        if table_exists(ds, 'attachment_links'):
            existing = fetch_one(
                ds,
                "SELECT id FROM attachment_links WHERE attachment_id = ? "
                "AND target_type = 'expense_claim_line' AND target_id = ? LIMIT 1",
                (attachment_id, int(line_id)), 'attachment_links')
            if not existing:
                link_payload = {
                    'attachment_id': attachment_id,
                    'target_type': 'expense_claim_line',
                    'target_id': int(line_id),
                }
                if has_column(ds, 'attachment_links', 'status'):
                    link_payload['status'] = 'active'
                insert_row(ds, 'attachment_links', link_payload)
            elif has_column(ds, 'attachment_links', 'status'):
                update_row(ds, 'attachment_links', int(existing['id']),
                           {'status': 'active'})
        reproject_claim_projections(ds, claim_id)
        audit(ds, 'expense_claim_line', line_id, 'bind_receipt',
              after={'receipt_attachment_id': attachment_id}, actor=actor)
        emit_event(ds, 'expense_claim.receipt_bound', 'expense_claim_line', line_id,
                   {'claim_id': int(claim_id), 'attachment_id': attachment_id})
    return get_claim(ds, claim_id)


def close_claim(ds, claim_id: int, actor: Any = None) -> Dict[str, Any]:
    claim = _require_claim(ds, claim_id)
    if claim['status'] != 'paid':
        fail('expense_invalid_status_transition',
             '仅已付款报销单可关闭，当前状态: %s' % claim['status'])
    with ds.transaction():
        _set_claim_status(
            ds, claim_id, int(claim.get('version') or 0), 'closed',
            extra={'closed_at': now_iso()}, allowed_from=['paid'])
        audit(ds, 'expense_claim', claim_id, 'close', before=claim,
              after=_require_claim(ds, claim_id), actor=actor)
        emit_event(ds, 'expense_claim.closed', 'expense_claim', claim_id, {})
    return get_claim(ds, claim_id)


def mark_claim_paid_if_settled(ds, claim_id: int, actor: Any = None) -> bool:
    """付款回执/零应付后：全部应付结清则推进 ready_for_payment → paid。"""
    claim = _require_claim(ds, claim_id)
    if claim['status'] not in ('ready_for_payment', 'approved'):
        return False
    payments = _claim_payments(ds, claim_id) if table_exists(ds, 'expense_payments') else []
    outstanding = [p for p in payments if p.get('status') not in ('paid', 'cancelled', 'failed')]
    if outstanding:
        return False
    if not payments and claim['status'] == 'approved':
        return False
    if claim['status'] != 'ready_for_payment':
        return False
    with ds.transaction():
        recalculate_claim_totals(ds, claim_id)
        current = _require_claim(ds, claim_id)
        _set_claim_status(
            ds, claim_id, int(current.get('version') or 0), 'paid',
            extra={'paid_at': now_iso()}, allowed_from=['ready_for_payment'])
        audit(ds, 'expense_claim', claim_id, 'paid',
              after=_require_claim(ds, claim_id), actor=actor)
        emit_event(ds, 'expense_claim.paid', 'expense_claim', claim_id,
                   {'zero_payable': False})
    return True


# ── action_runtime handlers ───────────────────────────────────────────────
from meta.core.action_handler import (
    resolve_actor as _handler_actor,
    run_handler as _run_handler,
)


def _params_claim_id(params: Dict[str, Any], context: Optional[Dict[str, Any]]) -> int:
    params = params or {}
    claim_id = params.get('id') or params.get('claim_id') or params.get('record_id')
    if claim_id in (None, '') and context:
        claim_id = context.get('record_id') or (context.get('record') or {}).get('id')
    if claim_id in (None, ''):
        fail('expense_validation_error', '缺少报销单 id')
    return int(claim_id)


def submit_claim_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: submit_claim(ds, _params_claim_id(p, c),
                                      actor=_handler_actor(c)),
        params, context)


def withdraw_claim_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: withdraw_claim(ds, _params_claim_id(p, c),
                                        reason=p.get('reason'),
                                        actor=_handler_actor(c)),
        params, context)


def return_claim_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: return_claim(ds, _params_claim_id(p, c),
                                      reason=p.get('reason'),
                                      actor=_handler_actor(c)),
        params, context)


def reject_claim_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: reject_claim(ds, _params_claim_id(p, c),
                                      reason=p.get('reason'),
                                      actor=_handler_actor(c)),
        params, context)


def approval_decision_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: approval_decision(
            ds, _params_claim_id(p, c),
            decision=p.get('decision') or p.get('action') or 'approve',
            comment=p.get('comment') or p.get('reason'),
            actor=_handler_actor(c)),
        params, context)


def audit_actions_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: audit_actions(
            ds, _params_claim_id(p, c),
            action=p.get('action'),
            line_id=p.get('line_id'), finding_id=p.get('finding_id'),
            amount=p.get('amount'), reason=p.get('reason'),
            actor=_handler_actor(c)),
        params, context)


def recheck_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: recheck_claim(ds, _params_claim_id(p, c),
                                       actor=_handler_actor(c)),
        params, context)


def ai_review_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: ai_review_claim(ds, _params_claim_id(p, c),
                                         actor=_handler_actor(c)),
        params, context)
