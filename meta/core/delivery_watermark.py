# -*- coding: utf-8 -*-
"""分发水位只读推导（MDM-P1 FR-4 / AC-MDM-08/09/16/21/25）。

口径（spec-master-data-governance-2026-11-22 §4.4）：
    水位 = 该连接已成功投递（``status='delivered'``）的记录中，业务表
    ``version`` 的最大值；更高版本未投递记为 ``blocking``，水位不前进。

实现约束：
    - **零 DDL**：不新增列、不物化，只做联表推导（>100 万行或 P95>500ms 才评审 v351+）；
    - ``change_events`` 只用于把投递行指回业务对象（``object_type`` + ``object_id``），
      **不作为版本来源**（事件表无 ``doc_version``）；版本只读业务表；
    - 无 ``version`` 列的对象返回 ``version_unsupported``，不报错、不伪造水位。
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# 返回状态闭集
STATUS_OK = 'ok'
STATUS_VERSION_UNSUPPORTED = 'version_unsupported'
STATUS_OBJECT_UNKNOWN = 'object_unknown'
STATUS_DATA_SOURCE_UNAVAILABLE = 'data_source_unavailable'

DEFAULT_VERSION_FIELD = 'version'
DELIVERY_TABLE = 'notification_deliveries'
EVENT_TABLE = 'change_events'
#: blocking 明细上限（计数不受限，避免大对象一次拉全表）
BLOCKING_LIMIT = 1000


@dataclass
class WatermarkResult:
    """水位推导结果（固定返回结构，供 API / 对账直接消费）。"""

    object_type: str
    connection_id: int
    status: str = STATUS_OK
    synced_version: Optional[int] = None
    last_delivered_at: Optional[str] = None
    blocking_count: int = 0
    blocking_ids: List[Any] = field(default_factory=list)
    #: 导出用明细（id + version）；不进入 JSON 主结构
    blocking_rows: List[Dict[str, Any]] = field(default_factory=list)
    reason: str = ''

    def as_dict(self) -> Dict[str, Any]:
        return {
            'object_type': self.object_type,
            'connection_id': self.connection_id,
            'status': self.status,
            'synced_version': self.synced_version,
            'last_delivered_at': self.last_delivered_at,
            'blocking_count': self.blocking_count,
            'blocking_ids': list(self.blocking_ids),
        }


def resolve_watermark(object_type: str, connection_id: int, *,
                      meta_obj=None, data_source=None) -> WatermarkResult:
    """只读推导某连接对某对象的同步水位。

    Args:
        object_type: 业务对象 id（如 ``sales_order``）。
        connection_id: ``integration_connection.id``。
        meta_obj: 可选，已解析的元对象（测试注入，避免依赖全局注册表）。
        data_source: 可选，只读数据源（需提供 ``query(sql, params)``）。
    """
    result = WatermarkResult(
        object_type=object_type, connection_id=int(connection_id))

    if meta_obj is None:
        meta_obj = _registry_get(object_type)
    if meta_obj is None:
        result.status = STATUS_OBJECT_UNKNOWN
        result.reason = '对象不存在或无访问权限'
        return result

    version_column = _version_column(meta_obj)
    if not version_column:
        result.status = STATUS_VERSION_UNSUPPORTED
        result.reason = '对象未声明 version 列'
        return result

    ds = data_source or _default_data_source()
    if ds is None:
        result.status = STATUS_DATA_SOURCE_UNAVAILABLE
        result.reason = '数据源不可用'
        return result

    table_name = getattr(meta_obj, 'table_name', '') or ''
    if not table_name:
        result.status = STATUS_OBJECT_UNKNOWN
        result.reason = '对象未声明表名'
        return result

    rows = _query_delivered(ds, table_name, version_column,
                            object_type, result.connection_id)
    versions = [v for v in (_as_int(row.get('version')) for row in rows)
                if v is not None]
    if versions:
        result.synced_version = max(versions)

    timestamps = [row.get('delivered_at') for row in rows
                  if row.get('delivered_at')]
    if timestamps:
        result.last_delivered_at = max(str(ts) for ts in timestamps)

    _fill_blocking(ds, table_name, version_column, result)
    return result


def _query_delivered(ds, table_name: str, version_column: str,
                     object_type: str, connection_id: int) -> List[Dict[str, Any]]:
    """已成功投递的 (投递行, 业务版本) 集合。

    投递行的 ``source_id`` 是事件 id，不能直接 JOIN 业务表；对象身份必须
    经 ``change_events.object_id`` 回指（事件表仍不作版本来源）。
    """
    sql = (
        'SELECT d.delivered_at AS delivered_at, '
        'b.{version} AS version '
        'FROM {delivery} d '
        'JOIN {event} e ON e.id = d.event_id '
        'JOIN {table} b ON b.id = e.object_id '
        "WHERE d.status = 'delivered' "
        "AND d.direction = 'outbound' "
        'AND d.connection_id = ? '
        'AND e.object_type = ?'
    ).format(version=version_column, delivery=DELIVERY_TABLE,
             event=EVENT_TABLE, table=table_name)
    try:
        return ds.query(sql, [connection_id, object_type]) or []
    except Exception:
        return []


def _fill_blocking(ds, table_name: str, version_column: str,
                   result: WatermarkResult) -> None:
    """未被该连接成功同步的更高版本（水位停在已成功版本，不跳过）。"""
    threshold = result.synced_version if result.synced_version is not None else 0
    condition = 'COALESCE({version}, 0) > ?'.format(version=version_column)

    try:
        count_rows = ds.query(
            'SELECT COUNT(*) AS n FROM {table} WHERE {cond}'.format(
                table=table_name, cond=condition),
            [threshold]) or []
    except Exception:
        count_rows = []
    if count_rows:
        result.blocking_count = _as_int(count_rows[0].get('n')) or 0

    try:
        rows = ds.query(
            'SELECT id, {version} AS version FROM {table} WHERE {cond} '
            'ORDER BY {version} ASC, id ASC LIMIT ?'.format(
                version=version_column, table=table_name, cond=condition),
            [threshold, BLOCKING_LIMIT]) or []
    except Exception:
        rows = []

    result.blocking_rows = [
        {'id': row.get('id'), 'version': _as_int(row.get('version'))}
        for row in rows
    ]
    result.blocking_ids = [row['id'] for row in result.blocking_rows]


def _version_column(meta_obj) -> str:
    """取业务表版本列。

    唯一真源：``document_profile.version_field``（默认 ``version``）；
    列必须声明为 STORED 且存在 ``db_column``，否则视为不支持水位。
    """
    profile = getattr(meta_obj, 'document_profile', None)
    version_field = str(
        getattr(profile, 'version_field', '') or DEFAULT_VERSION_FIELD)

    for meta_field in getattr(meta_obj, 'fields', []) or []:
        if meta_field.id != version_field:
            continue
        if getattr(meta_field, 'computed', False):
            return ''
        storage = getattr(meta_field, 'storage', None)
        storage_value = getattr(storage, 'value', storage)
        if storage_value not in (None, 'stored'):
            return ''
        return getattr(meta_field, 'db_column', '') or ''
    return ''


def _as_int(value: Any) -> Optional[int]:
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _registry_get(object_type: str):
    try:
        from meta.core.models import registry
        return registry.get(object_type)
    except Exception:
        return None


def _default_data_source():
    from meta.services.query_service import _get_data_source
    try:
        return _get_data_source()
    except Exception:
        return None
