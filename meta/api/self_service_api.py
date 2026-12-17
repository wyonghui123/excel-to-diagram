# -*- coding: utf-8 -*-
"""员工自助门户 HTTP API（T5，P0）。

统一前缀 /api/v1/self，仅挂 login_required：
  身份由 resolve_self_context 一次解析后下传服务层，服务内不二次解析。
"""
import logging
from functools import wraps
from typing import Any, Dict
from urllib.parse import quote

from flask import Blueprint, Response, g, request, stream_with_context
from werkzeug.exceptions import RequestEntityTooLarge

from meta.api._response_contract import error_response, ok
from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.auth_middleware import login_required
from meta.services import view_meta
from meta.services.employee_self_service_service import (
    SelfServiceError,
    cancel_request,
    document_for_download,
    empty_profile_shell,
    list_catalog,
    list_qualifications,
    list_requests,
    profile_snapshot,
    request_detail,
    resolve_self_context,
    submit_request,
)
from meta.services.helpdesk import HelpdeskService, HelpdeskServiceError
from meta.services.kb_article_service import (
    KbArticleService,
    KbArticleServiceError,
    ROLE_EMPLOYEE,
)

logger = logging.getLogger(__name__)

self_service_bp = Blueprint('self_service', __name__)

_data_source = None

# [B6-T4] 服务台/知识库业务错误码 → HTTP 状态（未登记按 400）
_SERVICE_ERROR_STATUS = {
    'KB_ARTICLE_NOT_FOUND': 404,
    'KB_FEEDBACK_INVALID': 400,
    'HELPDESK_CASE_NOT_FOUND': 404,
    'HELPDESK_ELIGIBILITY_DENIED': 403,
    'HELPDESK_CSAT_DUPLICATE': 409,
}


def init_self_service_api(data_source=None) -> None:
    """注入应用数据源（app_builder 调用）；未注入时回落到元数据库。"""
    global _data_source
    _data_source = data_source


def _get_data_source():
    if _data_source is not None:
        return _data_source
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _current_context(ds, allow_terminated: bool = False):
    user = getattr(g, 'current_user', None) or {}
    user_id = user.get('user_id') if isinstance(user, dict) else None
    if not user_id:
        raise SelfServiceError('登录态缺少用户标识', 'SELF_NO_USER', 401)
    return resolve_self_context(
        ds, int(user_id), allow_terminated=allow_terminated)


def _handle(fn):
    """SelfServiceError → 统一错误信封；参数错误 → 400。"""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except SelfServiceError as exc:
            return error_response(str(exc), code=exc.code,
                                  status=exc.status_code)
        except (HelpdeskServiceError, KbArticleServiceError) as exc:
            return error_response(
                getattr(exc, 'message', None) or str(exc),
                code=exc.code,
                status=_SERVICE_ERROR_STATUS.get(exc.code, 400))
        except ValueError as exc:
            from meta.services.skill_service import SkillServiceError
            from meta.services.skill_evidence_service import SkillEvidenceError
            if isinstance(exc, SkillEvidenceError):
                skill_evidence_status = {
                    'person_skill_evidence_required': 422,
                    'skill_forbidden': 403,
                    'person_skill_locked': 409,
                    'person_skill_not_found': 404,
                    'skill_evidence_duplicate': 409,
                    'skill_evidence_not_found': 404,
                }
                return error_response(
                    exc.message, code=exc.code,
                    status=skill_evidence_status.get(exc.code, exc.http_status))
            if isinstance(exc, SkillServiceError):
                status_map = {
                    'person_skill_not_found': 404,
                    'person_skill_duplicate': 409,
                    'person_skill_locked': 409,
                    'skill_not_found': 404,
                    'skill_inactive': 422,
                    'skill_forbidden': 403,
                    'person_skill_expiry_exceeds_default': 422,
                    'person_skill_expiry_before_acquired': 422,
                    'person_skill_level_invalid': 422,
                }
                return error_response(exc.message, code=exc.code,
                                      status=status_map.get(exc.code, 400))
            return error_response(str(exc), code='SELF_INVALID_PARAM',
                                  status=400)

    return wrapper


# [HCM P1 T14] 视图描述（列 / 详情分区）：只从对象 YAML 派生，页面不写死列
_PROFILE_BASIC_FACETS_BO = 'employee'
_PROFILE_CONTACT_FACETS_BO = 'person_profile'


def _attach_profile_view(data):
    """在档案快照上挂详情分区与四张子表列描述。"""
    data['detail_facets'] = (
        view_meta.detail_facets(
            _PROFILE_BASIC_FACETS_BO,
            dict(data.get('basic') or {}),
            skip_foreign_keys=True)
        + view_meta.detail_facets(
            _PROFILE_CONTACT_FACETS_BO, dict(data.get('profile') or {})))
    data['contact_columns'] = view_meta.list_columns(
        'person_contact', data.get('contacts') or [])
    data['identification_columns'] = view_meta.list_columns(
        'person_identification', data.get('identifications') or [])
    data['dependent_columns'] = view_meta.list_columns(
        'dependent', data.get('dependents') or [])
    data['qualification_columns'] = view_meta.list_columns(
        'qualification_holding', data.get('qualifications') or [],
        exclude=('holder_party_id',))
    return data


@self_service_bp.route('/api/v1/self/catalog', methods=['GET'])
@login_required
@_handle
def get_catalog():
    ds = _get_data_source()
    ctx = _current_context(ds)
    return ok({'items': list_catalog(ds, ctx)})


@self_service_bp.route('/api/v1/self/profile', methods=['GET'])
@login_required
@_handle
def get_profile():
    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    if (ctx.employment_status or 'active') == 'terminated':
        return ok(_attach_profile_view(empty_profile_shell()))
    return ok(_attach_profile_view(profile_snapshot(ds, ctx)))


@self_service_bp.route('/api/v1/self/qualifications', methods=['GET'])
@login_required
@_handle
def get_qualifications():
    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    items = list_qualifications(ds, ctx)
    # 本人资质：持有方恒为本人，收起该列（列定义仍取 YAML）
    return ok({'items': items,
               'list_columns': view_meta.list_columns(
                   'qualification_holding', items,
                   exclude=('holder_party_id',))})


@self_service_bp.route('/api/v1/self/requests', methods=['POST'])
@login_required
@_handle
def post_request():
    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    body = request.get_json(silent=True) or {}
    payload = dict(body)
    catalog_code = payload.pop('catalog_code', None)
    result = submit_request(ds, ctx, catalog_code, payload)
    return ok(result, '申请已提交')


@self_service_bp.route('/api/v1/self/requests', methods=['GET'])
@login_required
@_handle
def get_my_requests():
    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    cursor = request.args.get('cursor')
    limit = request.args.get('limit')
    result = list_requests(
        ds, ctx,
        status=request.args.get('status') or None,
        cursor=int(cursor) if cursor else None,
        limit=int(limit) if limit else 20)
    result['list_columns'] = view_meta.list_columns(
        'service_request', result.get('items') or [])
    return ok(result)


@self_service_bp.route(
    '/api/v1/self/requests/<int:request_id>', methods=['GET'])
@login_required
@_handle
def get_request_detail(request_id: int):
    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    data = request_detail(ds, ctx, request_id)
    data['detail_facets'] = view_meta.detail_facets(
        'service_request', dict(data.get('request') or {}))
    data['line_columns'] = view_meta.list_columns(
        'service_request_line', data.get('lines') or [])
    # 变更行：同一详情端点下发子表列描述（含逐行 current_value，由服务层求值）
    data['change_columns'] = view_meta.list_columns(
        'person_change_request_line',
        [detail for line in (data.get('lines') or [])
         for detail in (line.get('details') or [])])
    data['task_columns'] = view_meta.list_columns(
        'task', data.get('tasks') or [])
    data['document_columns'] = view_meta.list_columns(
        'person_document', data.get('documents') or [])
    return ok(data)


@self_service_bp.route(
    '/api/v1/self/requests/<int:request_id>/cancel', methods=['POST'])
@login_required
@_handle
def post_cancel_request(request_id: int):
    ds = _get_data_source()
    ctx = _current_context(ds)
    result = cancel_request(ds, ctx, request_id)
    return ok(result, '申请已撤销')


# P0 无签名 URL 基础设施：归属校验通过后受控流式返回（不走公共静态目录）。
@self_service_bp.route(
    '/api/v1/self/requests/<int:request_id>/documents/'
    '<int:document_id>/download', methods=['GET'])
@login_required
@_handle
def download_document(request_id: int, document_id: int):
    from meta.services import attachment_storage

    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    document = document_for_download(ds, ctx, request_id, document_id)
    storage = attachment_storage.get_storage()
    key = document['document_ref']
    if not storage.exists(key):
        raise SelfServiceError('文书文件不存在', 'SELF_DOCUMENT_NOT_FOUND', 404)
    base_name = ''.join(
        ch for ch in str(document.get('type_name') or
                         document.get('document_type_code') or 'document')
        if ch not in '\\/:*?"<>|\r\n').strip() or 'document'
    filename = '%s-%s.html' % (
        base_name, document.get('document_no') or document_id)
    headers = {
        'Content-Disposition':
            "attachment; filename=\"document-%d.html\"; filename*=UTF-8''%s"
            % (int(document_id), quote(filename)),
        'Cache-Control': 'no-store',
    }
    if document.get('legacy'):
        headers['X-Document-Legacy'] = 'true'
    return Response(
        stream_with_context(storage.iter_chunks(key)),
        mimetype='text/html; charset=utf-8',
        headers=headers)


@self_service_bp.errorhandler(RequestEntityTooLarge)
def _upload_too_large(_exc):
    return error_response('文件超过上限 10 MB', code='SELF_FILE_TOO_LARGE',
                          status=413)


@self_service_bp.route('/api/v1/self/attachments', methods=['POST'])
@login_required
@_handle
def post_attachment():
    """P1-K5 证据扫描件上传：仅传输，不产生业务行 / 事件 / 审计业务表。"""
    from meta.services.self_service_evidence_storage import (
        EvidenceUploadError,
        store_evidence,
    )

    if 'file' not in request.files:
        raise SelfServiceError('缺少上传文件 file', 'SELF_FILE_REQUIRED', 400)
    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    upload = request.files['file']
    try:
        storage_key = store_evidence(
            upload.stream,
            party_id=ctx.party_id,
            original_filename=upload.filename)
    except EvidenceUploadError as exc:
        raise SelfServiceError(exc.message, exc.code, exc.status_code)
    return ok({'storage_key': storage_key}, '上传成功')


# ----------------------------------------------------------------------
# [B5-T10] 我的福利：可参保计划 / 本人参保 / 家属
# ----------------------------------------------------------------------
@self_service_bp.route('/api/v1/self/benefits/plans', methods=['GET'])
@login_required
@_handle
def get_benefit_plans():
    """本人可参保计划（批量资格，不 N+1）。"""
    from meta.services import benefit_self_service

    ds = _get_data_source()
    ctx = _current_context(ds)
    return ok(benefit_self_service.list_available_plans(
        ds, ctx, request.args.get('as_of') or None))


@self_service_bp.route('/api/v1/self/benefits/enrollments', methods=['GET'])
@login_required
@_handle
def get_benefit_enrollments():
    from meta.services import benefit_self_service

    ds = _get_data_source()
    ctx = _current_context(ds)
    items = benefit_self_service.list_my_enrollments(ds, ctx)
    # 本人参保记录：员工/分组外键无展示意义，列定义仍取 YAML
    columns = view_meta.list_columns(
        'benefit_enrollment', items,
        exclude=('employee_id', 'benefit_group_id'))
    return ok({'items': items, 'list_columns': columns})


@self_service_bp.route('/api/v1/self/benefits/enrollments', methods=['POST'])
@login_required
@_handle
def post_benefit_enrollment():
    """员工自助参保：组解析 / 资格 / 窗口 / 重叠全部由服务层把关。"""
    from meta.services import benefit_self_service

    ds = _get_data_source()
    ctx = _current_context(ds)
    body = request.get_json(silent=True) or {}
    allowed = ('plan_id', 'option_id', 'plan_year_id', 'coverage_tier',
               'effective_from', 'effective_to', 'window_id')
    payload = {key: body.get(key) for key in allowed}
    result = benefit_self_service.enroll(ds, ctx, payload)
    return ok(result, '参保申请已保存为草稿')


@self_service_bp.route(
    '/api/v1/self/benefits/enrollments/<int:enrollment_id>/submit',
    methods=['POST'])
@login_required
@_handle
def post_benefit_enrollment_submit(enrollment_id: int):
    from meta.services import benefit_self_service

    ds = _get_data_source()
    ctx = _current_context(ds)
    return ok(benefit_self_service.submit(ds, ctx, enrollment_id),
              '参保已提交')


@self_service_bp.route(
    '/api/v1/self/benefits/enrollments/<int:enrollment_id>/cancel',
    methods=['POST'])
@login_required
@_handle
def post_benefit_enrollment_cancel(enrollment_id: int):
    from meta.services import benefit_self_service

    ds = _get_data_source()
    ctx = _current_context(ds)
    body = request.get_json(silent=True) or {}
    return ok(benefit_self_service.cancel(
        ds, ctx, enrollment_id, body.get('reason')), '参保已撤销')


@self_service_bp.route(
    '/api/v1/self/benefits/enrollments/<int:enrollment_id>/waive',
    methods=['POST'])
@login_required
@_handle
def post_benefit_enrollment_waive(enrollment_id: int):
    from meta.services import benefit_self_service

    ds = _get_data_source()
    ctx = _current_context(ds)
    body = request.get_json(silent=True) or {}
    return ok(benefit_self_service.waive(
        ds, ctx, enrollment_id, body.get('reason')), '已放弃参保')


@self_service_bp.route('/api/v1/self/benefits/dependents', methods=['GET'])
@login_required
@_handle
def get_benefit_dependents():
    from meta.services import benefit_self_service

    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    items = benefit_self_service.list_dependents(ds, ctx)
    return ok({'items': items,
               'list_columns': view_meta.list_columns('dependent', items)})


@self_service_bp.route(
    '/api/v1/self/benefits/enrollments/<int:enrollment_id>/dependents',
    methods=['POST'])
@login_required
@_handle
def post_benefit_enrollment_dependent(enrollment_id: int):
    from meta.services import benefit_self_service

    ds = _get_data_source()
    ctx = _current_context(ds)
    body = request.get_json(silent=True) or {}
    if body.get('dependent_id') in (None, ''):
        raise SelfServiceError('缺少 dependent_id', 'SELF_INVALID_PARAM', 400)
    return ok(benefit_self_service.add_dependent(
        ds, ctx, enrollment_id, body.get('dependent_id')), '家属已挂接')


@self_service_bp.route(
    '/api/v1/self/benefits/enrollments/<int:enrollment_id>/dependents/'
    '<int:dependent_id>', methods=['DELETE'])
@login_required
@_handle
def delete_benefit_enrollment_dependent(enrollment_id: int,
                                        dependent_id: int):
    from meta.services import benefit_self_service

    ds = _get_data_source()
    ctx = _current_context(ds)
    return ok(benefit_self_service.remove_dependent(
        ds, ctx, enrollment_id, dependent_id), '家属已解绑')


# ----------------------------------------------------------------------
# [B6/T5] 我的工资条：列表 / 明细 / PDF
# 身份一律由 resolve_self_context 解析，不接受前端传 employee_id；
# 未发布、已撤销、他人 id 统一 404（服务层 PAYSLIP_NOT_FOUND）。
# ----------------------------------------------------------------------
def _payslip_employee_id(ctx) -> int:
    employee_id = getattr(ctx, 'employee_id', None)
    if employee_id in (None, ''):
        raise SelfServiceError('登录态未关联员工档案', 'SELF_EMPLOYEE_MISSING', 404)
    return int(employee_id)


def _payslip_lookup(fn, *args):
    """服务层 PAYSLIP_NOT_FOUND（ValueError 前缀）→ 统一 404 语义错误。"""
    from meta.services import payroll_result_service

    try:
        return fn(*args)
    except ValueError as exc:
        if str(exc).startswith(payroll_result_service.CODE_PAYSLIP_NOT_FOUND):
            raise SelfServiceError(
                '工资条不存在', payroll_result_service.CODE_PAYSLIP_NOT_FOUND, 404)
        raise


@self_service_bp.route('/api/v1/self/payslips', methods=['GET'])
@login_required
@_handle
def get_payslips():
    from meta.services import payroll_result_service

    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    limit = request.args.get('limit')
    result = _payslip_lookup(
        payroll_result_service.list_employee_payslips,
        ds, current_tenant_id(), _payslip_employee_id(ctx),
        int(limit) if limit else payroll_result_service.DEFAULT_PAYSLIP_LIMIT)
    # 列描述只从 payslip YAML 派生；status 恒 PUBLISHED，不下发
    result['list_columns'] = view_meta.list_columns(
        'payslip', result.get('items') or [])
    return ok(result)


@self_service_bp.route('/api/v1/self/payslips/<int:payslip_id>', methods=['GET'])
@login_required
@_handle
def get_payslip_detail(payslip_id: int):
    from meta.services import payroll_result_service

    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    data = _payslip_lookup(
        payroll_result_service.get_employee_payslip,
        ds, current_tenant_id(), _payslip_employee_id(ctx), payslip_id)
    data['detail_facets'] = view_meta.detail_facets(
        'payslip', dict(data.get('payslip') or {}), skip_foreign_keys=True)
    lines = [line for group in (data.get('groups') or {}).values()
             for line in (group or [])]
    data['line_columns'] = view_meta.list_columns('payroll_result_line', lines)
    return ok(data)


@self_service_bp.route(
    '/api/v1/self/payslips/<int:payslip_id>/pdf', methods=['GET'])
@login_required
@_handle
def get_payslip_pdf(payslip_id: int):
    from meta.services import payroll_result_service, print_service

    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    # 先做归属校验：他人 / 未发布 / 已撤销一律 404，不进入渲染
    detail = _payslip_lookup(
        payroll_result_service.get_employee_payslip,
        ds, current_tenant_id(), _payslip_employee_id(ctx), payslip_id)
    user = getattr(g, 'current_user', None) or {}
    try:
        result = print_service.print_document(
            'payslip', 'payslip', str(payslip_id), trigger='download',
            operator=user if isinstance(user, dict) else None)
    except Exception as exc:  # 渲染 / 归档任一环节失败 → 500
        logger.warning('工资条 PDF 生成失败 payslip=%s: %s', payslip_id, exc)
        raise SelfServiceError('工资条 PDF 生成失败', 'PAYSLIP_PDF_FAILED', 500)
    period_code = str((detail.get('payslip') or {}).get('period_code')
                      or payslip_id)
    filename = 'payslip-%s.pdf' % period_code
    headers = {
        'Content-Disposition':
            "attachment; filename=\"payslip-%d.pdf\"; filename*=UTF-8''%s"
            % (int(payslip_id), quote(filename)),
        'Cache-Control': 'no-store',
    }
    return Response(result['pdf'], mimetype='application/pdf',
                    headers=headers)


# ─────────────────────────────────────────────────────────────────────────────
# [B6-T4 2026-12-15] 员工帮助中心（/api/v1/self/help/*）
#   所有接口按当前登录人过滤；工单仅 opened_by=当前用户；INTERNAL 消息由
#   服务层 SQL + 结果侧双重过滤，本层不序列化任何 INTERNAL 内容。
# ─────────────────────────────────────────────────────────────────────────────

def _declared_enum_entries(object_type: str, field_id: str):
    """读取 BO YAML 内联枚举的 value/label（前端不维护第二份分类白名单）。"""
    from meta.core.declaration_loader import load_declaration

    declaration = load_declaration(object_type) or {}
    entries = []
    for field in declaration.get('fields') or ():
        if not isinstance(field, dict) or field.get('id') != field_id:
            continue
        for item in field.get('enum_values') or ():
            if isinstance(item, dict):
                value = item.get('value')
                if value not in (None, ''):
                    entries.append({'value': str(value),
                                    'label': str(item.get('label') or value)})
            elif item not in (None, ''):
                entries.append({'value': str(item), 'label': str(item)})
        break
    return entries


@self_service_bp.route('/api/v1/self/help/types', methods=['GET'])
@login_required
@_handle
def get_help_types():
    """自助帮助中心元数据：可建单类型 / 分类 / 反馈原因全部来自配置。"""
    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    items = HelpdeskService(ds).list_help_types(
        org_id=getattr(ctx, 'org_unit_id', None))
    return ok({
        'items': items,
        'categories': _declared_enum_entries('kb_article', 'category_code'),
        'feedback_reasons': _declared_enum_entries(
            'kb_article_feedback', 'reason_code'),
        'feedback_sources': _declared_enum_entries(
            'kb_article_feedback', 'source'),
    })


@self_service_bp.route('/api/v1/self/help/articles', methods=['GET'])
@login_required
@_handle
def get_help_articles():
    ds = _get_data_source()
    _current_context(ds, allow_terminated=True)
    limit_text = request.args.get('limit')
    items = KbArticleService(ds).search_articles(
        q=request.args.get('q') or '',
        category=request.args.get('category') or '',
        limit=int(limit_text) if limit_text else 50,
        role=ROLE_EMPLOYEE)
    return ok({'items': items})


@self_service_bp.route(
    '/api/v1/self/help/articles/<int:article_id>', methods=['GET'])
@login_required
@_handle
def get_help_article_detail(article_id: int):
    ds = _get_data_source()
    _current_context(ds, allow_terminated=True)
    article = KbArticleService(ds).get_article(
        article_id, role=ROLE_EMPLOYEE)
    return ok(article)


@self_service_bp.route(
    '/api/v1/self/help/articles/<int:article_id>/feedback',
    methods=['POST'])
@login_required
@_handle
def post_help_article_feedback(article_id: int):
    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    body = request.get_json(silent=True) or {}
    result = KbArticleService(ds).submit_feedback(
        article_id, body.get('helpful'),
        reason_code=body.get('reason_code'),
        query_text=body.get('query_text') or '',
        source=body.get('source') or 'ARTICLE',
        user_id=str(ctx.user_id))
    return ok(result, '反馈已提交')


@self_service_bp.route('/api/v1/self/help/cases', methods=['POST'])
@login_required
@_handle
def post_help_case():
    ds = _get_data_source()
    ctx = _current_context(ds)
    body = request.get_json(silent=True) or {}
    case = HelpdeskService(ds).employee_open_ticket(
        {
            'case_type_code': (body.get('type')
                               or body.get('case_type_code') or ''),
            'title': body.get('title'),
            'description': body.get('description'),
            'reason_code': body.get('reason_code'),
            'reason_text': body.get('reason_text'),
        },
        opened_by=str(ctx.user_id),
        author_name=ctx.name or '',
        org_id=getattr(ctx, 'org_unit_id', None))
    return ok({'case': case}, '工单已提交')


@self_service_bp.route('/api/v1/self/help/cases', methods=['GET'])
@login_required
@_handle
def get_my_help_cases():
    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    items = HelpdeskService(ds).list_my_cases(
        str(ctx.user_id),
        status=request.args.get('status') or None,
        limit=request.args.get('limit') or 20)
    return ok({'items': items})


@self_service_bp.route(
    '/api/v1/self/help/cases/<int:case_id>', methods=['GET'])
@login_required
@_handle
def get_help_case_detail(case_id: int):
    ds = _get_data_source()
    ctx = _current_context(ds, allow_terminated=True)
    data = HelpdeskService(ds).employee_case_detail(
        case_id, str(ctx.user_id))
    return ok(data)


@self_service_bp.route(
    '/api/v1/self/help/cases/<int:case_id>/messages', methods=['POST'])
@login_required
@_handle
def post_help_case_message(case_id: int):
    ds = _get_data_source()
    ctx = _current_context(ds)
    body = request.get_json(silent=True) or {}
    message = HelpdeskService(ds).employee_post_message(
        case_id, body.get('body') or '', str(ctx.user_id),
        author_name=ctx.name or '')
    return ok({'message': message}, '回复已发送')


@self_service_bp.route(
    '/api/v1/self/help/cases/<int:case_id>/close', methods=['POST'])
@login_required
@_handle
def post_help_case_close(case_id: int):
    ds = _get_data_source()
    ctx = _current_context(ds)
    case = HelpdeskService(ds).employee_close(case_id, str(ctx.user_id))
    return ok({'case': case}, '工单已关闭')


@self_service_bp.route(
    '/api/v1/self/help/cases/<int:case_id>/reopen', methods=['POST'])
@login_required
@_handle
def post_help_case_reopen(case_id: int):
    ds = _get_data_source()
    ctx = _current_context(ds)
    body = request.get_json(silent=True) or {}
    case = HelpdeskService(ds).employee_reopen(
        case_id, body.get('reason') or '', str(ctx.user_id))
    return ok({'case': case}, '工单已重开')


@self_service_bp.route(
    '/api/v1/self/help/cases/<int:case_id>/csat', methods=['POST'])
@login_required
@_handle
def post_help_case_csat(case_id: int):
    ds = _get_data_source()
    ctx = _current_context(ds)
    body = request.get_json(silent=True) or {}
    case = HelpdeskService(ds).employee_submit_csat(
        case_id, body.get('score'), comment=body.get('comment') or '',
        opened_by=str(ctx.user_id))
    return ok({'case': case}, '满意度已提交')


# ===========================================================================
# [B3-T8 2026-12-15] 员工自助：我的目标 / 我的绩效 / 我的反馈
# ===========================================================================
_PERF_PERM_CANDIDATES = (
    'goal:read', 'goal:create', 'goal:update', 'goal:cascade', 'goal:manage_org',
    'performance_review:read', 'performance_review:submit_self',
    'performance_review:acknowledge', 'performance_review:update',
    'performance_review:cancel', 'performance_review:reopen',
    'performance_review:approve', 'performance_feedback:read',
    'performance_feedback:create', 'performance_feedback:update',
    'performance_feedback:read_confidential',
    'calibration_session:manage', 'performance_result:read',
    'performance_cycle:start',
)


def _perf_handle(fn):
    from meta.services.performance_score import PerformanceError

    @wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except PerformanceError as exc:
            return error_response(exc.message, code=exc.code,
                                  status=exc.http_status)
        except ValueError as exc:
            return error_response(str(exc), code='PERF_INVALID_PARAM', status=400)

    return wrapper


def _perf_actor(ds, ctx):
    from meta.core.permission_gate import evaluate_code
    user = getattr(g, 'current_user', None) or {}
    perms = {code for code in _PERF_PERM_CANDIDATES
             if evaluate_code(user, code)} if isinstance(user, dict) else set()
    return {
        'user_id': ctx.user_id,
        'employee_id': ctx.employee_id,
        'org_id': getattr(ctx, 'org_id', None),
        'permissions': perms,
        'is_hr': 'performance_review:update' in perms,
        'is_calibrator': 'calibration_session:manage' in perms,
        'is_approver': 'performance_review:approve' in perms,
    }


@self_service_bp.route('/api/v1/self/goals', methods=['GET'])
@login_required
@_perf_handle
def get_my_goals():
    from meta.services import goal_service
    ds = _get_data_source()
    ctx = _current_context(ds)
    actor = _perf_actor(ds, ctx)
    items = goal_service.list_goals_for(ds, actor, {
        'owner_type': 'EMPLOYEE', 'owner_id': ctx.employee_id,
        'status': request.args.get('status') or None})
    return ok({'items': items})


@self_service_bp.route('/api/v1/self/goals', methods=['POST'])
@login_required
@_perf_handle
def post_my_goal():
    from meta.services import goal_service
    ds = _get_data_source()
    ctx = _current_context(ds)
    actor = _perf_actor(ds, ctx)
    body = request.get_json(silent=True) or {}
    body['owner_type'] = 'EMPLOYEE'
    body['owner_id'] = ctx.employee_id
    body.setdefault('source_type', 'SELF')
    goal = goal_service.create_goal(ds, body, actor)
    return ok({'goal': goal}, '目标已创建')


@self_service_bp.route('/api/v1/self/goals/<int:goal_id>', methods=['PATCH'])
@login_required
@_perf_handle
def patch_my_goal(goal_id: int):
    from meta.services import goal_service
    ds = _get_data_source()
    ctx = _current_context(ds)
    actor = _perf_actor(ds, ctx)
    return ok({'goal': goal_service.update_goal(
        ds, goal_id, request.get_json(silent=True) or {}, actor)}, '目标已更新')


@self_service_bp.route('/api/v1/self/goals/<int:goal_id>/progress',
                       methods=['POST'])
@login_required
@_perf_handle
def post_my_goal_progress(goal_id: int):
    from meta.services import goal_service
    ds = _get_data_source()
    ctx = _current_context(ds)
    actor = _perf_actor(ds, ctx)
    body = request.get_json(silent=True) or {}
    return ok({'goal': goal_service.update_progress(
        ds, goal_id, progress_pct=body.get('progress_pct'),
        current_value=body.get('current_value'), status=body.get('status'),
        actor=actor, reason=body.get('reason'))}, '目标进度已更新')


@self_service_bp.route('/api/v1/self/goals/<int:goal_id>/publish',
                       methods=['POST'])
@login_required
@_perf_handle
def post_my_goal_publish(goal_id: int):
    from meta.services import goal_service
    ds = _get_data_source()
    ctx = _current_context(ds)
    actor = _perf_actor(ds, ctx)
    return ok({'goal': goal_service.publish_goal(ds, goal_id, actor)},
              '目标已发布')


@self_service_bp.route('/api/v1/self/performance', methods=['GET'])
@login_required
@_perf_handle
def get_my_performance():
    from meta.services import performance_service as svc
    ds = _get_data_source()
    ctx = _current_context(ds)
    actor = _perf_actor(ds, ctx)
    rows = list(tenant_scoped_query(
        ds,
        'SELECT * FROM performance_reviews WHERE employee_id = ? ORDER BY id DESC',
        [int(ctx.employee_id)]))
    items = []
    for row in rows:
        try:
            items.append(svc.serialize_review_for(ds, actor, row))
        except Exception:  # noqa: BLE001 - 无权读取的跳过
            continue
    return ok({'items': items})


@self_service_bp.route('/api/v1/self/performance/<int:review_id>',
                       methods=['GET'])
@login_required
@_perf_handle
def get_my_performance_detail(review_id: int):
    from meta.services import performance_service as svc
    from meta.services.performance_score import PerformanceError
    ds = _get_data_source()
    ctx = _current_context(ds)
    actor = _perf_actor(ds, ctx)
    review = svc.load_review(ds, review_id)
    if not review:
        raise PerformanceError('PERF_REVIEW_NOT_FOUND', '评审不存在', 404)
    return ok({'review': svc.serialize_review_for(ds, actor, review)})


@self_service_bp.route('/api/v1/self/performance/<int:review_id>/self-eval',
                       methods=['POST'])
@login_required
@_perf_handle
def post_my_self_eval(review_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    ctx = _current_context(ds)
    actor = _perf_actor(ds, ctx)
    body = request.get_json(silent=True) or {}
    return ok({'review': svc.submit_self_eval(
        ds, review_id, body.get('ratings') or [], actor)}, '自评已提交')


@self_service_bp.route('/api/v1/self/performance/<int:review_id>/acknowledge',
                       methods=['POST'])
@login_required
@_perf_handle
def post_my_acknowledge(review_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    ctx = _current_context(ds)
    actor = _perf_actor(ds, ctx)
    return ok({'review': svc.acknowledge(ds, review_id, actor)}, '评审已确认')


@self_service_bp.route('/api/v1/self/feedbacks', methods=['GET'])
@login_required
@_perf_handle
def get_my_feedbacks():
    from meta.services import performance_feedback_service as svc
    ds = _get_data_source()
    ctx = _current_context(ds)
    actor = _perf_actor(ds, ctx)
    rows = list(tenant_scoped_query(
        ds,
        'SELECT * FROM performance_feedbacks WHERE subject_employee_id = ? '
        'OR provider_employee_id = ? ORDER BY id DESC',
        [int(ctx.employee_id), int(ctx.employee_id)]))
    items = []
    for row in rows:
        try:
            items.append(svc.serialize_feedback_for(ds, actor, row))
        except Exception:  # noqa: BLE001 - 不可见跳过
            continue
    return ok({'items': items, 'employee_id': ctx.employee_id})


@self_service_bp.route('/api/v1/self/feedbacks/anytime', methods=['POST'])
@login_required
@_perf_handle
def post_my_feedback_anytime():
    from meta.services import performance_feedback_service as svc
    ds = _get_data_source()
    ctx = _current_context(ds)
    actor = _perf_actor(ds, ctx)
    body = request.get_json(silent=True) or {}
    body['provider_employee_id'] = ctx.employee_id
    return ok({'feedback': svc.create_anytime(ds, body, actor)},
              '随时反馈已提交')


@self_service_bp.route('/api/v1/self/feedbacks/request', methods=['POST'])
@login_required
@_perf_handle
def post_my_feedback_request():
    from meta.services import performance_feedback_service as svc
    ds = _get_data_source()
    ctx = _current_context(ds)
    actor = _perf_actor(ds, ctx)
    body = request.get_json(silent=True) or {}
    body.setdefault('subject_employee_id', ctx.employee_id)
    return ok({'feedback': svc.request_feedback(ds, body, actor)},
              '请求反馈已发起')


@self_service_bp.route('/api/v1/self/feedbacks/<int:feedback_id>/submit',
                       methods=['POST'])
@login_required
@_perf_handle
def post_my_feedback_submit(feedback_id: int):
    from meta.services import performance_feedback_service as svc
    ds = _get_data_source()
    ctx = _current_context(ds)
    actor = _perf_actor(ds, ctx)
    body = request.get_json(silent=True) or {}
    return ok({'feedback': svc.submit_feedback(
        ds, feedback_id, body.get('body'), actor)}, '反馈已提交')


@self_service_bp.route('/api/v1/self/feedbacks/<int:feedback_id>/decline',
                       methods=['POST'])
@login_required
@_perf_handle
def post_my_feedback_decline(feedback_id: int):
    from meta.services import performance_feedback_service as svc
    ds = _get_data_source()
    ctx = _current_context(ds)
    actor = _perf_actor(ds, ctx)
    body = request.get_json(silent=True) or {}
    return ok({'feedback': svc.decline_feedback(
        ds, feedback_id, body.get('reason'), actor)}, '反馈已拒绝')


# ── 我的技能（HCM 技能与能力域，/api/v1/self/skills*） ────────────────────
def _self_skill_scopes(ctx) -> list:
    scopes = []
    if getattr(ctx, 'org_unit_id', None):
        scopes.append({'scope_type': 'org', 'scope_id': int(ctx.org_unit_id)})
    if getattr(ctx, 'primary_assignment_id', None):
        scopes.append({'scope_type': 'assignment',
                       'scope_id': int(ctx.primary_assignment_id)})
    return scopes


def _serialize_my_skills(ds, party_id: int) -> list:
    from meta.services import skill_service, skill_evidence_service
    rows = skill_service.list_person_skills(ds, party_id)
    items = []
    for row in rows:
        item = skill_evidence_service.serialize_person_skill_for(ds, row)
        skill = skill_service.get_skill(ds, int(row['skill_id'])) or {}
        item['skill_id'] = int(row['skill_id'])
        item['person_skill_id'] = int(row['id'])
        item['skill_code'] = skill.get('code')
        item['skill_name'] = skill.get('name')
        item['skill_type'] = skill.get('skill_type') or 'specialist'
        item.pop('holder_party_id', None)
        items.append(item)
    return items


@self_service_bp.route('/api/v1/self/skills', methods=['GET'])
@login_required
@_handle
def get_my_skills():
    ds = _get_data_source()
    ctx = _current_context(ds)
    return ok({'items': _serialize_my_skills(ds, ctx.party_id)})


@self_service_bp.route('/api/v1/self/skills', methods=['POST'])
@login_required
@_handle
def post_my_skill():
    from meta.services import skill_service
    ds = _get_data_source()
    ctx = _current_context(ds)
    body = request.get_json(silent=True) or {}
    skill_id = body.get('skill_id')
    if skill_id in (None, ''):
        raise ValueError('skill_id 必填')
    skill = skill_service.get_skill(ds, int(skill_id))
    if skill is None:
        from meta.services.skill_service import SkillServiceError
        raise SkillServiceError('skill_not_found', '技能不存在: %s' % skill_id)
    if str(skill.get('status')) != 'active':
        from meta.services.skill_service import SkillServiceError
        raise SkillServiceError(
            'skill_inactive', '技能已停用，不能申报: %s' % skill.get('code'))
    result = skill_service.add_person_skill(
        ds, ctx.party_id, int(skill_id),
        level=body.get('level', 1),
        acquired_date=body.get('acquired_date'),
        expiry_date=body.get('expiry_date'),
        status='unverified',
        verification_status='not_verified',
        source='self_report',
        holder_ref_id=ctx.employee_id,
        evidence_ref=body.get('evidence_ref'),
        declared_level=body.get('level', 1),
        level_source='self_declared')
    ds.commit()
    return ok({
        'person_skill_id': result['person_skill_id'],
        'status': 'unverified',
        'verification_status': 'not_verified',
        'expiry_date': result.get('expiry_date'),
        'next_review_date': result.get('next_review_date'),
    }, '技能申报已提交')


@self_service_bp.route('/api/v1/self/skills/<int:person_skill_id>',
                       methods=['PATCH'])
@login_required
@_handle
def patch_my_skill(person_skill_id: int):
    from meta.services import skill_evidence_service
    ds = _get_data_source()
    ctx = _current_context(ds)
    body = request.get_json(silent=True) or {}
    allowed = {k: body.get(k) for k in ('level', 'acquired_date', 'expiry_date')
               if k in body}
    result = skill_evidence_service.update_self_person_skill(
        ds, person_skill_id, ctx.party_id, allowed)
    ds.commit()
    return ok(result, '技能持有已更新')


@self_service_bp.route('/api/v1/self/skills/<int:person_skill_id>',
                       methods=['DELETE'])
@login_required
@_handle
def delete_my_skill(person_skill_id: int):
    from meta.services import skill_evidence_service
    ds = _get_data_source()
    ctx = _current_context(ds)
    result = skill_evidence_service.withdraw_self_person_skill(
        ds, person_skill_id, ctx.party_id)
    ds.commit()
    return ok(result, '技能申报已撤回')


@self_service_bp.route('/api/v1/self/skills/<int:person_skill_id>/evidences',
                       methods=['POST'])
@login_required
@_handle
def post_my_skill_evidence(person_skill_id: int):
    from meta.services import skill_evidence_service
    from meta.services.skill_evidence_service import SkillEvidenceError
    ds = _get_data_source()
    ctx = _current_context(ds)
    from meta.services import skill_service
    holding = skill_service._fetch_first(
        ds, 'SELECT holder_party_id FROM person_skills WHERE id = ?',
        [int(person_skill_id)], 'person_skills')
    if holding is None:
        raise SkillEvidenceError('person_skill_not_found',
                                 '技能持有记录不存在', 404)
    if int(holding['holder_party_id']) != int(ctx.party_id):
        raise SkillEvidenceError('skill_forbidden', '无权操作他人技能记录', 403)
    body = request.get_json(silent=True) or {}
    result = skill_evidence_service.create_evidence(
        ds, person_skill_id, body, actor={'party_id': ctx.party_id})
    ds.commit()
    return ok(result, '证据已提交')


@self_service_bp.route('/api/v1/self/skills/<int:person_skill_id>/submit',
                       methods=['POST'])
@login_required
@_handle
def post_my_skill_submit(person_skill_id: int):
    from meta.services import skill_evidence_service
    ds = _get_data_source()
    ctx = _current_context(ds)
    result = skill_evidence_service.submit_for_verification(
        ds, person_skill_id, actor={'party_id': ctx.party_id},
        holder_party_id=ctx.party_id)
    ds.commit()
    return ok(result, '已提交核验')


@self_service_bp.route('/api/v1/self/skills/gaps', methods=['GET'])
@login_required
@_handle
def get_my_skill_gaps():
    from meta.services import skill_service
    ds = _get_data_source()
    ctx = _current_context(ds)
    scopes = _self_skill_scopes(ctx)
    if not scopes:
        scopes = skill_service.resolve_holder_scopes(ds, ctx.party_id)
    return ok(skill_service.compute_skill_gaps(
        ds, ctx.party_id, scopes,
        as_of=request.args.get('as_of')))


@self_service_bp.route('/api/v1/self/skills/options', methods=['GET'])
@login_required
@_handle
def get_my_skill_options():
    from meta.services import skill_service
    ds = _get_data_source()
    items = skill_service.search_skills(
        ds, keyword=request.args.get('keyword') or None)
    return ok({'items': [{
        'id': row['id'], 'code': row.get('code'), 'name': row.get('name'),
        'skill_type': row.get('skill_type') or 'specialist',
        'category': row.get('category')} for row in items]})


def register_self_service_blueprint(app) -> None:
    app.register_blueprint(self_service_bp)
    # [P1-K17] HCM 侧提供公开核验注册表适配器；通用层保持零 HCM 依赖。
    from meta.services.self_service_document_registry import (
        configure_person_document_registry,
    )
    configure_person_document_registry()