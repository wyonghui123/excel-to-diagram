# -*- coding: utf-8 -*-
"""单据流服务 HTTP API（/api/v2/doc-flow）。

主要端点（只做参数翻译 + 错误映射）：
  GET  /rules    规则清单（含 display_fields / 目标模式）
  GET  /sources  上游实例 + 已生成 + 未结量（分页）
  POST /derive   按上游行生成本次下游数量（批量）
  GET  /edges    边追溯（源侧或目标侧二选一）
  GET  /trace    头→行展开后的上下游追溯（id 可传单据头或行）
  规则管理/校验/试算/选单/码表/预览等端点见各 `_xxx_view`（S4/S7 管理面 + S9-1 只读预检）：
  POST /metrics/query、/reversal/preview、/returnable/preview（零写入）

视图体与装饰器分离：`_xxx_view()` 是纯函数（测试直接调用），
`xxx()` 只负责套 `@login_required`。
"""

import logging
from typing import Any, Dict, Tuple

from flask import Blueprint, request

from meta.core.permission_gate import evaluate
from meta.services.auth_middleware import (
    check_generic_read_permission,
    login_required,
)
from meta.services.doc_flow_permissions import (
    LOOKUP_MANAGE_PERMISSION,
    LOOKUP_READ_PERMISSION,
    RULE_MANAGE_PERMISSION,
    RULE_READ_PERMISSION,
    current_user_info,
    user_has_permission,
)
from meta.services.doc_flow_rule_admin_service import DocFlowRuleAdminService
from meta.services.doc_flow_service import (
    DocFlowServiceError,
    get_doc_flow_service,
)
from meta.services.trace_service import get_trace_id

logger = logging.getLogger(__name__)

doc_flow_bp = Blueprint('doc_flow', __name__, url_prefix='/api/v2/doc-flow')

_EDGE_ARGS = (
    'source_bo', 'source_id', 'source_item', 'target_bo', 'target_id',
    'expand', 'edge_ids',
)


def _ok(data: Any, message: str = '') -> Tuple[Dict[str, Any], int]:
    """统一返回 `(payload, status)`，与 `_fail` 同形，便于视图直接作为路由返回值。"""
    return {'success': True, 'data': data, 'message': message}, 200


def _fail(code: str, message: str, status: int = 400,
          data: Any = None) -> Tuple[Dict[str, Any], int]:
    fix_hint = ''
    try:
        from meta.core.error_fix_hints import get_fix_hint
        hint = get_fix_hint(code)
        if isinstance(hint, dict):
            fix_hint = str(hint.get('fix_hint') or '')
        elif hint:
            fix_hint = str(hint)
    except Exception:  # noqa: BLE001 - 错误码无登记时仍返回响应
        fix_hint = ''
    if not fix_hint:
        from meta.core.doc_flow_workbench_contract import WORKBENCH_ERRORS
        fix_hint = str((WORKBENCH_ERRORS.get(code) or {}).get('fix_hint') or '')
    details: Dict[str, Any] = {}
    if isinstance(data, dict):
        details = dict(data)
        if details.get('fix_hint'):
            fix_hint = str(details.get('fix_hint'))
    elif data is not None:
        details = {'data': data}
    return {'success': False, 'data': data,
            'message': message, 'code': code,
            'fix_hint': fix_hint, 'details': details}, status


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _filters_from_args() -> Dict[str, Any]:
    """把 `filter_<field>=<value>` 折叠成 dict，值域由服务层白名单裁决。"""
    filters: Dict[str, Any] = {}
    for key, value in request.args.items():
        if key.startswith('filter_') and value != '':
            filters[key[len('filter_'):]] = value
    return filters


def _forbidden(bo: Any) -> Any:
    """对象读权限判定：放行返回 None，拒绝返回 `(payload, 403)`。"""
    object_id = (bo or '').strip() if isinstance(bo, str) else ''
    if not object_id:
        return None
    decision = check_generic_read_permission(object_id)
    if decision is None:
        return None
    return _fail('DOC_FLOW_FORBIDDEN',
                 '无权访问对象: {0}'.format(object_id), 403)


def _forbidden_action(bo: Any, action: str) -> Any:
    """对象 CRUD 动作权限判定（如 crud_create）：无用户上下文交给 login_required。"""
    object_id = (bo or '').strip() if isinstance(bo, str) else ''
    if not object_id:
        return None
    user = current_user_info()
    if user is None:
        return None
    decision = evaluate(user, object_id, action)
    if decision.allowed:
        return None
    return _fail(
        'DOC_FLOW_FORBIDDEN',
        '无权对对象 {0} 执行操作 {1}'.format(object_id, action), 403,
        data={'object_type': object_id, 'action': action,
              'required_permission': decision.required})


def _require_any_permission(codes) -> Any:
    user = current_user_info()
    if user is None:
        return None  # 未登录由 login_required 统一 401
    if any(user_has_permission(user, code) for code in codes):
        return None
    return _fail(
        'DOC_FLOW_FORBIDDEN',
        '无权执行该操作: 需要权限之一 {0}'.format(list(codes)), 403,
        data={'required_permission_any': list(codes)})


def _admin_service() -> DocFlowRuleAdminService:
    service = get_doc_flow_service()
    platform_ds = getattr(service, 'platform_ds', None)
    if platform_ds is None:
        raise DocFlowServiceError(
            'DOC_FLOW_SERVICE_UNAVAILABLE', '单据流平台数据源未初始化', 500)
    return DocFlowRuleAdminService(platform_ds)


def _error_response(error: DocFlowServiceError):
    return _fail(error.code, error.message, error.status, data=error.details)


def _json_payload() -> Any:
    payload = request.get_json(silent=True)
    if payload is None:
        payload = {}
    return payload


# ----------------------------------------------------------------------
# 视图体（无装饰器，便于单元测试）
# ----------------------------------------------------------------------
def _rules_view() -> Tuple[Dict[str, Any], int]:
    service = get_doc_flow_service()
    data = service.list_rules(
        source_bo=request.args.get('source_bo') or None,
        target_bo=request.args.get('target_bo') or None)
    return _ok(data)


def _rule_permissions_for(rule: Dict[str, Any]) -> Dict[str, Any]:
    """[S9-5-U1-02] 规则级只读权限投影（无用户上下文交给 login_required）。"""
    perms = {
        'source_read': False,
        'target_create': False,
        'target_update': False,
        'append': False,
    }
    source_bo = str(rule.get('source_bo') or '').strip()
    if source_bo:
        perms['source_read'] = check_generic_read_permission(source_bo) is None
    target_bo = str(rule.get('target_bo') or '').strip()
    user = current_user_info()
    for key, action in (('target_create', 'crud_create'),
                        ('target_update', 'crud_update')):
        if not target_bo:
            perms[key] = False
        elif user is None:
            perms[key] = True
        else:
            perms[key] = bool(evaluate(user, target_bo, action).allowed)
    two_level = bool(rule.get('target_line_bo'))
    perms['append'] = bool(
        two_level and perms['target_create'] and perms['target_update'])
    return perms


def _rules_effective_view() -> Any:
    """[S9-5-U1-02] 工作台有效规则 DTO（租户覆盖优先 + 派生能力/枚举/权限）。"""
    service = get_doc_flow_service()
    try:
        data = service.list_effective_rules(
            source_bo=request.args.get('source_bo') or None,
            target_bo=request.args.get('target_bo') or None,
            permissions_for=_rule_permissions_for)
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data)


def _rule_touches_bo(rule: Dict[str, Any], bo: str) -> bool:
    if not bo:
        return True
    for key in ('source_bo', 'target_bo'):
        value = str(rule.get(key) or '')
        if value == bo or value.startswith('%s_' % bo):
            return True
    return False


def _adjust_rule_permitted(rule: Dict[str, Any]) -> Tuple[bool, str]:
    """[Q-T3] 调整写能力判定：与 /adjust/apply 的服务端权限判据同源。"""
    perms = rule.get('rule_permissions')
    if not isinstance(perms, dict) or 'source_read' not in perms:
        perms = _rule_permissions_for(rule)
    if not perms.get('source_read'):
        return False, '缺少源单读取权限'
    if not perms.get('target_create'):
        return False, '缺少目标单创建权限'
    target_line_bo = str(rule.get('target_line_bo') or '').strip()
    if target_line_bo:
        user = current_user_info()
        if user is not None and not bool(
                evaluate(user, target_line_bo, 'crud_create').allowed):
            return False, '缺少目标行创建权限'
    return True, ''


def _capabilities_view() -> Any:
    """[Q-T3] 只读能力位端点：调整写入口由服务端权限 + effective rules 统一判定。

    响应仅表达当前用户在当前对象上下文可用的只读能力，不写库、不返回敏感列。
    """
    service = get_doc_flow_service()
    bo = str(request.args.get('bo') or '').strip()
    record_id = request.args.get('id')
    if bo:
        denied = _forbidden(bo)
        if denied is not None:
            return denied
    try:
        data = service.list_effective_rules(
            permissions_for=_rule_permissions_for)
    except DocFlowServiceError as error:
        return _error_response(error)
    rules = [
        rule for rule in (data.get('rules') or [])
        if isinstance(rule, dict)
        and str(rule.get('edge_kind') or 'normal') in ('red_ink', 'counter')
        and _rule_touches_bo(rule, bo)
    ]
    allowed_rules = []
    blocked_rules = []
    for rule in rules:
        allowed, reason = _adjust_rule_permitted(rule)
        entry = {
            'rule_id': rule.get('rule_id'),
            'edge_kind': rule.get('edge_kind'),
            'label': rule.get('label') or rule.get('name') or '',
        }
        if allowed:
            allowed_rules.append(entry)
        else:
            blocked_rules.append(dict(entry, reason=reason))
    adjust_write = bool(allowed_rules)
    blocked_reason = ''
    if not rules:
        blocked_reason = '当前对象未配置红字/部分冲销调整规则'
    elif not adjust_write:
        blocked_reason = (
            blocked_rules[0].get('reason') if blocked_rules
            else '缺少调整写权限')
    from meta.core.doc_flow_projection import config_context
    ctx = config_context()
    return _ok({
        'bo': bo or None,
        'id': str(record_id) if record_id not in (None, '') else None,
        'adjust_write': adjust_write,
        'blocked_reason': blocked_reason,
        'quantity_fact_edge_kinds': list(ctx.get('quantity_edge_kinds') or []),
        'non_quantity_edge_kinds': list(ctx.get('non_quantity_edge_kinds') or []),
        'external_flow_direction': ctx.get('external_flow_direction') or 'external',
        'unknown_flow_direction': ctx.get('unknown_flow_direction') or 'unknown',
        'collab': {'enabled': False},
        'sync_state_legend': [{'value': 'unknown', 'label': '未知'}],
        'allowed_edge_kinds': sorted({
            str(rule.get('edge_kind')) for rule in allowed_rules
            if rule.get('edge_kind')
        }),
        'allowed_rule_ids': [
            rule.get('rule_id') for rule in allowed_rules
            if rule.get('rule_id')
        ],
        'rules': allowed_rules,
        'blocked_rules': blocked_rules,
    })


def _sources_view() -> Any:
    service = get_doc_flow_service()
    rule_id = request.args.get('rule_id') or ''
    if not rule_id:
        return _fail('DOC_FLOW_RULE_INVALID', '缺少 rule_id', 400)
    filters = _filters_from_args()
    for key in ('source_doc_type', 'target_doc_type',
                'source_line_type', 'target_line_type'):
        value = request.args.get(key)
        if value:
            filters[key] = value
    try:
        data = service.list_sources(
            rule_id,
            filters=filters,
            include_zero_open=(request.args.get('include_zero_open') or '')
            .lower() in ('1', 'true', 'yes'),
            page=_as_int(request.args.get('page'), 1),
            page_size=_as_int(request.args.get('page_size'), 20),
            source_item=request.args.get('source_item') or '')
    except DocFlowServiceError as error:
        return _fail(error.code, error.message, error.status)
    return _ok(data)


def _sources_query_view() -> Any:
    """[S7-03] 只读选单/追加选单查询（push/select/append + 类型/过滤/排序）。"""
    service = get_doc_flow_service()
    payload = _json_payload()
    if not isinstance(payload, dict):
        return _fail('DOC_FLOW_SELECTION_INVALID', '请求体必须是 JSON 对象', 400)
    rule_id = payload.get('rule_id') or request.args.get('rule_id') or ''
    if not rule_id:
        return _fail('DOC_FLOW_RULE_INVALID', '缺少 rule_id', 400)
    try:
        rule = service._require_rule(rule_id)
    except DocFlowServiceError as error:
        return _error_response(error)
    denied = _forbidden(rule.get('source_bo'))
    if denied is not None:
        return denied
    try:
        data = service.query_sources(rule_id, payload)
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data)


def _derive_actor() -> str:
    """[S9-5-U3] 派生审计执行者仅由服务端认证上下文注入，忽略客户端字段。"""
    user = current_user_info()
    if isinstance(user, dict):
        name = (user.get('username') or user.get('user_name')
                or user.get('user_id'))
        if name not in (None, ''):
            return str(name)
    return 'doc_flow_api'


def _derive_view() -> Any:
    service = get_doc_flow_service()
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return _fail('DOC_FLOW_QTY_INVALID', '请求体必须是 JSON 对象', 400)
    if not payload.get('rule_id'):
        return _fail('DOC_FLOW_QTY_INVALID', '缺少 rule_id', 400)
    try:
        rule = service._require_rule(payload.get('rule_id'))
    except DocFlowServiceError as error:
        return _error_response(error)
    denied = _forbidden(rule.get('source_bo'))
    if denied is not None:
        return denied
    for target_key in ('target_bo', 'target_line_bo'):
        denied = _forbidden_action(rule.get(target_key), 'crud_create')
        if denied is not None:
            return denied
    try:
        data = service.derive(payload, derived_by=_derive_actor(),
                              trace_id=get_trace_id() or '')
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data, '已生成 {0} 条下游边'.format(data.get('total_edges', 0)))


def _check_rule_permission(rule: Dict[str, Any], *,
                           include_target: bool = True) -> Any:
    denied = _forbidden(rule.get('source_bo'))
    if denied is not None:
        return denied
    if include_target:
        denied = _forbidden(rule.get('target_bo'))
        if denied is not None:
            return denied
        denied = _forbidden(rule.get('target_line_bo'))
        if denied is not None:
            return denied
    return None


def _validate_rule_view() -> Any:
    service = get_doc_flow_service()
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return _fail('DOC_FLOW_RULE_INVALID', '请求体必须是 JSON 对象', 400)
    denied = _require_any_permission(
        [RULE_MANAGE_PERMISSION, RULE_READ_PERMISSION])
    if denied is not None:
        return denied
    rule_for_perm = payload.get('rule')
    if not isinstance(rule_for_perm, dict) and payload.get('rule_id'):
        try:
            rule_for_perm = service._require_rule(payload.get('rule_id'))
        except DocFlowServiceError as error:
            return _fail(error.code, error.message, error.status)
    if isinstance(rule_for_perm, dict):
        denied = _check_rule_permission(rule_for_perm, include_target=False)
        if denied is not None:
            return denied
    try:
        result = service.validate_rule_payload(payload)
    except DocFlowServiceError as error:
        return _fail(error.code, error.message, error.status, data=error.details)
    if not result.get('valid'):
        first = (result.get('issues') or [{}])[0]
        return _fail('DOC_FLOW_RULE_INVALID',
                     first.get('message') or '规则校验失败', 400, data=result)
    return _ok(result)


def _simulate_rule_view() -> Any:
    service = get_doc_flow_service()
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return _fail('DOC_FLOW_QTY_INVALID', '请求体必须是 JSON 对象', 400)
    if not payload.get('rule_id'):
        return _fail('DOC_FLOW_QTY_INVALID', '缺少 rule_id', 400)
    try:
        rule = service._require_rule(payload.get('rule_id'))
    except DocFlowServiceError as error:
        return _fail(error.code, error.message, error.status)
    denied = _forbidden(rule.get('source_bo'))
    if denied is not None:
        return denied
    for target_key in ('target_bo', 'target_line_bo'):
        denied = _forbidden_action(rule.get(target_key), 'crud_create')
        if denied is not None:
            return denied
    try:
        data = service.simulate(payload)
    except DocFlowServiceError as error:
        return _fail(error.code, error.message, error.status, data=error.details)
    return _ok(data)


def _edges_view() -> Any:
    service = get_doc_flow_service()
    kwargs = {key: request.args.get(key) for key in _EDGE_ARGS
              if request.args.get(key) not in (None, '')}
    if not kwargs:
        return _fail('DOC_FLOW_EDGE_FILTER_REQUIRED',
                     '至少提供一个追溯条件（source_bo+source_id 或 target_bo+target_id）',
                     400)
    for key in ('source_bo', 'target_bo'):
        denied = _forbidden(kwargs.get(key))
        if denied is not None:
            return denied
    if kwargs.get('expand'):
        scope_bo = kwargs.get('source_bo') or kwargs.get('target_bo')
        denied = _forbidden(scope_bo)
        if denied is not None:
            return denied
    try:
        data = service.list_edges(**kwargs)
    except DocFlowServiceError as error:
        return _fail(error.code, error.message, error.status)
    if kwargs.get('edge_ids'):
        # [S9 补充] edge_ids 精确查询无法在查询前按 BO 鉴权：逐边按源/目标对象过滤
        items = []
        for item in (data.get('items') or []):
            denied = _forbidden(item.get('source_bo'))
            if denied is None:
                denied = _forbidden(item.get('target_bo'))
            if denied is None:
                items.append(item)
        data = dict(data)
        data['items'] = items
        data['total'] = len(items)
    return _ok(data)


def _trace_view() -> Any:
    """头→行展开追溯：`bo` + `id`（id 可传单据头或行）。"""
    service = get_doc_flow_service()
    bo = (request.args.get('bo') or '').strip()
    record_id = (request.args.get('id') or '').strip()
    if not bo or not record_id:
        return _fail('DOC_FLOW_TRACE_ARGS_REQUIRED', '缺少 bo 或 id', 400)
    denied = _forbidden(bo)
    if denied is not None:
        return denied
    try:
        data = service.trace_records(bo, record_id)
    except DocFlowServiceError as error:
        return _fail(error.code, error.message, error.status)
    return _ok(data)


# ----------------------------------------------------------------------
# L25 S4 管理 API 视图
# ----------------------------------------------------------------------
def _expected_version_from_request(payload: Dict[str, Any]) -> Any:
    if payload.get('expected_version') is not None:
        return payload.get('expected_version')
    for header in ('If-Match', 'X-Expected-Version'):
        raw = request.headers.get(header)
        if raw not in (None, ''):
            return str(raw).strip('"')
    return None


def _payload_rule(payload: Any) -> Any:
    if isinstance(payload, dict) and isinstance(payload.get('rule'), dict):
        return dict(payload['rule'])
    return payload


def _rule_detail_permission(rule: Dict[str, Any]) -> Any:
    user = current_user_info()
    if user is None:
        return None
    if any(user_has_permission(user, code) for code in (
            RULE_MANAGE_PERMISSION, RULE_READ_PERMISSION)):
        return None
    for key in ('source_bo', 'target_bo'):
        bo_id = str(rule.get(key) or '').strip()
        if bo_id and evaluate(user, bo_id, 'crud_read').allowed:
            return None
    return _fail('DOC_FLOW_FORBIDDEN', '无权访问规则', 403)


def _rule_detail_view(rule_id: str) -> Any:
    denied = _require_any_permission(
        [RULE_MANAGE_PERMISSION, RULE_READ_PERMISSION])
    if denied is not None:
        return denied
    try:
        detail = _admin_service().get_detail(rule_id)
    except DocFlowServiceError as error:
        return _error_response(error)
    denied = _rule_detail_permission(detail.get('rule') or {})
    if denied is not None:
        return denied
    return _ok(detail)


def _create_rule_view() -> Any:
    denied = _require_any_permission([RULE_MANAGE_PERMISSION])
    if denied is not None:
        return denied
    payload = _json_payload()
    if not isinstance(payload, dict):
        return _fail('DOC_FLOW_RULE_INVALID', '请求体必须是 JSON 对象', 400)
    rule = _payload_rule(payload)
    if not isinstance(rule, dict):
        return _fail('DOC_FLOW_RULE_INVALID', 'rule 必须是对象', 400)
    try:
        data = _admin_service().save_draft(
            rule,
            expected_version=_expected_version_from_request(payload),
            change_summary=str(payload.get('change_summary') or ''),
            based_on_version=payload.get('based_on_version'),
            actor=payload.get('actor'))
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data, '草稿已保存')


def _update_rule_view(rule_id: str) -> Any:
    denied = _require_any_permission([RULE_MANAGE_PERMISSION])
    if denied is not None:
        return denied
    payload = _json_payload()
    if not isinstance(payload, dict):
        return _fail('DOC_FLOW_RULE_INVALID', '请求体必须是 JSON 对象', 400)
    rule = _payload_rule(payload)
    if not isinstance(rule, dict):
        return _fail('DOC_FLOW_RULE_INVALID', 'rule 必须是对象', 400)
    try:
        data = _admin_service().update_draft(
            rule_id, rule,
            expected_version=_expected_version_from_request(payload),
            change_summary=str(payload.get('change_summary') or ''),
            based_on_version=payload.get('based_on_version'),
            actor=payload.get('actor'))
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data, '草稿已更新')


def _publish_rule_view(rule_id: str) -> Any:
    denied = _require_any_permission([RULE_MANAGE_PERMISSION])
    if denied is not None:
        return denied
    payload = _json_payload()
    if not isinstance(payload, dict):
        payload = {}
    try:
        data = _admin_service().publish(
            rule_id,
            version_no=payload.get('version_no'),
            expected_version=_expected_version_from_request(payload),
            change_summary=str(payload.get('change_summary') or ''),
            package_ref=payload.get('package_ref'),
            actor=payload.get('actor'))
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data, '规则已发布')


def _deprecate_rule_view(rule_id: str) -> Any:
    denied = _require_any_permission([RULE_MANAGE_PERMISSION])
    if denied is not None:
        return denied
    payload = _json_payload()
    if not isinstance(payload, dict):
        payload = {}
    try:
        data = _admin_service().deprecate(
            rule_id,
            expected_version=_expected_version_from_request(payload),
            change_summary=str(payload.get('change_summary') or ''),
            package_ref=payload.get('package_ref'),
            actor=payload.get('actor'))
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data, '规则已停用')


def _rollback_rule_view(rule_id: str) -> Any:
    denied = _require_any_permission([RULE_MANAGE_PERMISSION])
    if denied is not None:
        return denied
    payload = _json_payload()
    if not isinstance(payload, dict):
        return _fail('DOC_FLOW_RULE_INVALID', '请求体必须是 JSON 对象', 400)
    version_no = payload.get('version_no')
    if version_no in (None, ''):
        version_no = payload.get('to_version')
    try:
        version_no = int(version_no)
    except (TypeError, ValueError):
        return _fail('DOC_FLOW_RULE_INVALID', '缺少有效的 version_no', 400)
    try:
        data = _admin_service().rollback(
            rule_id, version_no,
            expected_version=_expected_version_from_request(payload),
            change_summary=str(payload.get('change_summary') or ''),
            package_ref=payload.get('package_ref'),
            actor=payload.get('actor'))
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data, '规则已回滚')


def _rule_revisions_view(rule_id: str) -> Any:
    denied = _require_any_permission([RULE_MANAGE_PERMISSION])
    if denied is not None:
        return denied
    include_snapshot = (request.args.get('include_snapshot') or '') \
        .lower() in ('1', 'true', 'yes')
    try:
        data = _admin_service().list_revisions(
            rule_id, include_snapshot=include_snapshot)
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data)


def _rule_revision_detail_view(rule_id: str, version_no: int) -> Any:
    denied = _require_any_permission([RULE_MANAGE_PERMISSION])
    if denied is not None:
        return denied
    try:
        data = _admin_service().get_revision(rule_id, version_no)
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data)


def _rule_diff_view(rule_id: str) -> Any:
    denied = _require_any_permission([RULE_MANAGE_PERMISSION])
    if denied is not None:
        return denied
    raw_from = request.args.get('from') or request.args.get('from_version')
    raw_to = request.args.get('to') or request.args.get('to_version')
    try:
        from_version = int(raw_from)
        to_version = int(raw_to)
    except (TypeError, ValueError):
        return _fail('DOC_FLOW_RULE_INVALID',
                     '需要有效的 from/to 版本号', 400)
    try:
        data = _admin_service().diff(rule_id, from_version, to_version)
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data)


def _rule_baseline_diff_view(rule_id: str) -> Any:
    """[S7-06] 平台基线 vs 租户覆盖 diff（只读，不自动覆盖）。"""
    denied = _require_any_permission([RULE_MANAGE_PERMISSION, RULE_READ_PERMISSION])
    if denied is not None:
        return denied
    try:
        data = _admin_service().diff_baseline(rule_id)
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data)


def _rule_xml_view(rule_id: str) -> Any:
    """[S7-06] 规则快照 XML 只读视图。"""
    denied = _require_any_permission([RULE_MANAGE_PERMISSION, RULE_READ_PERMISSION])
    if denied is not None:
        return denied
    raw_version = request.args.get('version') or request.args.get('version_no')
    try:
        version_no = int(raw_version) if raw_version not in (None, '') else None
    except (TypeError, ValueError):
        return _fail('DOC_FLOW_RULE_INVALID', '版本号非法', 400)
    try:
        xml_text = _admin_service().export_rule_xml(rule_id, version_no)
    except DocFlowServiceError as error:
        return _error_response(error)
    from flask import make_response
    response = make_response(xml_text, 200)
    response.headers['Content-Type'] = 'application/xml; charset=utf-8'
    return response


def _rule_copy_view(rule_id: str) -> Any:
    """[S7-06] 复制规则/版本为新草稿。"""
    denied = _require_any_permission([RULE_MANAGE_PERMISSION])
    if denied is not None:
        return denied
    payload = _json_payload()
    if not isinstance(payload, dict):
        return _fail('DOC_FLOW_RULE_INVALID', '请求体必须是 JSON 对象', 400)
    raw_version = payload.get('source_version_no')
    try:
        source_version_no = (
            int(raw_version) if raw_version not in (None, '') else None)
    except (TypeError, ValueError):
        return _fail('DOC_FLOW_RULE_INVALID', 'source_version_no 非法', 400)
    try:
        data = _admin_service().copy_draft(
            rule_id, new_rule_id=payload.get('new_rule_id') or None,
            source_version_no=source_version_no,
            change_summary=payload.get('change_summary') or '')
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data, '已复制为草稿')


def _lookups_view() -> Any:
    denied = _require_any_permission([
        LOOKUP_MANAGE_PERMISSION, RULE_MANAGE_PERMISSION,
        LOOKUP_READ_PERMISSION, RULE_READ_PERMISSION])
    if denied is not None:
        return denied
    effective = (request.args.get('effective') or '') \
        .lower() in ('1', 'true', 'yes')
    try:
        data = _admin_service().list_lookups(effective=effective)
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data)


def _lookup_detail_view(lookup_code: str) -> Any:
    denied = _require_any_permission([
        LOOKUP_MANAGE_PERMISSION, RULE_MANAGE_PERMISSION,
        LOOKUP_READ_PERMISSION, RULE_READ_PERMISSION])
    if denied is not None:
        return denied
    effective = (request.args.get('effective') or '')
    effective = effective.lower() in ('1', 'true', 'yes') if effective else True
    try:
        data = _admin_service().get_lookup(lookup_code, effective=effective)
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data)


def _lookup_replace_view(lookup_code: str) -> Any:
    denied = _require_any_permission([LOOKUP_MANAGE_PERMISSION])
    if denied is not None:
        return denied
    payload = _json_payload()
    if isinstance(payload, list):
        rows = payload
        tenant_id = None
        actor = None
    elif isinstance(payload, dict):
        rows = payload.get('rows')
        if rows is None:
            rows = payload.get('items')
        tenant_id = payload.get('tenant_id')
        actor = payload.get('actor')
    else:
        return _fail('DOC_FLOW_RULE_INVALID', '请求体必须是 JSON 对象或数组', 400)
    try:
        data = _admin_service().replace_lookup(
            lookup_code, rows, tenant_id=tenant_id, actor=actor)
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data, '码表已保存')


def _lookup_delete_view(lookup_code: str) -> Any:
    denied = _require_any_permission([LOOKUP_MANAGE_PERMISSION])
    if denied is not None:
        return denied
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        payload = {}
    tenant_id = payload.get('tenant_id')
    if tenant_id is None:
        tenant_id = request.args.get('tenant_id')
    try:
        data = _admin_service().delete_lookup(
            lookup_code, tenant_id=tenant_id, actor=payload.get('actor'))
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data, '码表已删除')


def _metrics_query_view() -> Any:
    """[S9-1] 通用累计指标只读查询（批量/单条统一 envelope，零写入）。"""
    payload = _json_payload()
    if not isinstance(payload, dict):
        return _fail('DOC_FLOW_METRIC_INVALID', '请求体必须是 JSON 对象', 400)
    subjects = payload.get('subjects')
    if not isinstance(subjects, list):
        subjects = [payload.get('subject')]
    for subject in subjects:
        if isinstance(subject, dict):
            denied = _forbidden(subject.get('bo'))
            if denied is not None:
                return denied
    service = get_doc_flow_service()
    try:
        data = service.query_metrics(payload)
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data)


def _reversal_preview_view() -> Any:
    """[S9-1] 逆向预检（零写入）。"""
    payload = _json_payload()
    if not isinstance(payload, dict):
        return _fail('DOC_FLOW_METRIC_INVALID', '请求体必须是 JSON 对象', 400)
    subject = payload.get('subject')
    if isinstance(subject, dict):
        denied = _forbidden(subject.get('bo'))
        if denied is not None:
            return denied
    service = get_doc_flow_service()
    try:
        data = service.reversal_preview(payload)
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data)


def _returnable_preview_view() -> Any:
    """[S9-1] 退货正向可退量预检（零写入）。"""
    payload = _json_payload()
    if not isinstance(payload, dict):
        return _fail('DOC_FLOW_METRIC_INVALID', '请求体必须是 JSON 对象', 400)
    subject = payload.get('subject')
    if isinstance(subject, dict):
        denied = _forbidden(subject.get('bo'))
        if denied is not None:
            return denied
    service = get_doc_flow_service()
    try:
        data = service.returnable_preview(payload)
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data)


def _adjust_preview_view() -> Any:
    """[L25 U4-02] 调整预检（零写入，复用 S9-1 预览）。"""
    payload = _json_payload()
    if not isinstance(payload, dict):
        return _fail('DOC_FLOW_METRIC_INVALID', '请求体必须是 JSON 对象', 400)
    subject = payload.get('subject')
    if isinstance(subject, dict):
        denied = _forbidden(subject.get('bo'))
        if denied is not None:
            return denied
    service = get_doc_flow_service()
    try:
        data = service.adjust_preview(payload)
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data)


def _adjust_apply_view() -> Any:
    """[L25 U4-02] 调整命令（写路径：normal 派生 / 结构化追加原语同事务）。"""
    service = get_doc_flow_service()
    payload = _json_payload()
    if not isinstance(payload, dict):
        return _fail('DOC_FLOW_QTY_INVALID', '请求体必须是 JSON 对象', 400)
    if not payload.get('rule_id'):
        return _fail('DOC_FLOW_RULE_NOT_FOUND', '缺少 rule_id', 404)
    try:
        rule = service._require_rule(payload.get('rule_id'))
    except DocFlowServiceError as error:
        return _error_response(error)
    denied = _forbidden(rule.get('source_bo'))
    if denied is not None:
        return denied
    for target_key in ('target_bo', 'target_line_bo'):
        denied = _forbidden_action(rule.get(target_key), 'crud_create')
        if denied is not None:
            return denied
    try:
        data = service.adjust_apply(
            payload, derived_by=_derive_actor(),
            trace_id=get_trace_id() or '')
    except DocFlowServiceError as error:
        return _error_response(error)
    return _ok(data, '调整已提交')


# ----------------------------------------------------------------------
# 路由壳
# ----------------------------------------------------------------------
@doc_flow_bp.route('/rules', methods=['GET'])
@login_required
def list_rules_route():
    return _rules_view()


@doc_flow_bp.route('/sources', methods=['GET'])
@login_required
def list_sources_route():
    return _sources_view()


@doc_flow_bp.route('/sources/query', methods=['POST'])
@login_required
def query_sources_route():
    return _sources_query_view()


@doc_flow_bp.route('/rules/effective', methods=['GET'])
@login_required
def effective_rules_route():
    return _rules_effective_view()


@doc_flow_bp.route('/capabilities', methods=['GET'])
@login_required
def capabilities_route():
    return _capabilities_view()


@doc_flow_bp.route('/rules/validate', methods=['POST'])
@login_required
def validate_rule_route():
    return _validate_rule_view()


@doc_flow_bp.route('/rules/simulate', methods=['POST'])
@login_required
def simulate_rule_route():
    return _simulate_rule_view()


@doc_flow_bp.route('/derive', methods=['POST'])
@login_required
def derive_route():
    return _derive_view()


@doc_flow_bp.route('/edges', methods=['GET'])
@login_required
def list_edges_route():
    return _edges_view()


@doc_flow_bp.route('/trace', methods=['GET'])
@login_required
def trace_route():
    return _trace_view()


@doc_flow_bp.route('/metrics/snapshot', methods=['GET'])
@login_required
def metrics_snapshot_route():
    """[L25 B3] 指标声明只读规范化快照 + base_hash（无租户覆盖）。"""
    from meta.core.doc_flow_metrics import (
        DocFlowMetricsError, metrics_declaration_snapshot,
    )
    try:
        data = metrics_declaration_snapshot()
    except DocFlowMetricsError as error:
        return _fail(error.code, error.message, error.status)
    return _ok(data)


@doc_flow_bp.route('/metrics/query', methods=['POST'])
@login_required
def metrics_query_route():
    return _metrics_query_view()


@doc_flow_bp.route('/reversal/preview', methods=['POST'])
@login_required
def reversal_preview_route():
    return _reversal_preview_view()


@doc_flow_bp.route('/returnable/preview', methods=['POST'])
@login_required
def returnable_preview_route():
    return _returnable_preview_view()


@doc_flow_bp.route('/adjust/preview', methods=['POST'])
@login_required
def adjust_preview_route():
    return _adjust_preview_view()


@doc_flow_bp.route('/adjust/apply', methods=['POST'])
@login_required
def adjust_apply_route():
    return _adjust_apply_view()


# ----------------------------------------------------------------------
# L25 S4 管理路由（规则生命周期 / 版本 / 码表）
# ----------------------------------------------------------------------
@doc_flow_bp.route('/rules', methods=['POST'])
@login_required
def create_rule_route():
    return _create_rule_view()


@doc_flow_bp.route('/rules/<rule_id>', methods=['GET'])
@login_required
def get_rule_route(rule_id):
    return _rule_detail_view(rule_id)


@doc_flow_bp.route('/rules/<rule_id>', methods=['PUT'])
@login_required
def update_rule_route(rule_id):
    return _update_rule_view(rule_id)


@doc_flow_bp.route('/rules/<rule_id>/publish', methods=['POST'])
@login_required
def publish_rule_route(rule_id):
    return _publish_rule_view(rule_id)


@doc_flow_bp.route('/rules/<rule_id>/deprecate', methods=['POST'])
@login_required
def deprecate_rule_route(rule_id):
    return _deprecate_rule_view(rule_id)


@doc_flow_bp.route('/rules/<rule_id>/rollback', methods=['POST'])
@login_required
def rollback_rule_route(rule_id):
    return _rollback_rule_view(rule_id)


@doc_flow_bp.route('/rules/<rule_id>/revisions', methods=['GET'])
@login_required
def list_rule_revisions_route(rule_id):
    return _rule_revisions_view(rule_id)


@doc_flow_bp.route('/rules/<rule_id>/revisions/<int:version_no>',
                   methods=['GET'])
@login_required
def get_rule_revision_route(rule_id, version_no):
    return _rule_revision_detail_view(rule_id, version_no)


@doc_flow_bp.route('/rules/<rule_id>/diff', methods=['GET'])
@login_required
def diff_rule_route(rule_id):
    return _rule_diff_view(rule_id)


@doc_flow_bp.route('/rules/<rule_id>/baseline-diff', methods=['GET'])
@login_required
def baseline_diff_rule_route(rule_id):
    return _rule_baseline_diff_view(rule_id)


@doc_flow_bp.route('/rules/<rule_id>/xml', methods=['GET'])
@login_required
def xml_rule_route(rule_id):
    return _rule_xml_view(rule_id)


@doc_flow_bp.route('/rules/<rule_id>/copy', methods=['POST'])
@login_required
def copy_rule_route(rule_id):
    return _rule_copy_view(rule_id)


@doc_flow_bp.route('/lookups', methods=['GET'])
@login_required
def list_lookups_route():
    return _lookups_view()


@doc_flow_bp.route('/lookups/<lookup_code>', methods=['GET'])
@login_required
def get_lookup_route(lookup_code):
    return _lookup_detail_view(lookup_code)


@doc_flow_bp.route('/lookups/<lookup_code>', methods=['PUT'])
@login_required
def replace_lookup_route(lookup_code):
    return _lookup_replace_view(lookup_code)


@doc_flow_bp.route('/lookups/<lookup_code>', methods=['DELETE'])
@login_required
def delete_lookup_route(lookup_code):
    return _lookup_delete_view(lookup_code)