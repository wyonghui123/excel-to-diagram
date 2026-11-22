# -*- coding: utf-8 -*-
"""主数据治理 API（MDM-P1）：分发水位查询与导出、DQ 报告与扫描。

契约：spec-master-data-governance-2026-11-22 §5
    GET  /api/v2/master-data/watermark?object_type=&connection_id=   （crud_read）
    GET  /api/v2/master-data/watermark/export?object_type=&connection_id=（crud_read）
    GET  /api/v2/master-data/dq/report                                （crud_read）
    POST /api/v2/master-data/dq/scan                                  （管理员）

只读：不写投递行、不推进水位；DQ 扫描不写业务表，报告只落文件。
"""

from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import datetime

from flask import Blueprint, Response, request

from meta.api._response_contract import error_response, ok
from meta.core.permission_gate import declare_permission
from meta.services.auth_middleware import get_current_user, is_admin, login_required

master_data_bp = Blueprint('master_data', __name__,
                           url_prefix='/api/v2/master-data')

CSV_HEADER = ('object_type', 'connection_id', 'status', 'synced_version',
              'blocking_count', 'blocking_id', 'blocking_version')


def _parse_request():
    """解析并校验公共查询参数；返回 (object_type, connection_id, error)。"""
    object_type = (request.args.get('object_type') or '').strip()
    if not object_type:
        return None, None, error_response(
            '缺少 object_type 参数', error_code='INVALID_ARGUMENT', status=400)

    raw = request.args.get('connection_id')
    if raw is None or not str(raw).strip():
        return None, None, error_response(
            '缺少 connection_id 参数', error_code='INVALID_ARGUMENT', status=400)
    try:
        connection_id = int(raw)
    except (TypeError, ValueError):
        return None, None, error_response(
            'connection_id 必须是整数', error_code='INVALID_ARGUMENT', status=400)
    return object_type, connection_id, None


def _resolve(object_type, connection_id):
    from meta.core.delivery_watermark import (
        STATUS_DATA_SOURCE_UNAVAILABLE,
        STATUS_OBJECT_UNKNOWN,
        resolve_watermark,
    )

    result = resolve_watermark(object_type, connection_id)
    if result.status == STATUS_OBJECT_UNKNOWN:
        return None, error_response('对象不存在或无访问权限', status=404)
    if result.status == STATUS_DATA_SOURCE_UNAVAILABLE:
        return None, error_response('数据源不可用', status=503)
    return result, None


@master_data_bp.route('/watermark', methods=['GET'])
@login_required
@declare_permission('crud_read')
def get_watermark():
    """只读水位：已成功投递的最新业务版本 + 未同步更高版本计数。"""
    object_type, connection_id, error = _parse_request()
    if error:
        return error
    result, error = _resolve(object_type, connection_id)
    if error:
        return error
    return ok(result.as_dict())


@master_data_bp.route('/watermark/export', methods=['GET'])
@login_required
@declare_permission('crud_read')
def export_watermark():
    """导出 CSV：一行汇总 + 每个 blocking 版本一行明细。"""
    object_type, connection_id, error = _parse_request()
    if error:
        return error
    result, error = _resolve(object_type, connection_id)
    if error:
        return error

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_HEADER)

    summary = [
        result.object_type,
        result.connection_id,
        result.status,
        '' if result.synced_version is None else result.synced_version,
        result.blocking_count,
    ]
    if result.blocking_rows:
        for row in result.blocking_rows:
            writer.writerow(summary + [row.get('id'), row.get('version')])
    else:
        writer.writerow(summary + ['', ''])

    payload = '\ufeff' + buffer.getvalue()
    filename = 'watermark_{0}_{1}.csv'.format(result.object_type,
                                              result.connection_id)
    return Response(
        payload,
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': 'attachment; filename="{0}"'.format(filename)},
    )


@master_data_bp.route('/dq/report', methods=['GET'])
@login_required
@declare_permission('crud_read')
def get_dq_report():
    """最近一次 DQ 报告（文件投影，不落表）。"""
    from meta.core import data_quality

    latest = data_quality.EXPORT_DIR / data_quality.LATEST_REPORT_NAME
    if not latest.is_file():
        return error_response('DQ 报告不存在', error_code='DQ_REPORT_NOT_FOUND',
                              status=404)
    try:
        payload = json.loads(latest.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return error_response('DQ 报告读取失败', error_code='DQ_REPORT_INVALID',
                              status=500)
    return ok(payload)


@master_data_bp.route('/dq/scan', methods=['POST'])
@login_required
def trigger_dq_scan():
    """触发只读 DQ 扫描（仅管理员；object / rule_id 可选）。"""
    if not is_admin():
        return error_response('需要管理员权限', error_code='FORBIDDEN', status=403)

    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return error_response('请求体必须是 JSON 对象',
                              error_code='INVALID_ARGUMENT', status=400)

    object_type = body.get('object')
    rule_id = body.get('rule_id')
    for key, value in (('object', object_type), ('rule_id', rule_id)):
        if value is not None and not isinstance(value, str):
            return error_response(
                '{0} 必须是字符串'.format(key),
                error_code='INVALID_ARGUMENT', status=400)

    from meta.core.data_quality import DqRuleError, scan_data_quality

    try:
        report = scan_data_quality(object_type or None, rule_id or None)
    except DqRuleError as exc:
        return error_response(str(exc), error_code='DQ_RULE_INVALID', status=400)
    return ok(report.as_dict())


# ─────────────────────────────────────────────────────────────────────────────
# 整单合并 / 拆分（MDM-P1 FR-7）
# ─────────────────────────────────────────────────────────────────────────────

def _merge_body():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return None, error_response('请求体必须是 JSON 对象',
                                    error_code='INVALID_ARGUMENT', status=400)
    object_type = body.get('object_type')
    source_id = body.get('source_id')
    target_id = body.get('target_id')
    if not isinstance(object_type, str) or not object_type.strip():
        return None, error_response('缺少 object_type',
                                    error_code='INVALID_ARGUMENT', status=400)
    if source_id in (None, '') or target_id in (None, ''):
        return None, error_response('缺少 source_id / target_id',
                                    error_code='INVALID_ARGUMENT', status=400)
    return body, None


def _actor_label() -> str:
    try:
        user = get_current_user() or {}
    except Exception:
        return 'system'
    return str(user.get('user_id') or user.get('username') or 'system')


@master_data_bp.route('/merge/preview', methods=['POST'])
@login_required
@declare_permission('crud_read')
def preview_merge():
    """只读合并预览：返回计划与引用处理口径，零写入。"""
    from meta.core.master_data_merge import MergeError, preview_merge as _preview

    body, error = _merge_body()
    if error:
        return error
    try:
        result = _preview(body['object_type'], body['source_id'],
                          body['target_id'])
    except MergeError as exc:
        return error_response(exc.message, error_code=exc.code,
                              status=exc.status_code)
    return ok(result)


@master_data_bp.route('/merge/request', methods=['POST'])
@login_required
@declare_permission('crud_update')
def request_merge():
    """发起合并审批：校验后落 tasks(type=approval)，不直接改业务表。"""
    from meta.core.master_data_merge import MergeError, validate_merge

    body, error = _merge_body()
    if error:
        return error
    try:
        plan = validate_merge(body['object_type'], body['source_id'],
                              body['target_id'])
    except MergeError as exc:
        return error_response(exc.message, error_code=exc.code,
                              status=exc.status_code)

    plan['reason'] = (body.get('reason') or '')[:200]
    task_id = 'mdm-merge-' + uuid.uuid4().hex
    actor = _actor_label()
    title = '主数据合并：{0} #{1} → #{2}'.format(
        plan['object_type'], plan['source_id'], plan['target_id'])

    from meta.core.db_path import get_meta_db_path
    from meta.core.datasource import get_data_source

    ds = get_data_source('sqlite', database=get_meta_db_path())
    ds.execute(
        'INSERT INTO tasks (id, title, type, status, priority, executor_type, '
        'assign_policy, executor_candidates, executor_config, inputs, doc_ref, '
        'doc_ref_type, doc_ref_id, created_by, created_at, attempt) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [
            task_id, title, 'approval', 'waiting_approval', 'P1', 'human',
            'claim', json.dumps([], ensure_ascii=False),
            json.dumps({
                'decision_actions': {
                    'approve': 'master_data.merge.approve',
                    'reject': 'master_data.merge.reject',
                },
                'action_type': 'approve',
                'completion_mode': 'all',
            }, ensure_ascii=False),
            json.dumps(plan, ensure_ascii=False, default=str),
            'master_data_merge:{0}#{1}->#{2}'.format(
                plan['object_type'], plan['source_id'], plan['target_id']),
            'master_data_merge',
            'master_data_merge:{0}#{1}->#{2}'.format(
                plan['object_type'], plan['source_id'], plan['target_id']),
            actor,
            datetime.now().isoformat(timespec='seconds'),
            1,
        ])

    return ok({'task_id': task_id, 'status': 'waiting_approval', 'plan': plan})


@master_data_bp.route('/merge/unmerge', methods=['POST'])
@login_required
def unmerge():
    """拆分（管理员）：恢复被合并记录，别名置 retired；不回滚已发生引用。"""
    if not is_admin():
        return error_response('需要管理员权限', error_code='FORBIDDEN', status=403)

    from meta.core.master_data_merge import MergeError, execute_unmerge

    body, error = _merge_body()
    if error:
        return error
    try:
        result = execute_unmerge(
            body['object_type'], body['source_id'], body['target_id'],
            actor=_actor_label(), reason=(body.get('reason') or '')[:200])
    except MergeError as exc:
        return error_response(exc.message, error_code=exc.code,
                              status=exc.status_code)
    return ok(result)
