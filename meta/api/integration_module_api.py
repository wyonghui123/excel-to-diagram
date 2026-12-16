# -*- coding: utf-8 -*-
"""集成模块 API（M2）：连接管理 + 投递运行面。

依据: docs/specs/spec-integration-module-2026-11-15.md
  §6 FR-1（连接 CRUD）/ FR-2（连通性测试）/ FR-7（in/out messages 运行面）
  §8 UI 三视图（配置面 / 运行面 / 交付面）
  §10 AC-1（secret 不回显）/ AC-7（删除被引用连接 → 409）

边界:
  · 只读投递事实（`notification_deliveries`），不新建第二套投递表 / 收件箱；
  · 手动重试复用 `notification_api` 的归属校验与 5 秒去抖，不复制第二份实现；
  · 连接配置与订阅解绑由调用方完成，删除前置检查只返回 409。
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from flask import Blueprint, request, send_file
from werkzeug.utils import secure_filename

from meta.api._response_contract import error_response, ok, ok_list
from meta.api.notification_api import (
    RETRY_DEBOUNCE_SECONDS,
    _can_retry_all,
    _current_user_id,
    _retry_debounce,
    _same_user,
)
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition
from meta.core.yaml_loader import load_yaml_file
from meta.services.auth_middleware import get_current_user, is_admin, login_required
from meta.services.import_staging_service import ImportStagingService
from meta.services.integration_connection_service import (
    IntegrationConnectionConflict,
    IntegrationConnectionError,
    IntegrationConnectionService,
)

logger = logging.getLogger(__name__)

integration_module_bp = Blueprint('integration_module', __name__)

ds = None
#: 跨实例入站接收端（S4.6）；None 表示仅验签、不落业务表
_collab_receiver = None

DELIVERY_TABLE = 'notification_deliveries'

#: 可手动重试的投递状态（delivered/sending 不动；dead 为终态但允许人工重试）
RETRYABLE_STATUSES = ('failed', 'skipped', 'dead')

MAX_PAGE_SIZE = 200
DEFAULT_PAGE_SIZE = 20


def init_integration_module_api(datasource, collab_receiver=None) -> None:
    global ds, _collab_receiver
    ds = datasource
    _collab_receiver = collab_receiver


def _collab_transport():
    """按当前数据源组装 B2bTransport（测试可替换）。"""
    from meta.core.collaboration_port import build_b2b_transport

    return build_b2b_transport(ds, receiver=_collab_receiver)


def _service() -> IntegrationConnectionService:
    return IntegrationConnectionService(ds)


def _require_service():
    if not ds:
        return error_response('Service not initialized', status=500)
    return None


def _require_admin():
    if not is_admin(get_current_user()):
        return error_response('您没有执行此操作的权限', status=403)
    return None


def _int_arg(name: str, default: Optional[int] = None,
             minimum: Optional[int] = None,
             maximum: Optional[int] = None) -> Optional[int]:
    raw = request.args.get(name)
    if raw is None or raw == '':
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    if minimum is not None:
        value = max(value, minimum)
    if maximum is not None:
        value = min(value, maximum)
    return value


def _bool_arg(name: str) -> Optional[bool]:
    raw = request.args.get(name)
    if raw is None or raw == '':
        return None
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


# ------------------------------------------------------------------ 取值域
#: 选项来源：键名（前端消费）→ (YAML 文件 stem, 字段 id)。
#: 纪律：本表只声明「哪些字段的取值域要暴露」，值本身一律来自 meta/schemas/*.yaml；
#:      前端不得再复制一份常量数组（见 plan-integration-p1p2-2026-11-16.md §6.4 S3）。
OPTION_SOURCES = {
    'connection_channel': ('integration_connection', 'channel_type'),
    'connection_direction': ('integration_connection', 'direction'),
    'connection_auth_type': ('integration_connection', 'auth_type'),
    'delivery_status': ('notification_delivery', 'status'),
    'delivery_channel': ('notification_delivery', 'channel'),
    'delivery_target_type': ('notification_delivery', 'target_type'),
    'delivery_direction': ('notification_delivery', 'direction'),
    'staging_status': ('import_staging_rows', 'status'),
}

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'

_options_cache: Optional[Dict[str, List[Dict[str, Any]]]] = None

#: 列表排序白名单：MetaListPage 的列排序下发 `?ordering=field` / `?ordering=-field`，
#: 只认白名单内的列（未声明的排序参数一律忽略，避免拼接任意列名）。
CONNECTION_ORDER_COLUMNS = {
    'code', 'name', 'channel_type', 'direction', 'auth_type',
    'has_secret', 'timeout_ms', 'retry_max', 'enabled', 'updated_at',
}
DELIVERY_ORDER_COLUMNS = {
    'id': 'd.id',
    'event_type': 'e.event_type',
    'object_type': 'e.object_type',
    'connection_code': 'c.code',
    'channel': 'd.channel',
    'target': 'd.target',
    'direction': 'd.direction',
    'target_type': 'd.target_type',
    'status': 'd.status',
    'attempts': 'd.attempts',
    'next_retry_at': 'd.next_retry_at',
    'created_at': 'd.created_at',
}


def _parse_ordering() -> Tuple[Optional[str], bool]:
    """解析 `?ordering=[-]field`，返回 (field, desc)；未声明返回 (None, False)。"""
    raw = (request.args.get('ordering') or '').strip()
    if not raw:
        return None, False
    if raw.startswith('-'):
        return raw[1:], True
    return raw, False


def _sort_rows(rows: List[Dict[str, Any]], allowed: set) -> List[Dict[str, Any]]:
    """内存排序（连接列表在服务层已全量取出，分页前排序即可）。"""
    field, desc = _parse_ordering()
    if not field or field not in allowed:
        return rows
    return sorted(rows, key=lambda r: (r.get(field) is None, r.get(field)), reverse=desc)


def _field_options(object_id: str, field_id: str) -> List[Dict[str, Any]]:
    obj = load_yaml_file(str(SCHEMA_DIR / ('%s.yaml' % object_id)))
    if obj is None:
        raise RuntimeError('元数据加载失败: %s' % object_id)
    for meta_field in obj.fields:
        if meta_field.id == field_id:
            return [dict(item) for item in (meta_field.ui.options or [])]
    raise RuntimeError('字段未声明取值域: %s.%s' % (object_id, field_id))


def build_options() -> Dict[str, Any]:
    """取各字段的取值域；`retryable_status` 是 `delivery_status` 的子集。"""
    global _options_cache
    if _options_cache is None:
        _options_cache = {
            key: _field_options(*source) for key, source in OPTION_SOURCES.items()
        }
    payload: Dict[str, Any] = {
        key: [dict(item) for item in values]
        for key, values in _options_cache.items()
    }
    labels = {item.get('value'): item.get('label')
              for item in payload['delivery_status']}
    payload['retryable_status'] = [
        {'value': value, 'label': labels.get(value, value)}
        for value in RETRYABLE_STATUSES
    ]
    return payload


@integration_module_bp.route('/api/v2/integrations/options', methods=['GET'])
@login_required
def list_options():
    """配置面 / 运行面 / 交付面的下拉取值域（单一事实来自 YAML）。"""
    try:
        return ok(build_options())
    except RuntimeError as exc:
        logger.error('[integration] 取值域加载失败: %s', exc)
        return error_response('取值域元数据加载失败', status=500)


# ------------------------------------------------------------------ 连接配置
@integration_module_bp.route('/api/v2/integrations/connections', methods=['GET'])
@login_required
def list_connections():
    """连接列表（配置面）。"""
    denied = _require_service() or _require_admin()
    if denied:
        return denied
    try:
        rows = _service().list_connections(
            enabled=_bool_arg('enabled'),
            channel_type=request.args.get('channel_type') or None,
            # MetaListPage 的 keyword 过滤器会以 `search` 下发，两个名字都接受
            keyword=request.args.get('keyword') or request.args.get('search') or None,
        )
    except IntegrationConnectionError as exc:
        return error_response(str(exc), status=400)
    rows = _sort_rows(rows, CONNECTION_ORDER_COLUMNS)
    page = _int_arg('page', 1, 1)
    page_size = _int_arg('page_size', DEFAULT_PAGE_SIZE, 1, MAX_PAGE_SIZE)
    start = (page - 1) * page_size
    return ok_list(rows[start:start + page_size], total=len(rows),
                   page=page, page_size=page_size)


@integration_module_bp.route('/api/v2/integrations/connections', methods=['POST'])
@login_required
def create_connection():
    """新建连接。secret_ref 只接受引用，不接受明文。"""
    denied = _require_service() or _require_admin()
    if denied:
        return denied
    payload = request.get_json(silent=True) or {}
    try:
        row = _service().create(payload, _current_user_id())
    except IntegrationConnectionConflict as exc:
        return error_response(str(exc), status=409,
                             details={'refs': exc.refs})
    except IntegrationConnectionError as exc:
        return error_response(str(exc), status=400)
    return ok(row), 201


@integration_module_bp.route(
    '/api/v2/integrations/connections/<string:code>', methods=['PUT'])
@login_required
def update_connection(code):
    """更新连接（只改传入字段）。"""
    denied = _require_service() or _require_admin()
    if denied:
        return denied
    payload = request.get_json(silent=True) or {}
    try:
        row = _service().update(code, payload)
    except IntegrationConnectionConflict as exc:
        return error_response(str(exc), status=409,
                             details={'refs': exc.refs})
    except IntegrationConnectionError as exc:
        return error_response(str(exc), status=400)
    if not row:
        return error_response('连接不存在: %s' % code, status=404)
    return ok(row)


@integration_module_bp.route(
    '/api/v2/integrations/connections/<string:code>', methods=['DELETE'])
@login_required
def delete_connection(code):
    """删除连接；仍被订阅或投递引用时返回 409。"""
    denied = _require_service() or _require_admin()
    if denied:
        return denied
    try:
        result = _service().delete(code)
    except IntegrationConnectionConflict as exc:
        return error_response(str(exc), status=409,
                             details={'refs': exc.refs})
    if not result:
        return error_response('连接不存在: %s' % code, status=404)
    return ok(result)


@integration_module_bp.route(
    '/api/v2/integrations/collab/dangling-refs', methods=['GET'])
@login_required
def list_collab_dangling_refs():
    """跨实例悬空引用巡检（只读，不落表；spec §12.20）。

    扫描 ``source_doc_no`` 形如 uid 但本地无对应行的记录，分页返回
    ``{table, id, source_doc_no}``；结果供 doctor / 运维排查，不参与门禁。
    """
    denied = _require_service() or _require_admin()
    if denied:
        return denied
    from meta.core.collab_ref import find_dangling

    table = (request.args.get('table') or '').strip() or None
    try:
        rows = find_dangling(ds, table=table)
    except Exception as exc:  # noqa: BLE001 - 巡检失败不影响连接配置
        logger.error('[integration] 悬空引用巡检失败: %s', exc)
        return error_response('悬空引用巡检失败', status=500)
    rows = _sort_rows(rows, {'table', 'id'})
    page = _int_arg('page', 1, 1)
    page_size = _int_arg('page_size', DEFAULT_PAGE_SIZE, 1, MAX_PAGE_SIZE)
    start = (page - 1) * page_size
    return ok_list(rows[start:start + page_size], total=len(rows),
                   page=page, page_size=page_size)


@integration_module_bp.route(
    '/api/v2/integrations/connections/<string:code>/test', methods=['POST'])
@login_required
def test_connection(code):
    """连通性测试：webhook 空探测 / rest HEAD / file 目录检查。"""
    denied = _require_service() or _require_admin()
    if denied:
        return denied
    try:
        result = _service().test_connection(code)
    except IntegrationConnectionError as exc:
        return error_response(str(exc), status=400)
    if not result:
        return error_response('连接不存在: %s' % code, status=404)
    return ok(result)


# ------------------------------------------------------------------ 投递运行面
@integration_module_bp.route('/api/v2/integrations/deliveries', methods=['GET'])
@login_required
def list_deliveries():
    """in/out messages：投递事实列表（按连接 / 事件 / 状态 / 时间过滤）。"""
    denied = _require_service() or _require_admin()
    if denied:
        return denied

    service = _service()
    if not service.has_delivery_facts():
        return error_response(
            '投递事实列未就绪，请执行集成模块数据层迁移', status=503)

    page = _int_arg('page', 1, 1)
    page_size = _int_arg('page_size', DEFAULT_PAGE_SIZE, 1, MAX_PAGE_SIZE)

    where: List[str] = []
    params: List[Any] = []

    def _eq(column: str, value: Any) -> None:
        if value is None or value == '':
            return
        where.append('d.%s = ?' % column)
        params.append(value)

    _eq('event_id', _int_arg('event_id'))
    _eq('subscription_id', _int_arg('subscription_id'))
    _eq('connection_id', _int_arg('connection_id'))
    _eq('status', request.args.get('status') or None)
    _eq('business_state', request.args.get('business_state') or None)
    _eq('target_type', request.args.get('target_type') or None)
    _eq('direction', request.args.get('direction') or None)

    since = request.args.get('since')
    if since:
        where.append('d.created_at >= ?')
        params.append(since)
    until = request.args.get('until')
    if until:
        where.append('d.created_at <= ?')
        params.append(until)

    d_clause, d_params = tenant_condition(DELIVERY_TABLE, ds, column_prefix='d.')
    if d_clause:
        where.append(d_clause)
        params.extend(d_params)
    e_clause, e_params = tenant_condition('change_events', ds, column_prefix='e.')
    c_clause, c_params = tenant_condition(
        'integration_connection', ds, column_prefix='c.')
    e_on = (' AND ' + e_clause) if e_clause else ''
    c_on = (' AND ' + c_clause) if c_clause else ''

    clause = (' WHERE ' + ' AND '.join(where)) if where else ''

    # 列排序：只认 YAML 列声明过的白名单，默认按主键倒序（最新在前）
    order_sql = 'd.id DESC'
    order_field, order_desc = _parse_ordering()
    order_column = DELIVERY_ORDER_COLUMNS.get(order_field or '')
    if order_column:
        order_sql = '%s %s' % (order_column, 'DESC' if order_desc else 'ASC')

    total_row = ds.execute(
        'SELECT COUNT(*) FROM %s d%s' % (DELIVERY_TABLE, clause),
        tuple(params)).fetchone()
    total = int(total_row[0]) if total_row else 0

    select_sql = (
        'SELECT d.id, d.event_id, d.subscription_id, d.user_id, d.channel, '
        'd.target, d.status, d.business_state, d.message_id, d.receipt_type, '
        'd.signed, d.received_at, d.attempts, d.last_error, d.next_retry_at, '
        'd.delivered_at, d.created_at, d.connection_id, d.target_type, '
        'd.direction, e.object_type, e.object_id, e.event_type, '
        'e.origin_instance_code, c.code AS connection_code '
        'FROM %s d '
        'LEFT JOIN change_events e ON e.id = d.event_id' + e_on + ' '
        'LEFT JOIN integration_connection c ON c.id = d.connection_id' + c_on +
        ' %s ORDER BY %s LIMIT ? OFFSET ?'
    ) % (DELIVERY_TABLE, clause, order_sql)
    cursor = ds.execute(
        select_sql,
        tuple(e_params) + tuple(c_params) + tuple(params)
        + (page_size, (page - 1) * page_size))
    rows = cursor.fetchall()
    columns = [desc[0] for desc in cursor.description]

    items = [dict(zip(columns, row)) for row in rows]
    return ok_list(items, total=total, page=page, page_size=page_size)


@integration_module_bp.route('/api/v2/integrations/deliveries/stats', methods=['GET'])
@login_required
def delivery_stats():
    """投递状态分布（运行面顶部指标）。

    `retry_exhausted` 是派生判定（status=failed 且 next_retry_at IS NULL ⇒ 重试预算
    已耗尽、进入终态），**不是**新的状态值 —— 状态集合仍只由 YAML `delivery_status`
    声明（见 plan-integration-p1p2 §6.4 S6）。
    """
    denied = _require_service() or _require_admin()
    if denied:
        return denied
    if not _service().has_delivery_facts():
        return error_response(
            '投递事实列未就绪，请执行集成模块数据层迁移', status=503)

    status_sql, status_params = apply_tenant_scope(
        'SELECT status, COUNT(*) FROM %s GROUP BY status' % DELIVERY_TABLE,
        (), DELIVERY_TABLE, data_source=ds)
    status_counts = {
        row[0]: int(row[1])
        for row in ds.execute(status_sql, tuple(status_params)).fetchall()
    }
    exhausted_sql, exhausted_params = apply_tenant_scope(
        'SELECT COUNT(*) FROM %s WHERE status = ? AND next_retry_at IS NULL'
        % DELIVERY_TABLE, ('failed',), DELIVERY_TABLE, data_source=ds)
    exhausted_row = ds.execute(
        exhausted_sql, tuple(exhausted_params)).fetchone()
    latency_sql, latency_params = apply_tenant_scope(
        'SELECT AVG((julianday(delivered_at) - julianday(created_at)) * 86400000.0) '
        'FROM %s WHERE status = ? AND delivered_at IS NOT NULL' % DELIVERY_TABLE,
        ('delivered',), DELIVERY_TABLE, data_source=ds)
    latency_row = ds.execute(
        latency_sql, tuple(latency_params)).fetchone()

    avg_latency_ms = None
    if latency_row and latency_row[0] is not None:
        avg_latency_ms = int(round(float(latency_row[0])))
    try:
        payload = shape_delivery_stats(
            status_counts,
            int(exhausted_row[0]) if exhausted_row else 0,
            avg_latency_ms,
        )
    except RuntimeError as exc:
        logger.error('[integration] 投递统计取值域加载失败: %s', exc)
        return error_response('取值域元数据加载失败', status=500)
    return ok(payload)


def shape_delivery_stats(status_counts: Dict[str, int],
                         retry_exhausted: int,
                         avg_latency_ms: Optional[int] = None) -> Dict[str, Any]:
    """纯整形：状态顺序与标题一律取自 YAML 声明（`delivery_status`）。"""
    declared = build_options()['delivery_status']
    known = [item['value'] for item in declared]
    by_status = [
        {
            'value': item['value'],
            'label': item['label'],
            'count': int(status_counts.get(item['value'], 0)),
        }
        for item in declared
    ]
    # 库里若出现未声明状态（历史数据 / 手工写入），保留但排在末尾，不静默丢数
    for value, count in status_counts.items():
        if value not in known:
            by_status.append({'value': value, 'label': value, 'count': int(count)})

    return {
        'total': sum(int(count) for count in status_counts.values()),
        'by_status': by_status,
        'retryable': sum(int(status_counts.get(status, 0))
                         for status in RETRYABLE_STATUSES),
        'retry_exhausted': int(retry_exhausted),
        'avg_latency_ms': (None if avg_latency_ms is None
                           else int(round(float(avg_latency_ms)))),
        'latency_note': 'delivered_at - created_at 的均值（毫秒）；'
                        '只统计已投递且时间戳可解析的行，None = 无样本',
    }


@integration_module_bp.route(
    '/api/v2/integrations/deliveries/<int:delivery_id>/retry',
    methods=['POST'])
@login_required
def retry_delivery(delivery_id):
    """单条投递重试：复用事件归属校验 + 5 秒去抖，只重置本条。

    与 `notification_api.retry_event` 的差别：后者按事件重置全部失败投递，
    这里只重置指定投递（其余行的 attempts / status 不变）。
    """
    denied = _require_service()
    if denied:
        return denied

    user = get_current_user() or {}
    user_id = user.get('user_id')

    delivery = ds.find_by_id(DELIVERY_TABLE, delivery_id)
    if not delivery:
        return error_response('投递记录不存在: %s' % delivery_id, status=404)

    if not (_same_user(delivery.get('user_id'), user_id)
            or _can_retry_all(user)):
        return error_response('您没有执行此操作的权限', status=403)

    status = delivery.get('status')
    if status not in RETRYABLE_STATUSES:
        return ok({
            'delivery_id': delivery_id,
            'event_id': delivery.get('event_id'),
            'status': status,
            'reset': 0,
            'attempted': 0,
            'debounced': False,
            'message': '当前状态不可重试',
        })

    event_id = delivery.get('event_id')
    debounce_key = (event_id, user_id)
    now_monotonic = time.monotonic()
    last = _retry_debounce.get(debounce_key)
    if last is not None and now_monotonic - last < RETRY_DEBOUNCE_SECONDS:
        return ok({
            'delivery_id': delivery_id,
            'event_id': event_id,
            'reset': 0,
            'attempted': 0,
            'debounced': True,
            'message': '5 秒内重复点击已忽略',
        })
    _retry_debounce[debounce_key] = now_monotonic

    event = ds.find_by_id('change_events', event_id) if event_id else None
    if not event:
        return error_response('关联事件不存在: %s' % event_id, status=404)

    try:
        from meta.services.change_event_dispatcher import ChangeEventDispatcher

        ds.update(DELIVERY_TABLE, delivery_id, {
            'status': 'pending',
            'next_retry_at': None,
        })
        dispatcher = ChangeEventDispatcher(ds)
        stats = dispatcher.redeliver_pending(event_id, event, force=True)
    except Exception as exc:
        logger.error('Failed to retry delivery %s: %s', delivery_id, exc)
        return error_response(str(exc), status=500)

    return ok({
        'delivery_id': delivery_id,
        'event_id': event_id,
        'reset': 1,
        'debounced': False,
        'message': '已重置 1 条投递',
        **stats,
    })


# ---------------------------------------------------------------- 导入 staging
def _staging() -> ImportStagingService:
    return ImportStagingService(ds)


def _batch_not_found(batch_no: str):
    return error_response('导入批次不存在: %s' % batch_no, status=404)


@integration_module_bp.route('/api/v2/integrations/imports', methods=['POST'])
@login_required
def submit_import_batch():
    """三段式导入入口（FR-4：mode=preview|execute）。

    staging → 校验 → 提交由 `import_export_service.import_cascade` 内嵌执行，
    本入口只做文件落盘与参数编排（薄封装，不复制第二套导入实现）。
    """
    denied = _require_service()
    if denied:
        return denied

    upload = request.files.get('file')
    if upload is None or not (upload.filename or '').strip():
        return error_response('未上传文件', status=400)

    from meta.api.export_import_api import (
        UPLOAD_FOLDER, allowed_file, get_import_export_service,
    )

    if not allowed_file(upload.filename):
        return error_response('只支持 Excel 文件（.xlsx/.xls）', status=400)

    mode = (request.form.get('mode') or 'preview').strip().lower()
    if mode not in ('preview', 'execute'):
        return error_response('mode 只支持 preview|execute', status=400)

    context: dict = {}
    for key in ('version_id', 'product_id'):
        raw = request.form.get(key)
        if raw in (None, ''):
            continue
        try:
            context[key] = int(raw)
        except (TypeError, ValueError):
            return error_response('%s 必须为整数' % key, status=400)

    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    file_path = os.path.join(UPLOAD_FOLDER, secure_filename(upload.filename))
    upload.save(file_path)

    try:
        result = get_import_export_service().import_cascade(
            file_path,
            mode,
            request.form.get('conflict_strategy') or 'upsert',
            context,
            force_override_explicit_mode=(
                request.form.get('force_override_explicit_mode') or 'true'
            ).strip().lower() == 'true',
        )
    except Exception as exc:  # fail-open：导入失败不落半套数据，直接返回原因
        logger.exception('[integration] 导入失败: %s', exc)
        return error_response('导入失败: %s' % exc, status=500)

    payload = {
        'mode': mode,
        'batch_no': result.batch_no,
        'staging_rows': getattr(result, 'staging_rows', None),
    }
    if mode == 'preview':
        payload['validation'] = getattr(result, 'validation', None)
        payload['import_order'] = getattr(result, 'import_order', None)
    else:
        payload.update({
            'success': getattr(result, 'success', False),
            'results': getattr(result, 'results', None),
            'errors': getattr(result, 'errors', None),
            'error_report_path': getattr(result, 'error_report_path', None),
        })
    return ok(payload)


@integration_module_bp.route('/api/v2/integrations/imports', methods=['GET'])
@login_required
def list_import_batches():
    """批次列表（运行面入口）：按批次聚合，最新在前。"""
    denied = _require_service() or _require_admin()
    if denied:
        return denied

    page = _int_arg('page', 1, 1)
    page_size = _int_arg('page_size', DEFAULT_PAGE_SIZE, 1, MAX_PAGE_SIZE)
    items, total = _staging().list_batches(
        object_type=request.args.get('object_type') or None,
        page=page,
        page_size=page_size,
    )
    return ok_list(items, total=total, page=page, page_size=page_size)


@integration_module_bp.route(
    '/api/v2/integrations/imports/<string:batch_no>', methods=['GET'])
@login_required
def get_import_batch(batch_no):
    """批次汇总（行数按 status 聚合 + TTL）。"""
    denied = _require_service() or _require_admin()
    if denied:
        return denied
    service = _staging()
    if not service.batch_info(batch_no):
        return _batch_not_found(batch_no)
    return ok(service.summary(batch_no))


@integration_module_bp.route(
    '/api/v2/integrations/imports/<string:batch_no>/rows', methods=['GET'])
@login_required
def list_import_rows(batch_no):
    """staging 行（可按状态 / 错误码 / 对象过滤）。"""
    denied = _require_service() or _require_admin()
    if denied:
        return denied
    service = _staging()
    if not service.batch_info(batch_no):
        return _batch_not_found(batch_no)

    page = _int_arg('page', 1, 1)
    page_size = _int_arg('page_size', 50, 1, MAX_PAGE_SIZE)
    items, total = service.list_rows(
        batch_no,
        status=request.args.get('status') or None,
        error_code=request.args.get('error_code') or None,
        object_type=request.args.get('object_type') or None,
        page=page,
        page_size=page_size,
    )
    return ok_list(items, total=total, page=page, page_size=page_size)


@integration_module_bp.route(
    '/api/v2/integrations/imports/<string:batch_no>/rows/<string:object_type>/'
    '<int:row_no>', methods=['GET'])
@login_required
def get_import_row(batch_no, object_type, row_no):
    """单行详情（含原始行 payload，超 64KB 时只有截断摘要）。"""
    denied = _require_service() or _require_admin()
    if denied:
        return denied
    row = _staging().get_row(batch_no, object_type, row_no)
    if not row:
        return error_response('staging 行不存在: %s#%s' % (object_type, row_no),
                             status=404)
    return ok(row)


@integration_module_bp.route(
    '/api/v2/integrations/imports/<string:batch_no>/error-report',
    methods=['GET'])
@login_required
def download_import_error_report(batch_no):
    """错误报告下载（CSV）；批次过期后返回 410。"""
    denied = _require_service() or _require_admin()
    if denied:
        return denied
    service = _staging()
    info = service.batch_info(batch_no)
    if not info:
        return _batch_not_found(batch_no)
    if info.get('expired'):
        return error_response('导入批次已过期（保留 %s 天）' % info.get('ttl_days'),
                             status=410)

    path = service.error_report(batch_no)
    if not path or not os.path.exists(path):
        return error_response('该批次没有失败行', status=404)
    return send_file(path, mimetype='text/csv', as_attachment=True,
                     download_name=os.path.basename(path))


# ── 跨实例入站（S4.6）────────────────────────────────────────────────

@integration_module_bp.route('/api/v2/collab/inbound', methods=['POST'])
def collab_inbound():
    """跨实例入站：连接门禁 → HMAC/时间戳 → 反序列化 → 接收端。

    不使用登录态：身份由 ``X-Instance-Code`` + 连接行 + HMAC 共同证明。
    """
    if ds is None:
        return error_response('Service not initialized', status=500)

    from meta.core.collaboration_port import (
        ConnectionDenied,
        InvalidPayload,
        SignatureInvalid,
    )

    raw = request.get_data() or b''
    try:
        result = _collab_transport().receive_http(raw, request.headers)
    except ConnectionDenied as exc:
        logger.warning('[collab] 入站被门禁拒绝: %s', exc)
        return error_response(str(exc), status=403)
    except SignatureInvalid as exc:
        logger.warning('[collab] 入站签名校验失败: %s', exc)
        return error_response(str(exc), status=401)
    except InvalidPayload as exc:
        return error_response(str(exc), status=400)
    except NotImplementedError as exc:
        return error_response(str(exc), status=501)
    return ok({'business_state': result.business_state,
               'receipt_id': result.receipt_id})


# ---------------------------------------------------------------- 入站暂存（S8）
@integration_module_bp.route('/api/v2/integrations/collab/holds', methods=['GET'])
@login_required
def list_collab_holds():
    """入站暂存列表（按状态 / 连接 / uid 过滤，分页）。"""
    denied = _require_service() or _require_admin()
    if denied:
        return denied

    from meta.core import collab_hold

    page = _int_arg('page', 1, 1)
    page_size = _int_arg('page_size', DEFAULT_PAGE_SIZE, 1, MAX_PAGE_SIZE)
    try:
        items, total = collab_hold.list_holds(
            ds,
            status=request.args.get('status') or None,
            connection_id=_int_arg('connection_id'),
            uid=request.args.get('uid') or None,
            page=page,
            page_size=page_size,
        )
    except Exception as exc:  # noqa: BLE001 - 旧库无暂存表
        logger.warning('[collab] 读取入站暂存失败: %s', exc)
        return error_response('入站暂存表未就绪，请执行 v345 迁移', status=503)
    return ok_list(items, total=total, page=page, page_size=page_size)


@integration_module_bp.route(
    '/api/v2/integrations/collab/holds/<int:hold_id>/replay',
    methods=['POST'])
@login_required
def replay_collab_hold(hold_id: int):
    """人工重放暂存报文（走正常受理路径，幂等）。"""
    denied = _require_service() or _require_admin()
    if denied:
        return denied
    if _collab_receiver is None:
        return error_response('入站接收端未初始化', status=500)

    from meta.core import collab_hold

    result = collab_hold.replay(ds, hold_id, _collab_receiver)
    logger.info('[collab] 暂存重放 id=%s status=%s detail=%s',
                hold_id, result.get('status'), result.get('detail'))
    if result.get('not_found'):
        return error_response('暂存记录不存在', status=404)
    if not result.get('ok'):
        return error_response(result.get('detail') or '重放未被受理', status=409)
    return ok(result)


@integration_module_bp.route(
    '/api/v2/integrations/collab/holds/<int:hold_id>/discard',
    methods=['POST'])
@login_required
def discard_collab_hold(hold_id: int):
    """人工丢弃暂存报文（终态，幂等）。"""
    denied = _require_service() or _require_admin()
    if denied:
        return denied

    from meta.core import collab_hold

    result = collab_hold.discard(ds, hold_id)
    logger.info('[collab] 暂存丢弃 id=%s status=%s', hold_id, result.get('status'))
    if result.get('not_found'):
        return error_response('暂存记录不存在', status=404)
    return ok(result)