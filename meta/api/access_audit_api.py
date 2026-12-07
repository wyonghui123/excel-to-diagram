# -*- coding: utf-8 -*-
"""PII 访问审计查询接口（子规格 D-PII-07 / §7.4）。

路由: ``GET /api/v2/security/access-audit``
权限: ``access_audit:read``

契约:
  · ``from`` / ``to`` 必填，最大跨度 31 天，默认 ``created_at DESC``；
  · 仅返回元数据列（不含明文/密文）；
  · 查询动作本身追加 ``action='query'`` 审计，写失败则查询失败。
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple

from flask import Blueprint, g, request

from meta.api._response_contract import error_response, ok_list
from meta.core.permission_gate import evaluate_code
from meta.core.tenant_context import current_tenant_id
from meta.services.access_audit_query_service import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    query_audit,
    record_query,
)
from meta.services.auth_middleware import login_required

logger = logging.getLogger(__name__)

access_audit_bp = Blueprint('access_audit', __name__,
                            url_prefix='/api/v2/security')

_data_source = None

PERM_READ = 'access_audit:read'
MAX_SPAN_DAYS = 31
_DATE_ONLY_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_RESULT_VALUES = frozenset({'success', 'denied'})


def init_access_audit_api(data_source=None) -> None:
    """注入应用数据源（app_builder 调用）；未注入时回落到元数据库。"""
    global _data_source
    _data_source = data_source


def _get_data_source():
    if _data_source is not None:
        return _data_source
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _request_meta() -> Dict[str, str]:
    return {
        'ip_address': request.remote_addr or '',
        'user_agent': request.headers.get('User-Agent', ''),
        'trace_id': str(getattr(g, 'trace_id', '') or ''),
        'request_id': request.headers.get('X-Request-ID', ''),
    }


def _parse_time(raw: Any, *, end_of_day: bool) -> Optional[datetime]:
    """解析 ISO 时间；纯日期按整天处理（边界含当日）。

    带时区的输入统一换算为本地时间后去掉 tzinfo，与审计表
    ``datetime.now().isoformat()`` 的写入口径保持一致。
    """
    text = str(raw or '').strip()
    if not text:
        return None
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return None
    if _DATE_ONLY_RE.match(text) and end_of_day:
        value = value.replace(hour=23, minute=59, second=59,
                              microsecond=999999)
    if value.tzinfo is not None:
        value = value.astimezone().replace(tzinfo=None)
    return value


def _parse_int_arg(name: str, default: int,
                   maximum: Optional[int] = None) -> Tuple[Optional[int], str]:
    """解析正整数参数；非法返回 (None, 参数名)。"""
    raw = request.args.get(name)
    if raw in (None, ''):
        return default, ''
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None, name
    if value < 1 or (maximum is not None and value > maximum):
        return None, name
    return value, ''


def _parse_filters() -> Tuple[Dict[str, Any], str]:
    """解析过滤参数；返回 (filters, 非法参数名)。"""
    filters: Dict[str, Any] = {}
    for key in ('user_id', 'object_id'):
        raw = request.args.get(key)
        if raw in (None, ''):
            continue
        try:
            filters[key] = int(raw)
        except (TypeError, ValueError):
            return {}, key
    for key in ('object_type', 'field', 'purpose_code'):
        raw = str(request.args.get(key) or '').strip()
        if raw:
            filters[key] = raw
    result = str(request.args.get('result') or '').strip()
    if result:
        if result not in _RESULT_VALUES:
            return {}, 'result'
        filters['result'] = result
    return filters, ''


@access_audit_bp.route('/access-audit', methods=['GET'])
@login_required
def list_access_audit():
    user = getattr(g, 'current_user', None) or {}
    if not evaluate_code(user, PERM_READ):
        return error_response('您没有访问审计查询权限',
                              error_code='AUDIT_FORBIDDEN', status=403)

    from_raw = request.args.get('from')
    to_raw = request.args.get('to')
    if not str(from_raw or '').strip() or not str(to_raw or '').strip():
        return error_response('from 与 to 为必填项',
                              error_code='AUDIT_RANGE_REQUIRED', status=400)
    from_dt = _parse_time(from_raw, end_of_day=False)
    to_dt = _parse_time(to_raw, end_of_day=True)
    if from_dt is None or to_dt is None or from_dt > to_dt:
        return error_response('时间区间不合法（需 ISO 格式且 from <= to）',
                              error_code='AUDIT_RANGE_INVALID', status=400)
    if to_dt - from_dt > timedelta(days=MAX_SPAN_DAYS):
        return error_response('时间区间最大跨度为 31 天',
                              error_code='AUDIT_RANGE_TOO_WIDE', status=400)

    filters, bad_filter = _parse_filters()
    if bad_filter:
        return error_response('查询参数不合法: %s' % bad_filter,
                              error_code='AUDIT_FILTER_INVALID', status=400)

    page, bad_page = _parse_int_arg('page', 1)
    size, bad_size = _parse_int_arg('size', DEFAULT_PAGE_SIZE,
                                    maximum=MAX_PAGE_SIZE)
    if bad_page or bad_size:
        return error_response('分页参数不合法（page >= 1，1 <= size <= %d）'
                              % MAX_PAGE_SIZE,
                              error_code='AUDIT_PAGE_INVALID', status=400)

    tenant_id = current_tenant_id()
    ds = _get_data_source()
    from_ts = from_dt.isoformat()
    to_ts = to_dt.isoformat()

    result = query_audit(ds, tenant_id=tenant_id, from_ts=from_ts,
                         to_ts=to_ts, filters=filters, page=page, size=size)
    # §7.2：查询本身也写审计（fail-closed）
    record_query(ds, tenant_id=tenant_id, user_id=user.get('user_id'),
                 user_name=str(user.get('name') or user.get('username') or ''),
                 from_ts=from_ts, to_ts=to_ts, filters=filters,
                 request_meta=_request_meta())
    return ok_list(result['items'], total=result['total'],
                   page=result['page'], page_size=result['page_size'])