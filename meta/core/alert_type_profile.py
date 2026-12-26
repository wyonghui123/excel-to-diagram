# -*- coding: utf-8 -*-
"""告警类型配置（L0）：profile 读取 / 告警上报校验。

真源：``alert_type_profiles``（声明式配置，见 meta/schemas/alert_type_profile.yaml，
PTOM S1，spec §15.2.2）。

口径（与 ``meta.core.task_kind_profile`` 同构，spec §15.2.2 L1387）:
  · 缺配置表 / 空 ``alert_type`` 返回中性 profile（无法校验的不误杀）；
  · 未知告警类型抛 ``ALERT_TYPE_UNKNOWN``；
  · 已停用（``is_enabled`` 为假）抛 ``ALERT_TYPE_DISABLED``；
  · ``severity`` 默认值由 ``report()`` 注入落库快照；``is_action_required`` /
    ``task_priority`` / ``assignee_role`` 仅供通知与工作台策略消费。

分层：本模块属 L0，只依赖 ``meta.core``，不得 import ``meta.services``。
"""

from functools import lru_cache
from typing import Any, Dict, Optional

from meta.core.coercion import is_blank
from meta.core.schema_metadata import schema_field_map
from meta.core.tenant_sql_guard import apply_tenant_scope

TABLE = 'alert_type_profiles'

#: 机器可读错误码（服务层转换 AlertEventError 用）
ALERT_TYPE_UNKNOWN = 'ALERT_TYPE_UNKNOWN'
ALERT_TYPE_DISABLED = 'ALERT_TYPE_DISABLED'

#: 24 个告警类型编码（与 alert_event.yaml alert_type inline enum 同源，spec §14.2.1；
#: 旧 tasks 只读投影显式枚举清单，禁止 LIKE 前缀匹配）
ALERT_TYPE_CODES = (
    'atp_calibrate', 'offline_conflict', 'channel_off_shelf', 'store_short_pick',
    'promise_recalc', 'pickup_slot_release', 'channel_map_missing',
    'channel_status_unmapped', 'channel_address_decrypt_failed',
    'channel_order_exception', 'channel_stock_sync_failed',
    'channel_waybill_failed', 'channel_ship_overdue',
    'channel_collection_overdue', 'channel_false_shipment_risk',
    'channel_invoice_upload', 'channel_privacy_number_expiry',
    'channel_presale_due', 'channel_after_sale_deadline',
    'channel_arbitration', 'channel_settlement_diff', 'channel_auth_expiry',
    'after_sale_deadline', 'after_sale_arbitration',
)

_NEUTRAL_PROFILE = {
    'severity': 'minor',
    'is_action_required': 1,
    'task_priority': 'P2',
    'is_enabled': 1,
}


@lru_cache(maxsize=1)
def alert_type_meta() -> Dict[str, Dict[str, str]]:
    """告警类型展示元数据（label/color），由 alert_event.yaml enum_values 派生。"""
    field = schema_field_map('alert_event').get('alert_type') or {}
    meta: Dict[str, Dict[str, str]] = {}
    for entry in field.get('enum_values') or []:
        if not isinstance(entry, dict) or entry.get('value') is None:
            continue
        code = str(entry['value'])
        meta[code] = {
            'label': str(entry.get('label') or code),
            'color': str(entry.get('color') or ''),
        }
    return meta


def alert_type_label(alert_type: Any) -> str:
    """展示标签（未知/空值回退原码；服务层不硬编码中文标签）。"""
    code = '' if is_blank(alert_type) else str(alert_type)
    entry = alert_type_meta().get(code)
    return entry['label'] if entry else code


class AlertTypeProfileError(ValueError):
    """告警类型配置错误；字段与 ``TaskKindProfileError`` 对齐，便于服务层无损转换。"""

    def __init__(self, code: str, message: str,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {'code': self.code, 'message': self.message,
                'details': self.details, 'success': False}


def _table_exists(ds) -> bool:
    try:
        return bool(ds.execute('PRAGMA table_info("%s")' % TABLE).fetchall())
    except Exception:  # noqa: BLE001 - 精简夹具无 PRAGMA 支持
        return False


def _fetch_all(ds, sql: str, params) -> list:
    """兼容 DataSource(.query) 与 sqlite3.Connection(.execute) 两种连接。"""
    query_fn = getattr(ds, 'query', None)
    if callable(query_fn):
        return list(query_fn(sql, params))
    cursor = ds.execute(sql, params)
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def load_profile(ds, alert_type: Any) -> Dict[str, Any]:
    """读告警类型配置；缺表 / 空 type 返回中性 profile，未知 / 停用抛错。"""
    if is_blank(alert_type) or not _table_exists(ds):
        return dict(_NEUTRAL_PROFILE)
    sql, params = apply_tenant_scope(
        'SELECT * FROM %s WHERE alert_type = ?' % TABLE, [alert_type], TABLE,
        data_source=ds)
    rows = _fetch_all(ds, sql, params)
    if not rows:
        raise AlertTypeProfileError(ALERT_TYPE_UNKNOWN, '未注册的告警类型',
                                    {'alert_type': alert_type})
    profile = rows[0]
    if not profile.get('is_enabled'):
        raise AlertTypeProfileError(ALERT_TYPE_DISABLED, '告警类型已停用',
                                    {'alert_type': alert_type})
    return profile
