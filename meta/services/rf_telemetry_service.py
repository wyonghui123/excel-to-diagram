# -*- coding: utf-8 -*-
"""[RF 手持 M2/T10 2026-12-04] RF 轻量埋点入库与保留策略。

设计要点:
  - 独立表 ``rf_telemetry_events``，不进入业务 schema（技术埋点，不做租户菜单/对象建模）；
  - ``(tenant_id, event_id)`` 唯一，``INSERT OR IGNORE`` 保证客户端重试幂等；
  - 90 天保留：``purge_expired`` 由接口按小时机会式触发；
  - 服务端二次白名单 + 脱敏，不信任客户端（前端同规则见 src/services/rfTelemetry.js）。

事件形状（前端扁平结构）::

    {"event_id": "...", "type": "rf_step_scan", "ts": 1730000000000, "task_id": "..."}

除 ``event_id/type/ts`` 外的键视为 props，只保留短字符串/数字/布尔。
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# 表名恒为物理表：未建模为 BO（技术埋点流水），平台检查按例外登记基线。
RF_TELEMETRY_TABLE = 'rf_telemetry_events'
RF_TELEMETRY_EVENTS = (
    'rf_task_open',
    'rf_step_scan',
    'rf_confirm_submit',
    'rf_offline_replay',
)
RF_TELEMETRY_RETENTION_DAYS = 90
RF_TELEMETRY_MAX_BATCH = 50
RF_TELEMETRY_MAX_BYTES = 64 * 1024
RF_TELEMETRY_MAX_PROPS_BYTES = 4 * 1024
RF_TELEMETRY_EVENT_ID_MIN_LEN = 8
RF_TELEMETRY_EVENT_ID_MAX_LEN = 64
RF_TELEMETRY_PROP_MAX_LEN = 64
RF_TELEMETRY_MAX_USER_LEN = 64

RF_TELEMETRY_DDL = """
CREATE TABLE IF NOT EXISTS rf_telemetry_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id VARCHAR(64) NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    user_id VARCHAR(64),
    event_type VARCHAR(40) NOT NULL,
    props_json TEXT,
    client_ts INTEGER,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

RF_TELEMETRY_INDEX_DDL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_rf_telemetry_event '
    'ON rf_telemetry_events(tenant_id, event_id)',
    'CREATE INDEX IF NOT EXISTS ix_rf_telemetry_type_created '
    'ON rf_telemetry_events(event_type, created_at)',
    'CREATE INDEX IF NOT EXISTS ix_rf_telemetry_created '
    'ON rf_telemetry_events(created_at)',
)

RESERVED_KEYS = frozenset(('event_id', 'type', 'ts'))
_SENSITIVE_KEY = re.compile(
    r'(barcode|serial|customer|location|item_code|hu_no|batch_no|token|evidence|note)',
    re.IGNORECASE,
)
_INSERT_SQL = (
    'INSERT OR IGNORE INTO rf_telemetry_events '
    '(event_id, tenant_id, user_id, event_type, props_json, client_ts, created_at) '
    'VALUES (?, ?, ?, ?, ?, ?, ?)'
)

_purge_marker = 0.0


def ensure_rf_telemetry_table(data_source) -> None:
    """确保表与索引存在（生产由迁移 v452 创建，测试/自愈可复用）。"""
    data_source.execute(RF_TELEMETRY_DDL)
    for ddl in RF_TELEMETRY_INDEX_DDL:
        data_source.execute(ddl)
    try:
        data_source.commit()
    except Exception:  # intentionally-ignored: 部分适配器由 execute 自动提交
        pass


def sanitize_props(props: Any) -> Dict[str, Any]:
    """剔除敏感键，只保留 ≤64 字符的字符串/数字/布尔。"""
    if not isinstance(props, dict):
        return {}
    out: Dict[str, Any] = {}
    for key, value in props.items():
        if not isinstance(key, str) or key in RESERVED_KEYS:
            continue
        if _SENSITIVE_KEY.search(key):
            continue
        if isinstance(value, bool):
            out[key] = value
        elif isinstance(value, (int, float)):
            out[key] = value
        elif isinstance(value, str):
            out[key] = value[:RF_TELEMETRY_PROP_MAX_LEN]
    return out


def normalize_event(event: Any) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[str, str]]]:
    """校验并规范化单条事件。

    @returns (row, problem)；problem 为 (field, message)。
    """
    if not isinstance(event, dict):
        return None, ('event', '事件必须是对象')
    event_id = event.get('event_id')
    if not isinstance(event_id, str) or not (
            RF_TELEMETRY_EVENT_ID_MIN_LEN <= len(event_id) <= RF_TELEMETRY_EVENT_ID_MAX_LEN):
        return None, ('event_id', 'event_id 缺失或长度非法')
    event_type = event.get('type')
    if event_type not in RF_TELEMETRY_EVENTS:
        return None, ('type', '事件类型不在白名单')
    props = sanitize_props(event)
    try:
        props_json = json.dumps(props, ensure_ascii=False, separators=(',', ':'))
    except (TypeError, ValueError):
        return None, ('props', '属性无法序列化')
    if len(props_json.encode('utf-8')) > RF_TELEMETRY_MAX_PROPS_BYTES:
        return None, ('props', '属性过大')
    client_ts = event.get('ts')
    if isinstance(client_ts, bool) or not isinstance(client_ts, int):
        client_ts = None
    return {
        'event_id': event_id,
        'event_type': event_type,
        'props_json': props_json,
        'client_ts': client_ts,
    }, None


def insert_events(data_source, rows: List[Dict[str, Any]], tenant_id: int,
                  user_id: str, now: Optional[datetime] = None) -> int:
    """批量幂等写入，返回实际新增条数（重复 event_id 计入 duplicates）。"""
    stamp = (now or datetime.utcnow()).strftime('%Y-%m-%d %H:%M:%S')
    user = (user_id or '')[:RF_TELEMETRY_MAX_USER_LEN] or None
    inserted = 0
    for row in rows:
        cursor = data_source.execute(_INSERT_SQL, (
            row['event_id'], int(tenant_id), user,
            row['event_type'], row['props_json'], row['client_ts'], stamp,
        ))
        try:
            if getattr(cursor, 'rowcount', 0) > 0:
                inserted += 1
        except Exception:  # intentionally-ignored: 适配器不暴露 rowcount 时按 0 计
            pass
    return inserted


def purge_expired(data_source, now: Optional[datetime] = None,
                  days: int = RF_TELEMETRY_RETENTION_DAYS) -> int:
    """删除超过保留期的事件，返回删除条数。"""
    cutoff = ((now or datetime.utcnow()) - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    cursor = data_source.execute(
        'DELETE FROM rf_telemetry_events WHERE created_at < ?', (cutoff,))
    try:
        return int(getattr(cursor, 'rowcount', 0) or 0)
    except Exception:  # intentionally-ignored
        return 0


def maybe_purge_expired(data_source, interval_seconds: int = 3600) -> int:
    """机会式清理（每小时最多一次），绝不阻塞主请求。"""
    global _purge_marker
    current = time.time()
    if current - _purge_marker < interval_seconds:
        return 0
    _purge_marker = current
    try:
        return purge_expired(data_source)
    except Exception as exc:  # intentionally-ignored: 清理失败不影响埋点写入
        logger.warning('[rf-telemetry] 过期清理失败: %s', exc)
        return 0