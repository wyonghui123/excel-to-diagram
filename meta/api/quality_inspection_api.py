# -*- coding: utf-8 -*-
"""质量检验 API（T9 / W4）。

依据: docs/specs/spec-quality-inspection-p0-2026-11-21.md §17.13.4 / §9.1

8 个端点:
  GET  /api/v1/quality/inspections                 列表
  GET  /api/v1/quality/inspections/<id>            详情（含检验行）
  POST /api/v1/quality/inspections/from-receipt    收货整体建检（幂等）
  POST /api/v1/quality/inspections                 手工建单
  POST /api/v1/quality/inspections/<id>/start      开始检验
  POST /api/v1/quality/inspections/<id>/results    录入结果
  POST /api/v1/quality/inspections/<id>/complete   判定与处置
  POST /api/v1/quality/inspections/<id>/cancel     取消

设计纪律:
- 写操作统一走 `QualityInspectionService`，API 不直接写业务表；
- 每个写端点包在 `data_source.transaction()` 内，异常即整体回滚；
- 业务错误按 `QualityError.status` 映射 HTTP 状态，错误码原样透出。
"""

from typing import Any, Dict, Optional

import logging

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok, ok_list
from meta.core.datasource import get_data_source
from meta.core.db_path import get_meta_db_path
from meta.core.permission_gate import evaluate_code
from meta.services.auth_middleware import get_current_user, login_required
from meta.services.quality_decision import QualityError
from meta.services.quality_inspection_service import QualityInspectionService

quality_inspection_bp = Blueprint(
    'quality_inspection', __name__, url_prefix='/api/v1/quality/inspections')

logger = logging.getLogger(__name__)

READ = 'quality_inspection:read'
CREATE = 'quality_inspection:create'
RECORD = 'quality_inspection:record'
COMPLETE = 'quality_inspection:complete'
CANCEL = 'quality_inspection:cancel'

_LIST_FIELDS = (
    'id', 'inspection_no', 'inspection_type', 'source_doc_type', 'source_doc_no',
    'org_id', 'item_id', 'batch_id', 'serial_id', 'uom_id', 'lot_qty',
    'sample_size', 'status', 'result', 'disposition', 'inspection_date',
    'created_at',
)


def _data_source():
    return get_data_source('sqlite', database=get_meta_db_path())


def _allowed(permission: str) -> bool:
    return evaluate_code(get_current_user(), permission)


def _forbidden(permission: str):
    return error_response('没有质量检验操作权限', code='forbidden', status=403,
                          details={'required_permission': permission})


def _fail(exc: QualityError):
    details = {'field': exc.field} if getattr(exc, 'field', None) else None
    if getattr(exc, 'details', None):
        details = dict(details or {}, **exc.details)
    return error_response(str(exc), code=exc.code,
                          status=getattr(exc, 'status', 400), details=details)


def _body() -> Dict[str, Any]:
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else {}


def _call(fn):
    """执行写操作：开事务 + QualityError → HTTP 映射。"""
    ds = _data_source()
    try:
        with ds.transaction():
            return ok(fn(QualityInspectionService(ds)))
    except QualityError as exc:
        return _fail(exc)


# ── 查询 ────────────────────────────────────────────────────────────

@quality_inspection_bp.route('', methods=['GET'])
@login_required
def list_inspections():
    if not _allowed(READ):
        return _forbidden(READ)
    ds = _data_source()
    where, params = [], []
    for name in ('org_id', 'item_id', 'batch_id', 'inspection_type', 'status'):
        value = request.args.get(name)
        if value not in (None, ''):
            where.append('{0} = ?'.format(name))
            params.append(value)
    where_sql = (' WHERE ' + ' AND '.join(where)) if where else ''
    page = max(request.args.get('page', 1, type=int) or 1, 1)
    size = min(max(request.args.get('page_size', 20, type=int) or 20, 1), 200)
    total_rows = ds.query(
        'SELECT COUNT(*) AS n FROM inspections' + where_sql, params)
    total = int(total_rows[0]['n']) if total_rows else 0
    rows = ds.query(
        'SELECT {0} FROM inspections{1} ORDER BY id DESC LIMIT ? OFFSET ?'.format(
            ', '.join(_LIST_FIELDS), where_sql),
        params + [size, (page - 1) * size])
    return ok_list([dict(row) for row in rows], total=total, page=page,
                   page_size=size)


@quality_inspection_bp.route('/<int:inspection_id>', methods=['GET'])
@login_required
def get_inspection(inspection_id):
    if not _allowed(READ):
        return _forbidden(READ)
    ds = _data_source()
    headers = ds.query('SELECT * FROM inspections WHERE id = ?', [inspection_id])
    if not headers:
        return error_response('检验单不存在', code='QUALITY_NOT_FOUND', status=404)
    lines = ds.query(
        'SELECT * FROM inspection_lines WHERE inspection_id = ? ORDER BY line_no',
        [inspection_id])
    data = dict(headers[0])
    data['lines'] = [dict(row) for row in lines]
    return ok(data)


# ── 创建 ────────────────────────────────────────────────────────────

@quality_inspection_bp.route('/from-receipt', methods=['POST'])
@login_required
def create_from_receipt():
    if not _allowed(CREATE):
        return _forbidden(CREATE)
    payload = _body()
    receipt_id = payload.get('receipt_id')
    if receipt_id in (None, ''):
        return error_response('receipt_id 必填', code='data_invalid', status=400)
    user = get_current_user() or {}
    return _call(lambda service: service.create_from_receipt(
        receipt_id, user.get('id'), lines=payload.get('lines'),
        qualification_override_reason=payload.get('qualification_override_reason')))


@quality_inspection_bp.route('', methods=['POST'])
@login_required
def create_manual():
    if not _allowed(CREATE):
        return _forbidden(CREATE)
    payload = _body()
    user = get_current_user() or {}
    return _call(lambda service: service.create_manual(payload, user.get('id')))


# ── 流转 ────────────────────────────────────────────────────────────

@quality_inspection_bp.route('/<int:inspection_id>/start', methods=['POST'])
@login_required
def start_inspection(inspection_id):
    if not _allowed(RECORD):
        return _forbidden(RECORD)
    user = get_current_user() or {}
    return _call(lambda service: service.start(inspection_id, user.get('id')))


@quality_inspection_bp.route('/<int:inspection_id>/results', methods=['POST'])
@login_required
def save_results(inspection_id):
    if not _allowed(RECORD):
        return _forbidden(RECORD)
    payload = _body()
    user = get_current_user() or {}
    return _call(lambda service: service.save_results(
        inspection_id, payload.get('lines') or [], user.get('id')))


@quality_inspection_bp.route('/<int:inspection_id>/complete', methods=['POST'])
@login_required
def complete_inspection(inspection_id):
    if not _allowed(COMPLETE):
        return _forbidden(COMPLETE)
    payload = _body()
    user = get_current_user() or {}
    ds = _data_source()
    try:
        from meta.services.case_service import CaseService

        service = QualityInspectionService(ds)
        case_service = CaseService(ds)
        disposition = payload.get('disposition')
        note = payload.get('note')
        # 取号必须在事务外（CaseService 拒绝事务内取号）；仅拒收才预取
        verdict = service.preview_complete(inspection_id, disposition, note)
        case_no = None
        if verdict['result'] == 'fail':
            try:
                case_no = case_service.next_case_no('QUALITY')
            except Exception as error:  # noqa: BLE001 - 议题编号失败不阻断判定
                logger.warning('[quality] 预取议题编号失败: %s', error)
        with ds.transaction():
            data = service.complete(
                inspection_id, disposition, note, user.get('id'),
                case_service=case_service, case_no=case_no)
        return ok(data)
    except QualityError as exc:
        return _fail(exc)


@quality_inspection_bp.route('/<int:inspection_id>/cancel', methods=['POST'])
@login_required
def cancel_inspection(inspection_id):
    if not _allowed(CANCEL):
        return _forbidden(CANCEL)
    payload = _body()
    user = get_current_user() or {}
    return _call(lambda service: service.cancel(
        inspection_id, payload.get('reason'), user.get('id')))
