# -*- coding: utf-8 -*-
"""[RF 手持 M2/T10 2026-12-04] ``POST /api/v1/rf/telemetry`` 批量埋点入口。

契约:
  - 需登录（Cookie 或 Bearer），租户取当前上下文，用户取 token；
  - 请求体 ``{"events": [{"event_id","type","ts", ...props}]}``；
  - 单请求 ≤ 64KB、单批 ≤ 50 条，超限分别返回 413 / 422；
  - 事件类型白名单与前端一致，服务端再次脱敏后入库；
  - ``(tenant_id, event_id)`` 幂等，重复回执计入 ``duplicates``；
  - 响应 ``{success:true, data:{received, inserted, duplicates}}``。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional, Tuple

from flask import Blueprint, g, request

from meta.api._response_contract import error_response, ok
from meta.core.tenant_context import current_tenant_id
from meta.services.auth_middleware import login_required
from meta.services.rf_telemetry_service import (
    RF_TELEMETRY_MAX_BATCH,
    RF_TELEMETRY_MAX_BYTES,
    ensure_rf_telemetry_table,
    insert_events,
    maybe_purge_expired,
    normalize_event,
)

logger = logging.getLogger(__name__)

rf_telemetry_bp = Blueprint('rf_telemetry', __name__, url_prefix='/api/v1/rf')

_data_source = None
_table_ready = False


def init_rf_telemetry_ds(data_source) -> None:
    """测试注入数据源；``None`` 表示回落到平台默认库。"""
    global _data_source, _table_ready
    _data_source = data_source
    _table_ready = False


def reset_rf_telemetry_ds() -> None:
    init_rf_telemetry_ds(None)


def _get_data_source():
    if _data_source is not None:
        return _data_source
    from meta.core.datasource import get_platform_data_source

    return get_platform_data_source()


def _identity() -> Tuple[int, str]:
    user = getattr(g, 'current_user', None) or {}
    user_id = user.get('user_id') or user.get('id') or user.get('username') or ''
    tenant = user.get('tenant_id')
    if tenant is None:
        try:
            tenant = current_tenant_id()
        except Exception:  # intentionally-ignored: 无请求上下文时回落默认租户
            tenant = 1
    try:
        tenant = int(tenant)
    except (TypeError, ValueError):
        tenant = 1
    return tenant, str(user_id)[:64]


def _ensure_table(data_source) -> None:
    global _table_ready
    if _table_ready:
        return
    ensure_rf_telemetry_table(data_source)
    _table_ready = True


def _invalid(message: str, field: str, index: Optional[int] = None):
    details = {'field': field}
    if index is not None:
        details['index'] = index
    return error_response(message, code='data_invalid', status=422, details=details)


@rf_telemetry_bp.route('/telemetry', methods=['POST'])
@login_required
def ingest_rf_telemetry():
    raw = request.get_data(cache=False) or b''
    if len(raw) > RF_TELEMETRY_MAX_BYTES:
        return error_response('请求体超过 64KB', code='file_too_large', status=413)
    try:
        payload: Any = json.loads(raw.decode('utf-8') or '{}')
    except (ValueError, TypeError):
        return _invalid('请求体不是合法 JSON', 'body')
    events = payload.get('events') if isinstance(payload, dict) else None
    if not isinstance(events, list) or not events:
        return _invalid('events 必须是非空数组', 'events')
    if len(events) > RF_TELEMETRY_MAX_BATCH:
        return _invalid('单批事件数超过 %d 条' % RF_TELEMETRY_MAX_BATCH, 'events')
    rows = []
    for index, event in enumerate(events):
        row, problem = normalize_event(event)
        if problem:
            return _invalid(problem[1], problem[0], index)
        rows.append(row)

    tenant_id, user_id = _identity()
    data_source = _get_data_source()
    _ensure_table(data_source)
    inserted = insert_events(data_source, rows, tenant_id, user_id)
    maybe_purge_expired(data_source)
    return ok({
        'received': len(rows),
        'inserted': inserted,
        'duplicates': len(rows) - inserted,
    })