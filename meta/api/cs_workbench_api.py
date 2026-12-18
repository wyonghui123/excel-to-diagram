# -*- coding: utf-8 -*-
"""客服工作台 API（cs_case_view 只读查询投影 + 详情侧栏）。

依据: docs/specs/spec-commerce-after-sales-customer-service-2026-12-17.md
      §5.2 / §7 / §9 T7

路由（v1）:
  GET /api/v1/cs/workbench/cases        工作台列表（筛选 / 多键排序 / 分页 / 关键字）
  GET /api/v1/cs/workbench/cases/<id>   详情 + 侧栏（订单 / 售后 / 证据 / 知识占位）

权限: cs_workbench:view；租户隔离 + 店铺数据范围（allowed_shop_ids）。
委托动作（claim / assign / reply 等）在 T8 接入，本模块只读。
"""
from __future__ import annotations

import csv
import io
from functools import wraps

from flask import Blueprint, Response, g, request

from meta.api._response_contract import error_response, ok, ok_list
from meta.services import attachment_service as attachment_svc
from meta.services.attachment_service import AttachmentError
from meta.services.auth_middleware import login_required, require_permission
from meta.services.omni_common import as_int, write_audit
from meta.services.omni_cs_action_service import (
    CsActionError,
    CsActionService,
)
from meta.services.omni_cs_workbench_service import CaseWorkbenchService

cs_workbench_bp = Blueprint('cs_workbench', __name__)

_data_source = None

_RESERVED_PARAMS = ('page', 'page_size', 'keyword', 'ordering')


def init_cs_workbench_api(data_source=None) -> None:
    """注入应用数据源（app_builder / server 调用）。"""
    global _data_source
    _data_source = data_source


def _get_data_source():
    if _data_source is not None:
        return _data_source
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _handle(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ValueError as exc:
            return error_response(str(exc), code='CS_WORKBENCH_INVALID_PARAM',
                                  status=400)

    return wrapper


def _allowed_shop_ids():
    """沿用既有店铺数据范围口径（与 omni 读模型一致）。"""
    user = getattr(g, 'current_user', None) or {}
    if not isinstance(user, dict):
        return None
    for key in ('data_scope_shop_ids', 'manageable_shop_ids', 'shop_ids',
                'data_scope_channel_shop_ids'):
        value = user.get(key)
        if value:
            return [as_int(item) for item in value if as_int(item)]
    return None


@cs_workbench_bp.route('/api/v1/cs/workbench/cases', methods=['GET'])
@login_required
@require_permission('cs_workbench:view')
@_handle
def list_workbench_cases():
    filters = {
        key: value for key, value in request.args.items()
        if key not in _RESERVED_PARAMS
    }
    result = CaseWorkbenchService(_get_data_source()).list_cases(
        filters=filters,
        keyword=request.args.get('keyword'),
        page=request.args.get('page', 1),
        page_size=request.args.get('page_size', 20),
        ordering=request.args.get('ordering'),
        allowed_shop_ids=_allowed_shop_ids(),
    )
    return ok_list(result['items'], total=result['total'],
                   page=result['page'], page_size=result['page_size'])


@cs_workbench_bp.route('/api/v1/cs/workbench/cases/<int:case_id>',
                       methods=['GET'])
@login_required
@require_permission('cs_workbench:view')
@_handle
def get_workbench_case(case_id: int):
    reveal = str(request.args.get('reveal_sensitive')
                 or request.args.get('reveal_pii') or '').lower() in (
                     '1', 'true', 'yes')
    if reveal and not _has_any_permission(('pii:view', 'case:sensitive_read')):
        return error_response('缺少敏感信息查看权限（pii:view）',
                              code='CS_PII_REVEAL_FORBIDDEN', status=403)
    detail = CaseWorkbenchService(_get_data_source()).get_case_detail(
        case_id, allowed_shop_ids=_allowed_shop_ids(),
        reveal_pii=reveal, actor=_actor())
    if detail is None:
        return error_response('案例不存在或无权访问',
                              code='CS_CASE_NOT_FOUND', status=404)
    return ok(detail)


def _has_any_permission(codes) -> bool:
    perms = _permissions()
    return '*' in perms or any(code in perms for code in codes)


# ---------------------------------------------------------------- T8 委托动作
def _permissions():
    user = getattr(g, 'current_user', None) or {}
    if not isinstance(user, dict):
        return []
    perms = user.get('permissions')
    if isinstance(perms, (list, tuple, set)):
        return list(perms)
    return []


def _actor():
    user = getattr(g, 'current_user', None) or {}
    if not isinstance(user, dict):
        return ''
    return str(user.get('username') or user.get('user_id') or '')


def _json_body():
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else {}


@cs_workbench_bp.route(
    '/api/v1/cs/workbench/cases/<int:case_id>/actions/<action>',
    methods=['POST'])
@login_required
def submit_workbench_action(case_id: int, action: str):
    try:
        result = CsActionService(_get_data_source()).submit_action(
            case_id, action, _json_body(),
            actor=_actor(), permissions=_permissions(),
            allowed_shop_ids=_allowed_shop_ids())
    except CsActionError as exc:
        return error_response(str(exc).split(': ', 1)[-1],
                              code=exc.code, status=exc.status)
    return ok(result)


@cs_workbench_bp.route(
    '/api/v1/cs/workbench/cases/<int:case_id>/actions',
    methods=['GET'])
@login_required
@require_permission('cs_workbench:view')
def list_workbench_actions(case_id: int):
    items = CsActionService(_get_data_source()).list_actions(case_id)
    return ok({'items': items, 'total': len(items), 'read_only': True})


@cs_workbench_bp.route(
    '/api/v1/cs/workbench/case-actions/<int:action_id>/approve',
    methods=['POST'])
@login_required
def approve_workbench_action(action_id: int):
    body = _json_body()
    try:
        row = CsActionService(_get_data_source()).approve_action(
            action_id, actor=_actor(),
            comment=str(body.get('comment') or ''), permissions=_permissions())
    except CsActionError as exc:
        return error_response(str(exc).split(': ', 1)[-1],
                              code=exc.code, status=exc.status)
    return ok(row)


@cs_workbench_bp.route(
    '/api/v1/cs/workbench/case-actions/<int:action_id>/reject',
    methods=['POST'])
@login_required
def reject_workbench_action(action_id: int):
    body = _json_body()
    try:
        row = CsActionService(_get_data_source()).reject_action(
            action_id, actor=_actor(),
            comment=str(body.get('comment') or ''), permissions=_permissions())
    except CsActionError as exc:
        return error_response(str(exc).split(': ', 1)[-1],
                              code=exc.code, status=exc.status)
    return ok(row)


@cs_workbench_bp.route(
    '/api/v1/cs/workbench/case-actions/<int:action_id>/execute',
    methods=['POST'])
@login_required
def execute_workbench_action(action_id: int):
    body = _json_body()
    try:
        row = CsActionService(_get_data_source()).execute_approved(
            action_id, body.get('payload') or body,
            actor=_actor(), permissions=_permissions())
    except CsActionError as exc:
        return error_response(str(exc).split(': ', 1)[-1],
                              code=exc.code, status=exc.status)
    return ok(row)


# ---------------------------------------------------------------- T9 批量动作 / 导出
@cs_workbench_bp.route(
    '/api/v1/cs/workbench/cases/bulk-actions', methods=['POST'])
@cs_workbench_bp.route(
    '/api/v1/cs/workbench/cases/batch', methods=['POST'])
@login_required
def bulk_workbench_actions():
    body = _json_body()
    try:
        result = CsActionService(_get_data_source()).bulk_submit(
            body.get('case_ids'), body.get('action'),
            body.get('payload') or {},
            actor=_actor(), permissions=_permissions(),
            allowed_shop_ids=_allowed_shop_ids())
    except CsActionError as exc:
        return error_response(str(exc).split(': ', 1)[-1],
                              code=exc.code, status=exc.status)
    return ok(result)


_EXPORT_COLUMNS = (
    'case_no', 'case_type_code', 'domain', 'status', 'priority', 'assignee',
    'shop_id', 'order_no', 'after_sale_type', 'after_sale_status',
    'arbitration_status', 'first_response_due_at', 'first_response_breached',
    'due_at', 'due_breached', 'platform_deadline_at',
    'platform_deadline_breached', 'csat_score', 'customer_name', 'updated_at',
)


@cs_workbench_bp.route('/api/v1/cs/workbench/cases/export', methods=['GET'])
@login_required
@require_permission('cs_workbench:export')
@_handle
def export_workbench_cases():
    """导出工作台列表（仅脱敏投影字段；需 cs_workbench:export + 写审计）。"""
    filters = {
        key: value for key, value in request.args.items()
        if key not in _RESERVED_PARAMS
    }
    service = CaseWorkbenchService(_get_data_source())
    items = []
    page = 1
    while page <= 10:
        result = service.list_cases(
            filters=filters, keyword=request.args.get('keyword'),
            page=page, page_size=200, ordering=request.args.get('ordering'),
            allowed_shop_ids=_allowed_shop_ids())
        batch = result.get('items') or []
        items.extend(batch)
        if not batch or len(items) >= result.get('total', 0):
            break
        page += 1
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(_EXPORT_COLUMNS)
    for item in items:
        writer.writerow([
            '' if item.get(column) is None else item.get(column)
            for column in _EXPORT_COLUMNS
        ])
    write_audit(
        _get_data_source(), 'cs_workbench_export', 0, 'export',
        actor=_actor(),
        extra={'count': len(items),
               'filters': {key: str(value) for key, value in filters.items()},
               'keyword': request.args.get('keyword')})
    response = Response('\ufeff' + buffer.getvalue(),
                        mimetype='text/csv; charset=utf-8')
    response.headers['Content-Disposition'] = (
        'attachment; filename="cs_workbench_cases.csv"')
    return response


# ---------------------------------------------------------------- 侧栏元数据 / 列表 / 附件
def _declared_enum_entries(object_type: str, field_id: str,
                           data_source=None):
    """从 BO YAML 字段声明解析枚举 value/label。

    优先使用字段内联 `enum_values`；若字段声明了 `value_help.source.enum_type_id`
    （可扩展业务字典），则从 enum_values 运行时字典读取（支持后台扩展）。
    """
    from meta.core.declaration_loader import load_declaration

    declaration = load_declaration(object_type) or {}
    target = None
    for field in declaration.get('fields') or ():
        if isinstance(field, dict) and field.get('id') == field_id:
            target = field
            break
    if target is None:
        return []
    entries = []
    for item in target.get('enum_values') or ():
        if isinstance(item, dict):
            value = item.get('value')
            if value not in (None, ''):
                entries.append({'value': str(value),
                                'label': str(item.get('label') or value)})
        elif item not in (None, ''):
            entries.append({'value': str(item), 'label': str(item)})
    if entries:
        return entries
    source = ((target.get('value_help') or {}).get('source') or {})
    enum_type_id = source.get('enum_type_id') if isinstance(source, dict) else None
    if not enum_type_id:
        return []
    try:
        from meta.services.omni_common import rows
        found = rows(
            data_source or _get_data_source(),
            'SELECT code, name FROM enum_values '
            'WHERE enum_type_id = ? AND is_active = 1 '
            'ORDER BY sort_order, id',
            [enum_type_id])
        return [{'value': str(item.get('code')),
                 'label': str(item.get('name') or item.get('code'))}
                for item in found]
    except Exception:  # noqa: BLE001 - 字典缺失时返回空选项，不阻断页面
        return []


@cs_workbench_bp.route('/api/v1/cs/workbench/evidence-options', methods=['GET'])
@login_required
@require_permission('cs_workbench:view')
@_handle
def get_workbench_evidence_options():
    """证据上传表单枚举来自 case_evidence BO 声明/业务字典，不硬编码在页面。"""
    ds = _get_data_source()
    return ok({
        'scenes': _declared_enum_entries('case_evidence', 'scene', ds),
        'evidence_types': _declared_enum_entries(
            'case_evidence', 'evidence_type', ds),
        'subject_types': _declared_enum_entries(
            'case_evidence', 'subject_type', ds),
        'submitted_by_types': _declared_enum_entries(
            'case_evidence', 'submitted_by_type', ds),
        'results': _declared_enum_entries('case_evidence', 'result', ds),
    })


@cs_workbench_bp.route('/api/v1/cs/workbench/knowledge/options', methods=['GET'])
@login_required
@require_permission('cs_workbench:view')
@_handle
def get_workbench_knowledge_options():
    """知识反馈原因来自 kb_article_feedback BO 声明。"""
    return ok({
        'feedback_reasons': _declared_enum_entries(
            'kb_article_feedback', 'reason_code', _get_data_source()),
    })


@cs_workbench_bp.route(
    '/api/v1/cs/workbench/cases/<int:case_id>/evidence', methods=['GET'])
@login_required
@require_permission('cs_workbench:view')
@_handle
def list_workbench_case_evidence(case_id: int):
    data = CaseWorkbenchService(_get_data_source()).list_case_evidence(
        case_id, allowed_shop_ids=_allowed_shop_ids())
    if data is None:
        return error_response('案例不存在或无权访问',
                              code='CS_CASE_NOT_FOUND', status=404)
    return ok(data)


@cs_workbench_bp.route(
    '/api/v1/cs/workbench/cases/<int:case_id>/knowledge', methods=['GET'])
@login_required
@require_permission('cs_workbench:view')
@_handle
def list_workbench_case_knowledge(case_id: int):
    data = CaseWorkbenchService(_get_data_source()).list_case_knowledge(
        case_id, allowed_shop_ids=_allowed_shop_ids())
    if data is None:
        return error_response('案例不存在或无权访问',
                              code='CS_CASE_NOT_FOUND', status=404)
    return ok(data)


@cs_workbench_bp.route(
    '/api/v1/cs/workbench/cases/<int:case_id>/evidence/'
    '<int:evidence_id>/attachments',
    methods=['POST'])
@login_required
def upload_workbench_evidence_attachment(case_id: int, evidence_id: int):
    if not _has_any_permission(('cs_evidence:submit',)):
        return error_response('缺少举证上传权限（cs_evidence:submit）',
                              code='CS_EVIDENCE_UPLOAD_FORBIDDEN', status=403)
    if 'file' not in request.files:
        return error_response('缺少上传文件 file',
                              code='DATA_INVALID', status=400)
    if not CaseWorkbenchService(_get_data_source()).evidence_in_case(
            case_id, evidence_id, allowed_shop_ids=_allowed_shop_ids()):
        return error_response('举证记录不存在或不属于该案例',
                              code='CS_EVIDENCE_NOT_FOUND', status=404)
    user = getattr(g, 'current_user', None) or {}
    actor_name = str(user.get('username') or user.get('user_name')
                     or user.get('user_id') or 'system')
    actor_id = as_int(user.get('user_id') or user.get('id'))
    form = request.form
    try:
        result = attachment_svc.upload_and_link(
            request.files['file'], 'case_evidence', evidence_id,
            link_role=form.get('link_role') or 'supporting',
            category=form.get('category') or 'other',
            display_name=form.get('display_name') or None,
            description=form.get('description') or None,
            is_primary=str(form.get('is_primary') or '').lower() in (
                '1', 'true', 'yes'),
            visibility='internal',
            user={'user_id': actor_id, 'user_name': actor_name,
                  'is_admin': True})
    except AttachmentError as exc:
        return error_response(exc.message, code=exc.code, status=exc.status)
    except ValueError as exc:
        return error_response(str(exc), code='CS_EVIDENCE_UPLOAD_INVALID',
                              status=400)
    return ok(result, '上传成功')


# ---------------------------------------------------------------- T10 知识反馈
@cs_workbench_bp.route(
    '/api/v1/cs/workbench/knowledge/<int:article_id>/feedback',
    methods=['POST'])
@login_required
@require_permission('cs_workbench:view')
def submit_workbench_knowledge_feedback(article_id: int):
    try:
        result = CaseWorkbenchService(
            _get_data_source()).submit_knowledge_feedback(
            article_id, _json_body(), actor=_actor())
    except LookupError:
        return error_response('知识文章不存在或不可见',
                              code='CS_KNOWLEDGE_NOT_FOUND', status=404)
    except ValueError as exc:
        return error_response(str(exc), code='CS_KNOWLEDGE_FEEDBACK_INVALID',
                              status=400)
    return ok(result)
