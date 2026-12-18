# -*- coding: utf-8 -*-
"""[财务费控 P0 2026-12-18] 费用控制自定义 API（/api/v1/expenses/*）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §8
口径:
  · 成功信封 ok(...)；错误信封 error_response(message, code=..., status=...)；
  · 管理/审计接口装配 expense_bp，自助接口装配 self_expense_bp（/api/v1/self/expenses/*）；
  · 所有权限码为 canonical `{bo}:{action}`，引用即声明（由 YAML authorization 统一登记）；
  · 自助接口身份统一由 employee_self_service_service.resolve_self_context 解析，
    不信任请求参数中的 employee_id（越权一律 404/403）。
"""
from __future__ import annotations

from functools import wraps
from typing import Any, Dict, List, Optional

from flask import Blueprint, g, request

from meta.api._response_contract import error_response, ok
from meta.api.decorators import require_action_permission, require_permission
from meta.services.auth_middleware import login_required

expense_bp = Blueprint('expense', __name__)
self_expense_bp = Blueprint('expense_self', __name__)

_data_source = None

def init_expense_api(data_source=None) -> None:
    global _data_source
    _data_source = data_source


def _get_data_source():
    if _data_source is not None:
        return _data_source
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _actor(ds) -> Dict[str, Any]:
    user = getattr(g, 'current_user', None) or {}
    if not isinstance(user, dict):
        user = {}
    user_id = user.get('user_id')
    party_id = user.get('party_id')
    employee_id = user.get('employee_id')
    if party_id in (None, '') and user_id not in (None, ''):
        try:
            rows = list(ds.query(
                'SELECT id, party_id FROM users WHERE id = ? LIMIT 1',
                (int(user_id),)))
            if rows:
                party_id = rows[0].get('party_id')
        except Exception:  # noqa: BLE001
            party_id = None
    return {'user_id': user_id, 'party_id': party_id,
            'employee_id': employee_id, 'user': user}


def _handle(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        from meta.core.domain_error import DomainError
        from meta.services.employee_self_service_service import SelfServiceError
        from meta.services.expense_common import ExpenseError
        try:
            return fn(*args, **kwargs)
        except ExpenseError as exc:
            return error_response(exc.message, code=exc.code,
                                  status=exc.http_status)
        except DomainError as exc:
            return error_response(exc.message, code=exc.code,
                                  status=exc.http_status)
        except SelfServiceError as exc:
            return error_response(str(exc), code=exc.code, status=exc.http_status)
        except ValueError as exc:
            return error_response(str(exc), code='expense_validation_error', status=422)

    return wrapper


def _body() -> Dict[str, Any]:
    return request.get_json(silent=True) or {}


def _int_arg(name: str) -> Optional[int]:
    value = request.args.get(name)
    if value in (None, ''):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _page_args():
    page = max(1, _int_arg('page') or 1)
    page_size = _int_arg('page_size') or 20
    page_size = max(1, min(200, page_size))
    return page, page_size


def _paginate(items: List[Dict[str, Any]], page: int, page_size: int) -> Dict[str, Any]:
    total = len(items)
    start = (page - 1) * page_size
    return {
        'items': items[start:start + page_size],
        'total': total,
        'page': page,
        'page_size': page_size,
    }


def _self_context(ds, *, allow_terminated: bool = False) -> Dict[str, Any]:
    from meta.services.employee_self_service_service import resolve_self_context
    user = _actor(ds)
    if user.get('user_id') in (None, ''):
        from meta.services.expense_common import fail
        fail('expense_permission_denied', '未登录', 401)
    ctx = resolve_self_context(ds, int(user['user_id']), allow_terminated=allow_terminated)
    return {
        'user_id': ctx.user_id,
        'party_id': ctx.party_id,
        'employee_id': ctx.employee_id,
        'org_id': getattr(ctx, 'org_id', None),
        'org_unit_id': getattr(ctx, 'org_unit_id', None),
        'position': getattr(ctx, 'position', None),
        'job_grade': getattr(ctx, 'job_grade', None),
        'manager_employee_id': getattr(ctx, 'manager_employee_id', None),
    }


def _ensure_claim_owner(claim: Dict[str, Any], ctx: Dict[str, Any]) -> None:
    from meta.services.expense_common import fail
    if int(claim.get('requester_employee_id') or 0) != int(ctx['employee_id']):
        fail('expense_claim_not_found', '报销单不存在', 404)


def _ensure_claim_visible(ds, claim: Dict[str, Any], ctx: Dict[str, Any]) -> None:
    """主管可读本组织下属，审计/财务需额外权限（由路由权限 + 数据范围兜底）。"""
    if int(claim.get('requester_employee_id') or 0) == int(ctx['employee_id']):
        return
    user = getattr(g, 'current_user', None) or {}
    permissions = set(user.get('permissions') or [])
    if permissions & {'expense_claim:audit', 'expense_claim:approve', 'expense_claim:recheck'}:
        return
    manager_id = ctx.get('manager_employee_id')
    if manager_id and int(manager_id) == int(claim.get('requester_employee_id') or 0):
        return
    # 同组织主管/财务可读
    if ctx.get('org_id') and int(ctx['org_id']) == int(claim.get('org_id') or 0) \
            and permissions & {'expense_claim:approve', 'expense_payment:read'}:
        return
    from meta.services.expense_common import fail
    fail('expense_permission_denied', '无权查看该报销单', 403)


# ══════════════════════════════════════════════════════════════════════════
# 管理 / 财务 / 审计 API — /api/v1/expenses/*
# ══════════════════════════════════════════════════════════════════════════
@expense_bp.route('/api/v1/expenses/categories', methods=['GET'])
@login_required
@require_permission('expense_category:read')
@_handle
def get_categories():
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    items = svc.list_categories(
        ds, status=request.args.get('status') or None,
        keyword=request.args.get('keyword') or None,
        include_inactive=(request.args.get('include_inactive') == '1'))
    return ok({'items': items, 'total': len(items)})


@expense_bp.route('/api/v1/expenses/categories', methods=['POST'])
@login_required
@require_permission('expense_category:create')
@_handle
def post_category():
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    result = svc.create_category(ds, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/categories/<int:category_id>', methods=['PATCH'])
@login_required
@require_permission('expense_category:update')
@_handle
def patch_category(category_id: int):
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    result = svc.update_category(ds, category_id, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/categories/<int:category_id>', methods=['DELETE'])
@login_required
@require_permission('expense_category:delete')
@_handle
def delete_category(category_id: int):
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    result = svc.delete_category(ds, category_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


# ── 政策与规则 ────────────────────────────────────────────────────────────
@expense_bp.route('/api/v1/expenses/policies', methods=['GET'])
@login_required
@require_permission('expense_policy:read')
@_handle
def get_policies():
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    items = svc.list_policies(
        ds, status=request.args.get('status') or None,
        keyword=request.args.get('keyword') or None,
        with_rules=(request.args.get('with_rules') == '1'))
    return ok({'items': items, 'total': len(items)})


@expense_bp.route('/api/v1/expenses/policies', methods=['POST'])
@login_required
@require_permission('expense_policy:create')
@_handle
def post_policy():
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.create_policy(ds, body, actor=_actor(ds), rules=body.get('rules'))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/policies/<int:policy_id>', methods=['GET'])
@login_required
@require_permission('expense_policy:read')
@_handle
def get_policy(policy_id: int):
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    return ok(svc.get_policy(ds, policy_id))


@expense_bp.route('/api/v1/expenses/policies/<int:policy_id>', methods=['PATCH'])
@login_required
@require_permission('expense_policy:update')
@_handle
def patch_policy(policy_id: int):
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    result = svc.update_policy(ds, policy_id, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/policies/<int:policy_id>', methods=['DELETE'])
@login_required
@require_permission('expense_policy:delete')
@_handle
def delete_policy(policy_id: int):
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    result = svc.delete_policy(ds, policy_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/policies/<int:policy_id>/activate',
                  methods=['POST'])
@login_required
@require_action_permission('expense_policy.activate')
@_handle
def post_activate_policy(policy_id: int):
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    result = svc.activate_policy(ds, policy_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/policies/<int:policy_id>/retire',
                  methods=['POST'])
@login_required
@require_action_permission('expense_policy.retire')
@_handle
def post_retire_policy(policy_id: int):
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    result = svc.retire_policy(ds, policy_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/policies/<int:policy_id>/rules',
                  methods=['GET'])
@login_required
@require_permission('expense_policy_rule:read')
@_handle
def get_policy_rules(policy_id: int):
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    svc.get_policy(ds, policy_id, with_rules=False)
    items = svc.list_rules(ds, policy_id)
    return ok({'items': items, 'total': len(items)})


@expense_bp.route('/api/v1/expenses/policies/<int:policy_id>/rules',
                  methods=['POST'])
@login_required
@require_permission('expense_policy_rule:create')
@_handle
def post_policy_rule(policy_id: int):
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    result = svc.create_rule(ds, policy_id, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/policies/<int:policy_id>/rules/<int:rule_id>',
                  methods=['PATCH'])
@login_required
@require_permission('expense_policy_rule:update')
@_handle
def patch_policy_rule(policy_id: int, rule_id: int):
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    rule = svc.get_rule(ds, rule_id)
    if int(rule['policy_id']) != int(policy_id):
        from meta.services.expense_common import fail
        fail('expense_policy_rule_in_use', '规则不属于该政策')
    result = svc.update_rule(ds, rule_id, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/policies/<int:policy_id>/rules/<int:rule_id>',
                  methods=['DELETE'])
@login_required
@require_permission('expense_policy_rule:delete')
@_handle
def delete_policy_rule(policy_id: int, rule_id: int):
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    rule = svc.get_rule(ds, rule_id)
    if int(rule['policy_id']) != int(policy_id):
        from meta.services.expense_common import fail
        fail('expense_policy_rule_in_use', '规则不属于该政策')
    result = svc.delete_rule(ds, rule_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


# ── 报销单（管理 / 审批 / 审计） ─────────────────────────────────────────
@expense_bp.route('/api/v1/expenses/claims', methods=['GET'])
@login_required
@require_permission('expense_claim:read')
@_handle
def get_claims():
    from meta.services import expense_service as svc
    ds = _get_data_source()
    page, page_size = _page_args()
    items = svc.list_claims(
        ds, requester_employee_id=_int_arg('requester_employee_id'),
        org_id=_int_arg('org_id'),
        status=request.args.get('status') or None,
        statuses=(request.args.get('statuses') or '').split(',')
        if request.args.get('statuses') else None,
        keyword=request.args.get('keyword') or None,
        date_from=request.args.get('date_from') or None,
        date_to=request.args.get('date_to') or None,
        limit=100000, offset=0)
    return ok(_paginate(items, page, page_size))


@expense_bp.route('/api/v1/expenses/claims/<int:claim_id>', methods=['GET'])
@login_required
@require_permission('expense_claim:read')
@_handle
def get_claim(claim_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    return ok(svc.get_claim(ds, claim_id))


@expense_bp.route('/api/v1/expenses/claims/<int:claim_id>/policy-snapshot',
                  methods=['GET'])
@login_required
@require_permission('expense_claim:read')
@_handle
def get_claim_policy_snapshot(claim_id: int):
    from meta.services import expense_service as svc
    from meta.services.expense_common import parse_json
    ds = _get_data_source()
    claim = svc.get_claim(ds, claim_id, with_children=False)
    return ok({'claim_id': claim_id,
               'policy_id': claim.get('policy_id'),
               'policy_snapshot': parse_json(claim.get('policy_snapshot'), None)})


@expense_bp.route('/api/v1/expenses/claims/<int:claim_id>/approve',
                  methods=['POST'])
@login_required
@require_action_permission('expense_claim.approve')
@_handle
def post_claim_approve(claim_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.approval_decision(
        ds, claim_id, decision='approve',
        comment=body.get('comment') or body.get('reason'), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/claims/<int:claim_id>/return',
                  methods=['POST'])
@login_required
@require_action_permission('expense_claim.return')
@_handle
def post_claim_return(claim_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.return_claim(ds, claim_id, reason=body.get('reason') or body.get('comment'),
                              actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/claims/<int:claim_id>/reject',
                  methods=['POST'])
@login_required
@require_action_permission('expense_claim.reject')
@_handle
def post_claim_reject(claim_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.reject_claim(ds, claim_id, reason=body.get('reason') or body.get('comment'),
                              actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/claims/<int:claim_id>/audit-actions',
                  methods=['POST'])
@login_required
@require_action_permission('expense_claim.audit_actions')
@_handle
def post_claim_audit_actions(claim_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.audit_actions(
        ds, claim_id, action=body.get('action'),
        line_id=body.get('line_id'), finding_id=body.get('finding_id'),
        amount=body.get('amount'), reason=body.get('reason'),
        actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/claims/<int:claim_id>/recheck',
                  methods=['POST'])
@login_required
@require_action_permission('expense_claim.recheck')
@_handle
def post_claim_recheck(claim_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    result = svc.recheck_claim(ds, claim_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/claims/<int:claim_id>/ai-review',
                  methods=['POST'])
@login_required
@require_action_permission('expense_claim.ai_review')
@_handle
def post_claim_ai_review(claim_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    result = svc.ai_review_claim(ds, claim_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


# ── 合规发现 ──────────────────────────────────────────────────────────────
@expense_bp.route('/api/v1/expenses/findings', methods=['GET'])
@login_required
@require_permission('expense_compliance_finding:read')
@_handle
def get_findings():
    from meta.services import expense_compliance_service as svc
    ds = _get_data_source()
    page, page_size = _page_args()
    items = svc.list_findings(
        ds, claim_id=_int_arg('claim_id'), status=request.args.get('status') or None,
        severity=request.args.get('severity') or None,
        line_id=_int_arg('line_id'))
    return ok(_paginate(items, page, page_size))


@expense_bp.route('/api/v1/expenses/findings/<int:finding_id>/resolve',
                  methods=['POST'])
@login_required
@require_permission('expense_compliance_finding:resolve')
@_handle
def post_finding_resolve(finding_id: int):
    from meta.services import expense_compliance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.resolve_finding(
        ds, finding_id, action=body.get('action') or 'resolve',
        reason=body.get('reason'), actor=_actor(ds))
    ds.commit()
    return ok(result)


# ── 付款 ──────────────────────────────────────────────────────────────────
@expense_bp.route('/api/v1/expenses/payments', methods=['GET'])
@login_required
@require_permission('expense_payment:read')
@_handle
def get_payments():
    from meta.services import expense_payment_service as svc
    ds = _get_data_source()
    page, page_size = _page_args()
    items = svc.list_payments(
        ds, claim_id=_int_arg('claim_id'),
        status=request.args.get('status') or None,
        payee_type=request.args.get('payee_type') or None,
        batch_no=request.args.get('batch_no') or None,
        keyword=request.args.get('keyword') or None)
    return ok(_paginate(items, page, page_size))


@expense_bp.route('/api/v1/expenses/payments/<int:payment_id>/export',
                  methods=['POST'])
@login_required
@require_action_permission('expense_payment.export')
@_handle
def post_payment_export(payment_id: int):
    from meta.services import expense_payment_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.export_payments(
        ds, payment_ids=[payment_id],
        batch_no=body.get('export_batch_no') or body.get('batch_no'),
        actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/payments/<int:payment_id>/receipt',
                  methods=['POST'])
@login_required
@require_action_permission('expense_payment.receipt')
@_handle
def post_payment_receipt(payment_id: int):
    from meta.services import expense_payment_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.record_payment_receipt(
        ds, payment_id,
        payment_reference=body.get('payment_reference') or body.get('external_payment_no'),
        paid_at=body.get('paid_at'),
        status=body.get('status') or 'paid',
        failure_reason=body.get('failure_reason'),
        actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/payments/export-batch', methods=['POST'])
@login_required
@require_permission('expense_payment:export')
@_handle
def post_payment_export_batch():
    from meta.services import expense_payment_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.export_payments(
        ds, payment_ids=body.get('payment_ids'),
        batch_no=body.get('export_batch_no') or body.get('batch_no'),
        claim_id=body.get('claim_id'),
        actor=_actor(ds))
    ds.commit()
    return ok(result)


# ── 报表汇总 ──────────────────────────────────────────────────────────────
@expense_bp.route('/api/v1/expenses/reports/summary', methods=['GET'])
@login_required
@require_permission('expense_claim:read')
@_handle
def get_reports_summary():
    from meta.services.expense_common import fetch_all, round_money
    ds = _get_data_source()
    params: List[Any] = []
    where = ' WHERE 1=1'
    date_from = request.args.get('date_from')
    date_to = request.args.get('date_to')
    if date_from:
        where += ' AND substr(COALESCE(submitted_at, created_at), 1, 10) >= ?'
        params.append(str(date_from)[:10])
    if date_to:
        where += ' AND substr(COALESCE(submitted_at, created_at), 1, 10) <= ?'
        params.append(str(date_to)[:10])
    by_status = fetch_all(
        ds,
        'SELECT status, COUNT(*) AS claim_count, '
        'COALESCE(SUM(total_claimed_amount), 0) AS claimed_amount, '
        'COALESCE(SUM(total_approved_amount), 0) AS approved_amount '
        'FROM expense_claims%s GROUP BY status ORDER BY status' % where,
        params, 'expense_claims')
    category_rows = fetch_all(
        ds,
        'SELECT expense_category_id AS category_id, COUNT(*) AS line_count, '
        'COALESCE(SUM(claim_amount), 0) AS claimed_amount, '
        'COALESCE(SUM(approved_amount), 0) AS approved_amount '
        'FROM expense_claim_lines '
        "WHERE is_personal_expense = 0 AND line_status NOT IN ('rejected', 'returned') "
        'GROUP BY expense_category_id ORDER BY claimed_amount DESC',
        (), 'expense_claim_lines')
    category_names = {
        int(row['id']): row.get('name')
        for row in fetch_all(ds, 'SELECT id, name FROM expense_categories', (),
                             'expense_categories')}
    for row in category_rows:
        row['category_name'] = category_names.get(int(row.get('category_id') or 0))
    for row in by_status:
        row['claimed_amount'] = round_money(row.get('claimed_amount'), 2)
        row['approved_amount'] = round_money(row.get('approved_amount'), 2)
    for row in category_rows:
        row['claimed_amount'] = round_money(row.get('claimed_amount'), 2)
        row['approved_amount'] = round_money(row.get('approved_amount'), 2)
    return ok({'by_status': by_status, 'by_category': category_rows})


# ══════════════════════════════════════════════════════════════════════════
# 自助 API — /api/v1/self/expenses/*
# ══════════════════════════════════════════════════════════════════════════
@self_expense_bp.route('/api/v1/self/expenses', methods=['GET'])
@login_required
@require_permission('expense_claim:read')
@_handle
def self_list_claims():
    from meta.services import expense_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    page, page_size = _page_args()
    items = svc.list_claims(
        ds, requester_employee_id=int(ctx['employee_id']),
        status=request.args.get('status') or None,
        keyword=request.args.get('keyword') or None,
        date_from=request.args.get('date_from') or None,
        date_to=request.args.get('date_to') or None,
        limit=100000, offset=0)
    return ok(_paginate(items, page, page_size))


@self_expense_bp.route('/api/v1/self/expenses', methods=['POST'])
@login_required
@require_permission('expense_claim:create')
@_handle
def self_create_claim():
    from meta.services import expense_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    body = _body()
    body['requester_employee_id'] = int(ctx['employee_id'])
    if body.get('org_id') in (None, ''):
        body['org_id'] = ctx.get('org_unit_id') or ctx.get('org_id')
    body['source'] = 'self'
    result = svc.create_claim(ds, body, lines=body.get('lines'),
                              allocations=body.get('allocations'),
                              actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expenses/options', methods=['GET'])
@login_required
@_handle
def self_expense_options():
    from meta.services.expense_common import fetch_all, resolve_base_currency_id, table_exists
    ds = _get_data_source()
    ctx = _self_context(ds)
    categories = fetch_all(
        ds, "SELECT id, code, name, category_group, receipt_required, "
            "allow_personal_expense, is_prepaid, is_mileage, is_per_diem, "
            "status, sort_order FROM expense_categories WHERE status = 'active' "
            "ORDER BY sort_order ASC, id ASC", (), 'expense_categories')
    currencies = []
    if table_exists(ds, 'currencies'):
        currencies = fetch_all(
            ds, 'SELECT id, code, name FROM currencies ORDER BY id ASC', ())
    projects = []
    if table_exists(ds, 'projects'):
        try:
            projects = fetch_all(
                ds, "SELECT id, name FROM projects WHERE status = 'active' "
                    'ORDER BY id ASC', ())
        except Exception:  # noqa: BLE001
            projects = []
    enum_rows = fetch_all(
        ds,
        'SELECT enum_type_id, code, name, sort_order FROM enum_values '
        "WHERE enum_type_id IN ('expense_funding_source','expense_claim_status',"
        "'expense_line_source_type','expense_claim_line_status') "
        'ORDER BY enum_type_id, sort_order', ())
    enums: Dict[str, List[Dict[str, Any]]] = {}
    for row in enum_rows:
        enums.setdefault(row['enum_type_id'], []).append(
            {'code': row['code'], 'name': row['name']})
    policies = fetch_all(
        ds,
        "SELECT id, code, name, scope_type, effective_from, effective_to FROM expense_policies "
        "WHERE status = 'active' ORDER BY id DESC", (), 'expense_policies')
    return ok({
        'employee': {'employee_id': int(ctx['employee_id']),
                     'org_id': ctx.get('org_id'),
                     'org_unit_id': ctx.get('org_unit_id'),
                     'job_grade': ctx.get('job_grade')},
        'base_currency_id': resolve_base_currency_id(ds),
        'categories': categories,
        'currencies': currencies,
        'projects': projects,
        'enums': enums,
        'policies': policies,
    })


@self_expense_bp.route('/api/v1/self/expenses/<int:claim_id>', methods=['GET'])
@login_required
@require_permission('expense_claim:read')
@_handle
def self_get_claim(claim_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    claim = svc.get_claim(ds, claim_id)
    _ensure_claim_owner(claim, ctx)
    return ok(claim)


@self_expense_bp.route('/api/v1/self/expenses/<int:claim_id>', methods=['PATCH'])
@login_required
@require_permission('expense_claim:update')
@_handle
def self_update_claim(claim_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    claim = svc.get_claim(ds, claim_id, with_children=False)
    _ensure_claim_owner(claim, ctx)
    result = svc.update_claim(ds, claim_id, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expenses/<int:claim_id>', methods=['DELETE'])
@login_required
@require_permission('expense_claim:delete')
@_handle
def self_delete_claim(claim_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    claim = svc.get_claim(ds, claim_id, with_children=False)
    _ensure_claim_owner(claim, ctx)
    result = svc.delete_draft_claim(ds, claim_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expenses/<int:claim_id>/lines',
                       methods=['POST'])
@login_required
@require_permission('expense_claim_line:create')
@_handle
def self_add_line(claim_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    claim = svc.get_claim(ds, claim_id, with_children=False)
    _ensure_claim_owner(claim, ctx)
    result = svc.add_claim_line(ds, claim_id, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expenses/<int:claim_id>/lines/<int:line_id>',
                       methods=['PATCH'])
@login_required
@require_permission('expense_claim_line:update')
@_handle
def self_update_line(claim_id: int, line_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    claim = svc.get_claim(ds, claim_id, with_children=False)
    _ensure_claim_owner(claim, ctx)
    lines = {int(item['id']): item for item in svc.get_claim(ds, claim_id)['lines']}
    if line_id not in lines:
        from meta.services.expense_common import fail
        fail('expense_line_not_found', '明细不存在: %s' % line_id, 404)
    result = svc.update_claim_line(ds, line_id, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expenses/<int:claim_id>/lines/<int:line_id>',
                       methods=['DELETE'])
@login_required
@require_permission('expense_claim_line:delete')
@_handle
def self_delete_line(claim_id: int, line_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    claim = svc.get_claim(ds, claim_id, with_children=False)
    _ensure_claim_owner(claim, ctx)
    lines = {int(item['id']): item for item in svc.get_claim(ds, claim_id)['lines']}
    if line_id not in lines:
        from meta.services.expense_common import fail
        fail('expense_line_not_found', '明细不存在: %s' % line_id, 404)
    result = svc.delete_claim_line(ds, line_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expenses/<int:claim_id>/lines/'
                       '<int:line_id>/allocation', methods=['PUT'])
@login_required
@require_permission('expense_claim_allocation:update')
@_handle
def self_save_allocation(claim_id: int, line_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    claim = svc.get_claim(ds, claim_id, with_children=False)
    _ensure_claim_owner(claim, ctx)
    body = _body()
    result = svc.save_line_allocations(
        ds, claim_id, line_id, body.get('allocations') or [], actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expenses/<int:claim_id>/submit',
                       methods=['POST'])
@login_required
@require_action_permission('expense_claim.submit')
@_handle
def self_submit_claim(claim_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    claim = svc.get_claim(ds, claim_id, with_children=False)
    _ensure_claim_owner(claim, ctx)
    result = svc.submit_claim(ds, claim_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expenses/<int:claim_id>/withdraw',
                       methods=['POST'])
@login_required
@require_action_permission('expense_claim.withdraw')
@_handle
def self_withdraw_claim(claim_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    claim = svc.get_claim(ds, claim_id, with_children=False)
    _ensure_claim_owner(claim, ctx)
    body = _body()
    result = svc.withdraw_claim(ds, claim_id, reason=body.get('reason'),
                                actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expenses/<int:claim_id>/receipts',
                       methods=['POST'])
@login_required
@require_permission('expense_claim:update')
@_handle
def self_bind_receipt(claim_id: int):
    from meta.services import expense_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    claim = svc.get_claim(ds, claim_id, with_children=False)
    _ensure_claim_owner(claim, ctx)
    body = _body()
    line_id = body.get('line_id')
    if line_id in (None, ''):
        from meta.services.expense_common import fail
        fail('expense_line_not_found', 'line_id 必填')
    result = svc.bind_receipt(ds, claim_id, int(line_id),
                              int(body.get('attachment_id') or 0), actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expenses/drafts', methods=['POST'])
@login_required
@require_permission('expense_claim:create')
@_handle
def self_create_draft():
    """Agent/助手草稿：强制 source='agent'，仅可产生草稿（不越权提交）。"""
    from meta.services import expense_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    body = _body()
    body['requester_employee_id'] = int(ctx['employee_id'])
    if body.get('org_id') in (None, ''):
        body['org_id'] = ctx.get('org_unit_id') or ctx.get('org_id')
    body['source'] = 'agent'
    if body.get('status') and body.get('status') != 'draft':
        from meta.services.expense_common import fail
        fail('expense_assistant_write_forbidden', '助手仅可创建草稿')
    for line in body.get('lines') or []:
        if isinstance(line, dict) and not line.get('source_type'):
            line['source_type'] = 'agent'
    result = svc.create_claim(ds, body, lines=body.get('lines'),
                              allocations=body.get('allocations'),
                              actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expenses/assistant/query',
                       methods=['POST'])
@login_required
@require_permission('expense_claim:read')
@_handle
def self_assistant_query():
    """只读助手接口：回答问题与汇总，不做任何写操作。"""
    from meta.services import expense_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    body = _body()
    question = str(body.get('question') or '').strip()
    claims = svc.list_claims(
        ds, requester_employee_id=int(ctx['employee_id']), limit=100000, offset=0)
    status_counts: Dict[str, int] = {}
    for claim in claims:
        status_counts[claim['status']] = status_counts.get(claim['status'], 0) + 1
    extras: Dict[str, Any] = {}
    try:
        from meta.services import expense_advance_service as adv_svc
        requests = adv_svc.list_requests(
            ds, requester_employee_id=int(ctx['employee_id']), limit=100000, offset=0)
        advances = adv_svc.list_advances(
            ds, employee_id=int(ctx['employee_id']), limit=100000, offset=0)
        extras['requests_summary'] = {
            row['status']: sum(1 for item in requests if item['status'] == row['status'])
            for row in requests}
        extras['advances_summary'] = {
            row['status']: sum(1 for item in advances if item['status'] == row['status'])
            for row in advances}
        extras['advances_outstanding'] = round(
            sum(float(item.get('outstanding_amount') or 0) for item in advances), 2)
    except Exception:  # noqa: BLE001
        extras = {}
    answer = '你当前共有 %d 张报销单，状态分布：%s。' % (
        len(claims),
        '、'.join('%s=%d' % (k, v) for k, v in sorted(status_counts.items())) or '无')
    if extras.get('requests_summary') or extras.get('advances_summary'):
        answer += ' 事前申请：%s；现金预支：%s（未核销余额 %.2f）。' % (
            '、'.join('%s=%d' % (k, v) for k, v in sorted(
                (extras.get('requests_summary') or {}).items())) or '无',
            '、'.join('%s=%d' % (k, v) for k, v in sorted(
                (extras.get('advances_summary') or {}).items())) or '无',
            float(extras.get('advances_outstanding') or 0))
    return ok({
        'question': question,
        'read_only': True,
        'answer': answer,
        'claims_summary': status_counts,
        **extras,
    })


@self_expense_bp.route('/api/v1/self/expenses/policies', methods=['GET'])
@login_required
@require_permission('expense_policy:read')
@_handle
def self_match_policies():
    from meta.services import expense_policy_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    policies = svc.match_policies(
        ds, employee_id=int(ctx['employee_id']), org_id=ctx.get('org_id'),
        as_of=request.args.get('as_of') or None)
    return ok({'items': policies, 'total': len(policies)})


# ══════════════════════════════════════════════════════════════════════════
# P1：事前申请 / 现金预支 / 预支核销 / 公司卡 / 流水 / 预算 / 票据查验 / AI
# ══════════════════════════════════════════════════════════════════════════
def _actor_employee_id(ds) -> Optional[int]:
    from meta.services.data_scope_resolver import resolve_actor_employee_id
    user = getattr(g, 'current_user', None) or {}
    return resolve_actor_employee_id(ds, user)


def _ensure_request_owner(request_row: Dict[str, Any], ctx: Dict[str, Any]) -> None:
    from meta.services.expense_common import fail
    if int(request_row.get('requester_employee_id') or 0) != int(ctx['employee_id']):
        fail('expense_request_not_found', '事前申请不存在', 404)


def _ensure_advance_owner(advance: Dict[str, Any], ctx: Dict[str, Any]) -> None:
    from meta.services.expense_common import fail
    if int(advance.get('employee_id') or 0) != int(ctx['employee_id']):
        fail('expense_advance_not_found', '现金预支不存在', 404)


# ── 管理端：事前申请 ──────────────────────────────────────────────────────
@expense_bp.route('/api/v1/expenses/requests', methods=['GET'])
@login_required
@require_permission('expense_request:read')
@_handle
def get_requests():
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    page, page_size = _page_args()
    items = svc.list_requests(
        ds, requester_employee_id=_int_arg('requester_employee_id'),
        org_id=_int_arg('org_id'), status=request.args.get('status') or None,
        keyword=request.args.get('keyword') or None, limit=100000, offset=0)
    return ok(_paginate(items, page, page_size))


@expense_bp.route('/api/v1/expenses/requests', methods=['POST'])
@login_required
@require_permission('expense_request:create')
@_handle
def post_request():
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    result = svc.create_request(ds, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/requests/<int:request_id>', methods=['GET'])
@login_required
@require_permission('expense_request:read')
@_handle
def get_request_detail(request_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    return ok(svc.get_request(ds, request_id))


@expense_bp.route('/api/v1/expenses/requests/<int:request_id>', methods=['PATCH'])
@login_required
@require_permission('expense_request:update')
@_handle
def patch_request(request_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    result = svc.update_request(ds, request_id, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/requests/<int:request_id>/approve',
                  methods=['POST'])
@login_required
@require_action_permission('expense_request.approve')
@_handle
def post_request_approve(request_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.approve_request(ds, request_id, comment=body.get('comment'),
                                 actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/requests/<int:request_id>/reject',
                  methods=['POST'])
@login_required
@require_action_permission('expense_request.reject')
@_handle
def post_request_reject(request_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.reject_request(ds, request_id, reason=body.get('reason'),
                                actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/requests/<int:request_id>/withdraw',
                  methods=['POST'])
@login_required
@require_action_permission('expense_request.withdraw')
@_handle
def post_request_withdraw(request_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.withdraw_request(ds, request_id, reason=body.get('reason'),
                                  actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/requests/<int:request_id>/close',
                  methods=['POST'])
@login_required
@require_permission('expense_request:update')
@_handle
def post_request_close(request_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    result = svc.close_request(ds, request_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/requests/<int:request_id>/cancel',
                  methods=['POST'])
@login_required
@require_permission('expense_request:update')
@_handle
def post_request_cancel(request_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.cancel_request(ds, request_id, reason=body.get('reason'),
                                actor=_actor(ds))
    ds.commit()
    return ok(result)


# ── 管理端：现金预支 / 预支核销 ───────────────────────────────────────────
@expense_bp.route('/api/v1/expenses/advances', methods=['GET'])
@login_required
@require_permission('expense_advance:read')
@_handle
def get_advances():
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    page, page_size = _page_args()
    items = svc.list_advances(
        ds, employee_id=_int_arg('employee_id'), org_id=_int_arg('org_id'),
        status=request.args.get('status') or None,
        keyword=request.args.get('keyword') or None, limit=100000, offset=0)
    return ok(_paginate(items, page, page_size))


@expense_bp.route('/api/v1/expenses/advances', methods=['POST'])
@login_required
@require_permission('expense_advance:create')
@_handle
def post_advance():
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    result = svc.create_advance(ds, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/advances/<int:advance_id>', methods=['GET'])
@login_required
@require_permission('expense_advance:read')
@_handle
def get_advance_detail(advance_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    return ok(svc.get_advance(ds, advance_id))


@expense_bp.route('/api/v1/expenses/advances/<int:advance_id>', methods=['PATCH'])
@login_required
@require_permission('expense_advance:update')
@_handle
def patch_advance(advance_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    result = svc.update_advance(ds, advance_id, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/advances/<int:advance_id>/approve',
                  methods=['POST'])
@login_required
@require_action_permission('expense_advance.approve')
@_handle
def post_advance_approve(advance_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.approve_advance(ds, advance_id, comment=body.get('comment'),
                                 actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/advances/<int:advance_id>/reject',
                  methods=['POST'])
@login_required
@require_action_permission('expense_advance.reject')
@_handle
def post_advance_reject(advance_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.reject_advance(ds, advance_id, reason=body.get('reason'),
                                actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/advances/<int:advance_id>/pay',
                  methods=['POST'])
@login_required
@require_action_permission('expense_advance.pay')
@_handle
def post_advance_pay(advance_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.pay_advance(
        ds, advance_id,
        payment_reference=body.get('payment_reference') or body.get('payment_no'),
        actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/advances/<int:advance_id>/cancel',
                  methods=['POST'])
@login_required
@require_permission('expense_advance:update')
@_handle
def post_advance_cancel(advance_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.cancel_advance(ds, advance_id, reason=body.get('reason'),
                                actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/advance-applications', methods=['GET'])
@login_required
@require_permission('expense_advance_application:read')
@_handle
def get_advance_applications():
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    items = svc.list_applications(
        ds, advance_id=_int_arg('advance_id'), claim_id=_int_arg('claim_id'))
    return ok({'items': items, 'total': len(items)})


@expense_bp.route('/api/v1/expenses/advance-applications', methods=['POST'])
@login_required
@require_permission('expense_advance_application:create')
@_handle
def post_advance_application():
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.apply_to_claim(
        ds, body.get('advance_id'), body.get('claim_id'), body.get('amount'),
        note=body.get('note'), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/advance-applications/<int:application_id>/reverse',
                  methods=['POST'])
@login_required
@require_permission('expense_advance_application:create')
@_handle
def post_advance_application_reverse(application_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.reverse_application(ds, application_id, reason=body.get('reason'),
                                     actor=_actor(ds))
    ds.commit()
    return ok(result)


# ── 管理端：公司卡 / 卡流水 ───────────────────────────────────────────────
@expense_bp.route('/api/v1/expenses/cards', methods=['GET'])
@login_required
@require_permission('expense_corporate_card:read')
@_handle
def get_cards():
    from meta.services import expense_card_service as svc
    ds = _get_data_source()
    page, page_size = _page_args()
    items = svc.list_cards(
        ds, status=request.args.get('status') or None,
        provider=request.args.get('provider') or None,
        cardholder_employee_id=_int_arg('cardholder_employee_id'),
        keyword=request.args.get('keyword') or None, limit=100000, offset=0)
    return ok(_paginate(items, page, page_size))


@expense_bp.route('/api/v1/expenses/cards', methods=['POST'])
@login_required
@require_permission('expense_corporate_card:create')
@_handle
def post_card():
    from meta.services import expense_card_service as svc
    ds = _get_data_source()
    result = svc.create_card(ds, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/cards/<int:card_id>', methods=['GET'])
@login_required
@require_permission('expense_corporate_card:read')
@_handle
def get_card_detail(card_id: int):
    from meta.services import expense_card_service as svc
    ds = _get_data_source()
    return ok(svc.get_card(ds, card_id))


@expense_bp.route('/api/v1/expenses/cards/<int:card_id>', methods=['PATCH'])
@login_required
@require_permission('expense_corporate_card:update')
@_handle
def patch_card(card_id: int):
    from meta.services import expense_card_service as svc
    ds = _get_data_source()
    result = svc.update_card(ds, card_id, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/cards/<int:card_id>', methods=['DELETE'])
@login_required
@require_permission('expense_corporate_card:delete')
@_handle
def delete_card(card_id: int):
    from meta.services import expense_card_service as svc
    ds = _get_data_source()
    result = svc.delete_card(ds, card_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/card-transactions', methods=['GET'])
@login_required
@require_permission('expense_card_transaction:read')
@_handle
def get_card_transactions():
    from meta.services import expense_card_service as svc
    ds = _get_data_source()
    page, page_size = _page_args()
    items = svc.list_transactions(
        ds, status=request.args.get('status') or None,
        provider=request.args.get('provider') or None,
        card_id=_int_arg('card_id'),
        matched_claim_id=_int_arg('matched_claim_id'),
        keyword=request.args.get('keyword') or None, limit=100000, offset=0)
    return ok(_paginate(items, page, page_size))


@expense_bp.route('/api/v1/expenses/card-transactions/import', methods=['POST'])
@login_required
@require_action_permission('expense_card_transaction.import')
@_handle
def post_card_transactions_import():
    from meta.services import expense_card_service as svc
    ds = _get_data_source()
    result = svc.import_transactions(ds, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/card-transactions/<int:txn_id>/match',
                  methods=['POST'])
@login_required
@require_action_permission('expense_card_transaction.match')
@_handle
def post_card_transaction_match(txn_id: int):
    from meta.services import expense_card_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.match_transaction(
        ds, txn_id, action=body.get('action') or 'match',
        claim_id=body.get('claim_id'), line_id=body.get('line_id'),
        reason=body.get('reason'), actor=_actor(ds))
    ds.commit()
    return ok(result)


# ── 管理端：费用预算 ──────────────────────────────────────────────────────
@expense_bp.route('/api/v1/expenses/budgets', methods=['GET'])
@login_required
@require_permission('expense_budget:read')
@_handle
def get_budgets():
    from meta.services import expense_budget_service as svc
    ds = _get_data_source()
    page, page_size = _page_args()
    items = svc.list_budgets(
        ds, status=request.args.get('status') or None,
        budget_type=request.args.get('budget_type') or None,
        org_id=_int_arg('org_id'), project_id=_int_arg('project_id'),
        category_id=_int_arg('category_id'),
        keyword=request.args.get('keyword') or None, limit=100000, offset=0)
    return ok(_paginate(items, page, page_size))


@expense_bp.route('/api/v1/expenses/budgets', methods=['POST'])
@login_required
@require_action_permission('expense_budget.create')
@_handle
def post_budget():
    from meta.services import expense_budget_service as svc
    ds = _get_data_source()
    result = svc.create_budget(ds, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/budgets/<int:budget_id>', methods=['GET'])
@login_required
@require_permission('expense_budget:read')
@_handle
def get_budget_detail(budget_id: int):
    from meta.services import expense_budget_service as svc
    ds = _get_data_source()
    budget = svc.get_budget(ds, budget_id)
    return ok({**budget, 'usage': svc.compute_usage(ds, budget)})


@expense_bp.route('/api/v1/expenses/budgets/<int:budget_id>', methods=['PATCH'])
@login_required
@require_action_permission('expense_budget.update')
@_handle
def patch_budget(budget_id: int):
    from meta.services import expense_budget_service as svc
    ds = _get_data_source()
    result = svc.update_budget(ds, budget_id, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/budgets/<int:budget_id>', methods=['DELETE'])
@login_required
@require_action_permission('expense_budget.delete')
@_handle
def delete_budget(budget_id: int):
    from meta.services import expense_budget_service as svc
    ds = _get_data_source()
    result = svc.delete_budget(ds, budget_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/budgets/<int:budget_id>/usage',
                  methods=['GET'])
@login_required
@require_permission('expense_budget:read')
@_handle
def get_budget_usage(budget_id: int):
    from meta.services import expense_budget_service as svc
    ds = _get_data_source()
    budget = svc.get_budget(ds, budget_id)
    return ok(svc.compute_usage(ds, budget, as_of=request.args.get('as_of') or None))


@expense_bp.route('/api/v1/expenses/budgets/<int:budget_id>/close',
                  methods=['POST'])
@login_required
@require_action_permission('expense_budget.close')
@_handle
def post_budget_close(budget_id: int):
    from meta.services import expense_budget_service as svc
    ds = _get_data_source()
    result = svc.close_budget(ds, budget_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/budgets/<int:budget_id>/activate',
                  methods=['POST'])
@login_required
@require_action_permission('expense_budget.activate')
@_handle
def post_budget_activate(budget_id: int):
    from meta.services import expense_budget_service as svc
    ds = _get_data_source()
    result = svc.activate_budget(ds, budget_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


# ── 管理端：票据查验 / AI 审核与自动化 / 团队报表 ─────────────────────────
@expense_bp.route('/api/v1/expenses/document-verifications', methods=['GET'])
@login_required
@require_permission('expense_document_verification:read')
@_handle
def get_document_verifications():
    from meta.services import expense_document_service as svc
    ds = _get_data_source()
    page, page_size = _page_args()
    items = svc.list_verifications(
        ds, attachment_id=_int_arg('attachment_id'), claim_id=_int_arg('claim_id'),
        line_id=_int_arg('line_id'),
        verification_type=request.args.get('verification_type') or None,
        result=request.args.get('result') or None,
        provider=request.args.get('provider') or None,
        document_fingerprint=request.args.get('document_fingerprint') or None,
        limit=100000, offset=0)
    return ok(_paginate(items, page, page_size))


@expense_bp.route('/api/v1/expenses/document-verifications', methods=['POST'])
@login_required
@require_action_permission('expense_document_verification.upsert')
@_handle
def post_document_verification():
    from meta.services import expense_document_service as svc
    ds = _get_data_source()
    result = svc.upsert_verification(ds, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/claims/<int:claim_id>/automation/preview',
                  methods=['POST'])
@login_required
@require_permission('expense_claim:ai_review')
@_handle
def post_claim_automation_preview(claim_id: int):
    from meta.services import expense_ai_review_service as ai_svc
    from meta.services import expense_service as svc
    ds = _get_data_source()
    claim = svc.get_claim(ds, claim_id, with_children=False)
    result = ai_svc.evaluate_automation(ds, claim)
    return ok(result)


@expense_bp.route('/api/v1/expenses/policies/ai-draft', methods=['POST'])
@login_required
@require_permission('expense_policy:create')
@_handle
def post_policy_ai_draft():
    from meta.services import expense_ai_review_service as ai_svc
    ds = _get_data_source()
    body = _body()
    result = ai_svc.generate_policy_draft(
        ds, body.get('text') or body.get('description') or '', actor=_actor(ds))
    ds.commit()
    return ok(result)


@expense_bp.route('/api/v1/expenses/reports/team', methods=['GET'])
@login_required
@require_permission('expense_claim:read')
@_handle
def get_reports_team():
    from meta.services import expense_service as svc
    ds = _get_data_source()
    manager_id = _int_arg('manager_employee_id')
    if manager_id is None:
        manager_id = _actor_employee_id(ds)
    result = svc.team_summary(
        ds, manager_employee_id=manager_id, org_id=_int_arg('org_id'),
        date_from=request.args.get('date_from') or None,
        date_to=request.args.get('date_to') or None)
    return ok(result)


# ── 自助端：事前申请 / 现金预支 / 预算 / OCR 建议 ─────────────────────────
@self_expense_bp.route('/api/v1/self/expense-requests', methods=['GET'])
@login_required
@require_permission('expense_request:read')
@_handle
def self_list_requests():
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    page, page_size = _page_args()
    items = svc.list_requests(
        ds, requester_employee_id=int(ctx['employee_id']),
        status=request.args.get('status') or None,
        keyword=request.args.get('keyword') or None, limit=100000, offset=0)
    return ok(_paginate(items, page, page_size))


@self_expense_bp.route('/api/v1/self/expense-requests', methods=['POST'])
@login_required
@require_permission('expense_request:create')
@_handle
def self_create_request():
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    body = _body()
    body['requester_employee_id'] = int(ctx['employee_id'])
    if body.get('org_id') in (None, ''):
        body['org_id'] = ctx.get('org_unit_id') or ctx.get('org_id')
    result = svc.create_request(ds, body, actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expense-requests/<int:request_id>',
                       methods=['GET'])
@login_required
@require_permission('expense_request:read')
@_handle
def self_get_request(request_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    row = svc.get_request(ds, request_id)
    _ensure_request_owner(row, ctx)
    return ok(row)


@self_expense_bp.route('/api/v1/self/expense-requests/<int:request_id>',
                       methods=['PATCH'])
@login_required
@require_permission('expense_request:update')
@_handle
def self_update_request(request_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    _ensure_request_owner(svc.get_request(ds, request_id), ctx)
    result = svc.update_request(ds, request_id, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expense-requests/<int:request_id>/submit',
                       methods=['POST'])
@login_required
@require_action_permission('expense_request.submit')
@_handle
def self_submit_request(request_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    _ensure_request_owner(svc.get_request(ds, request_id), ctx)
    result = svc.submit_request(ds, request_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expense-requests/<int:request_id>/withdraw',
                       methods=['POST'])
@login_required
@require_action_permission('expense_request.withdraw')
@_handle
def self_withdraw_request(request_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    _ensure_request_owner(svc.get_request(ds, request_id), ctx)
    body = _body()
    result = svc.withdraw_request(ds, request_id, reason=body.get('reason'),
                                  actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expense-requests/<int:request_id>/cancel',
                       methods=['POST'])
@login_required
@require_permission('expense_request:update')
@_handle
def self_cancel_request(request_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    _ensure_request_owner(svc.get_request(ds, request_id), ctx)
    body = _body()
    result = svc.cancel_request(ds, request_id, reason=body.get('reason'),
                                actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expense-advances', methods=['GET'])
@login_required
@require_permission('expense_advance:read')
@_handle
def self_list_advances():
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    page, page_size = _page_args()
    items = svc.list_advances(
        ds, employee_id=int(ctx['employee_id']),
        status=request.args.get('status') or None,
        keyword=request.args.get('keyword') or None, limit=100000, offset=0)
    return ok(_paginate(items, page, page_size))


@self_expense_bp.route('/api/v1/self/expense-advances', methods=['POST'])
@login_required
@require_permission('expense_advance:create')
@_handle
def self_create_advance():
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    body = _body()
    body['employee_id'] = int(ctx['employee_id'])
    if body.get('org_id') in (None, ''):
        body['org_id'] = ctx.get('org_unit_id') or ctx.get('org_id')
    result = svc.create_advance(ds, body, actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expense-advances/<int:advance_id>',
                       methods=['GET'])
@login_required
@require_permission('expense_advance:read')
@_handle
def self_get_advance(advance_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    row = svc.get_advance(ds, advance_id)
    _ensure_advance_owner(row, ctx)
    return ok(row)


@self_expense_bp.route('/api/v1/self/expense-advances/<int:advance_id>',
                       methods=['PATCH'])
@login_required
@require_permission('expense_advance:update')
@_handle
def self_update_advance(advance_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    _ensure_advance_owner(svc.get_advance(ds, advance_id, with_applications=False), ctx)
    result = svc.update_advance(ds, advance_id, _body(), actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expense-advances/<int:advance_id>/submit',
                       methods=['POST'])
@login_required
@require_action_permission('expense_advance.submit')
@_handle
def self_submit_advance(advance_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    _ensure_advance_owner(svc.get_advance(ds, advance_id, with_applications=False), ctx)
    result = svc.submit_advance(ds, advance_id, actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expense-advances/<int:advance_id>/cancel',
                       methods=['POST'])
@login_required
@require_permission('expense_advance:update')
@_handle
def self_cancel_advance(advance_id: int):
    from meta.services import expense_advance_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    _ensure_advance_owner(svc.get_advance(ds, advance_id, with_applications=False), ctx)
    body = _body()
    result = svc.cancel_advance(ds, advance_id, reason=body.get('reason'),
                                actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expenses/<int:claim_id>/advance-applications',
                       methods=['POST'])
@login_required
@require_permission('expense_advance_application:create')
@_handle
def self_apply_advance(claim_id: int):
    from meta.services import expense_advance_service as svc
    from meta.services import expense_service as claim_svc
    from meta.services.expense_common import fail
    ds = _get_data_source()
    ctx = _self_context(ds)
    claim_svc.get_claim(ds, claim_id, with_children=False)
    claim = claim_svc.get_claim(ds, claim_id, with_children=False)
    _ensure_claim_owner(claim, ctx)
    body = _body()
    advance = svc.get_advance(ds, int(body.get('advance_id') or 0),
                              with_applications=False) if body.get('advance_id') \
        else fail('expense_advance_not_found', 'advance_id 必填', 404)
    _ensure_advance_owner(advance, ctx)
    result = svc.apply_to_claim(
        ds, advance['id'], claim_id, body.get('amount'), note=body.get('note'),
        actor=_actor(ds))
    ds.commit()
    return ok(result)


@self_expense_bp.route('/api/v1/self/expenses/budgets/summary', methods=['GET'])
@login_required
@require_permission('expense_claim:read')
@_handle
def self_budgets_summary():
    from meta.services import expense_budget_service as svc
    ds = _get_data_source()
    ctx = _self_context(ds)
    org_id = _int_arg('org_id') or ctx.get('org_unit_id') or ctx.get('org_id')
    budgets = svc.list_budgets(ds, status='active', limit=100000, offset=0)
    items = []
    for budget in budgets:
        if budget.get('budget_type') == 'org' and org_id not in (None, '') \
                and budget.get('org_id') not in (None, '') \
                and int(budget['org_id']) != int(org_id):
            continue
        usage = svc.compute_usage(ds, budget)
        items.append({**budget, 'usage': usage})
    return ok({
        'items': items,
        'total': len(items),
        'budget_column_persisted': False,
    })


@self_expense_bp.route(
    '/api/v1/self/expenses/attachments/<int:attachment_id>/ocr-suggestions',
    methods=['GET'])
@login_required
@require_permission('expense_claim:read')
@_handle
def self_attachment_ocr_suggestions(attachment_id: int):
    from meta.services import expense_document_service as svc
    ds = _get_data_source()
    return ok(svc.extract_attachment_suggestions(ds, attachment_id))
