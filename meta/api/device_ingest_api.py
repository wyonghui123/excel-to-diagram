# -*- coding: utf-8 -*-
"""设备入站 API（P2 §6）。

    POST /api/v2/device/events                   设备事件（停机/测量）
    POST /api/v2/device/tasks                    外部系统建单
    POST /api/v2/device/tasks/<task_no>/events   任务状态回报

鉴权：连接级 HMAC —— 头 ``X-Connection-Code`` / ``X-Timestamp`` /
``X-Signature``（HMAC-SHA256(secret, timestamp + '.' + raw_body)），
签名窗口取连接 ``signature_tolerance_seconds``（0 只跳过时间窗，仍验签名）。
不依赖用户会话（设备侧无登录态）。

响应：
  · 200：首次回执 / 重复回执（duplicate=true，幂等）
  · 400：JSON 非法
  · 403：连接方向门禁 / 签名失败
  · 404：任务不存在
  · 409 / 422：业务拒收（error_code 与 device_events.error_code 一致）
"""

import json
import logging

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.core.collaboration_port import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    SignatureInvalid,
    verify_body,
)
from meta.services.device_event_ingest_service import DeviceIngestError
from meta.services.integration_connection_service import resolve_secret

logger = logging.getLogger(__name__)

device_ingest_bp = Blueprint(
    'device_ingest', __name__, url_prefix='/api/v2/device')

CONNECTION_HEADER = 'X-Connection-Code'

_ds = None


def init_device_ingest_ds(data_source=None):
    """测试注入临时数据源；生产懒取 meta 库。"""
    global _ds
    if data_source is not None:
        _ds = data_source
    elif _ds is None:
        from meta.core.datasource import get_data_source
        from meta.core.db_path import get_meta_db_path
        _ds = get_data_source('sqlite', database=get_meta_db_path())
    return _ds


def _get_ds():
    return init_device_ingest_ds()


def _connection_by_code(code):
    if not code:
        return None
    cursor = _get_ds().execute(
        'SELECT * FROM integration_connection WHERE code = ?', [str(code).strip()])
    row = cursor.fetchone()
    if not row:
        return None
    return dict(zip([item[0] for item in cursor.description], row))


def _authenticate(raw):
    """连接级 HMAC 鉴权；失败返回 ``(None, error_response)``。"""
    code = request.headers.get(CONNECTION_HEADER)
    connection = _connection_by_code(code)
    if not connection:
        return None, error_response(
            '连接不存在：{0}'.format(code or ''),
            error_code='DEVICE_CONNECTION_DIRECTION_DENIED', status=403)

    secret = resolve_secret(connection.get('secret_ref'))
    try:
        verify_body(
            secret,
            request.headers.get(TIMESTAMP_HEADER),
            raw,
            request.headers.get(SIGNATURE_HEADER),
            tolerance=connection.get('signature_tolerance_seconds'),
        )
    except SignatureInvalid as exc:
        return None, error_response(
            str(exc), error_code='DEVICE_SIGNATURE_INVALID', status=403)
    return connection, None


def _json_body(raw):
    """解析 JSON 对象；失败返回 ``(None, error_response)``。"""
    try:
        body = json.loads(raw.decode('utf-8') or '{}')
    except (UnicodeDecodeError, ValueError):
        return None, error_response(
            '请求体不是合法 JSON', error_code='INVALID_JSON', status=400)
    if not isinstance(body, dict):
        return None, error_response(
            '请求体必须是 JSON 对象', error_code='INVALID_JSON', status=400)
    return body, None


def _business_error(exc):
    return error_response(str(exc), error_code=exc.code, status=exc.status,
                          details=exc.details or None)


@device_ingest_bp.route('/events', methods=['POST'])
def ingest_event():
    raw = request.get_data() or b''
    connection, failure = _authenticate(raw)
    if failure:
        return failure
    body, failure = _json_body(raw)
    if failure:
        return failure

    from meta.services.device_event_ingest_service import (
        DeviceEventIngestService,
    )

    service = DeviceEventIngestService(_get_ds())
    try:
        receipt = service.ingest(connection.get('code'), body)
    except DeviceIngestError as exc:
        return _business_error(exc)
    return ok(receipt)


@device_ingest_bp.route('/tasks', methods=['POST'])
def create_task():
    raw = request.get_data() or b''
    _connection, failure = _authenticate(raw)
    if failure:
        return failure
    body, failure = _json_body(raw)
    if failure:
        return failure

    from meta.services.automation_task_service import (
        AutomationTaskError,
        AutomationTaskService,
    )

    try:
        task = AutomationTaskService(_get_ds()).create(body, external=True)
    except AutomationTaskError as exc:
        return _business_error(exc)
    return ok(task)


@device_ingest_bp.route('/tasks/<task_no>/events', methods=['POST'])
def report_task_event(task_no):
    raw = request.get_data() or b''
    connection, failure = _authenticate(raw)
    if failure:
        return failure
    body, failure = _json_body(raw)
    if failure:
        return failure

    from meta.services.automation_task_service import (
        AutomationTaskError,
        AutomationTaskService,
    )

    service = AutomationTaskService(_get_ds())
    try:
        result = service.report(
            task_no,
            body.get('status') or body.get('to_status'),
            reason_code=body.get('reason_code'),
            occurred_at=body.get('occurred_at'),
            event_id=body.get('event_id'),
            connection_id=connection.get('id'))
    except AutomationTaskError as exc:
        return _business_error(exc)
    return ok(result)