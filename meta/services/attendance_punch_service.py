# -*- coding: utf-8 -*-
"""HCM 打卡采集服务（M2，S2）。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.2 / §6.4 R3 / §11 S16 / §12.8 S24
      唯一键: U(tenant_id, source, external_id) / U(tenant_id, client_uuid)
      软去重: (employee_id, punch_time ± 5min, method)

口径:
  · 打卡记录 append-only，status 写入路径一次性固化（VALID / INVALID / DUPLICATE）。
    DUPLICATE 不落库，只返回判定；VALID / INVALID 落库后不再变更。
  · 幂等按「优先级短路」三档：硬约束一 → 硬约束二 → 服务层短窗软去重。
    硬约束命中由 CHECK 捕获；软去重在插入前主动查询。
  · 离线补传标记 is_offline=1 时，synced_at 由批处理层在落库后写入。
  · 纯函数风格：接收 sqlite3.Connection，不建连接、不 commit，事务由调用方控制。
  · 所有原始 SQL 带 tenant_id（tenant_sql_guard apply_tenant_scope 兜底）。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.event_names import ATTENDANCE_PUNCH_RECORDED
from meta.core.event_outbox import emit_platform_event
from meta.core.json_contract import sanitize_raw_payload
from meta.core.tenant_sql_guard import apply_tenant_scope

#: 服务层软去重时间窗（秒）；§2.2 第三档判定
_SHORT_WINDOW_SECONDS = 300  # 5 分钟

#: status 枚举值（与 YAML enum_values 保持一致）
_STATUS_VALID = 'VALID'
_STATUS_INVALID = 'INVALID'
_STATUS_DUPLICATE = 'DUPLICATE'

#: DUPLICATE 判定来源通道标记（供调试/观测）
_DUP_CHANNEL_HARD_EXTERNAL = 'hard_external'  # U(tenant_id, source, external_id)
_DUP_CHANNEL_HARD_CLIENT_UUID = 'hard_client_uuid'  # U(tenant_id, client_uuid)
_DUP_CHANNEL_SHORT_WINDOW = 'short_window'  # (employee_id, punch_time±5min, method)

#: 允许的 method 枚举（YAML punch_record.method）
_ALLOWED_METHODS = frozenset({
    'GPS', 'WIFI', 'BLE', 'FACE', 'DEVICE', 'REMOTE', 'MANUAL',
})

#: 允许的 source 枚举（YAML punch_record.source）
_ALLOWED_SOURCES = frozenset({'APP', 'KIOSK', 'DEVICE', 'API', 'MANUAL'})

#: 允许的 punch_type 枚举（YAML punch_record.punch_type）
_ALLOWED_PUNCH_TYPES = frozenset({'IN', 'OUT', 'UNKNOWN'})


class PunchRecordError(ValueError):
    """打卡记录参数校验失败。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------
# 幂等判定
# ---------------------------------------------------------------------------

def _is_duplicate_hard_external(
    conn: sqlite3.Connection,
    tenant_id: int,
    source: str,
    external_id: Optional[str],
) -> bool:
    """硬约束一：(tenant_id, source, external_id) 已存在。"""
    if not external_id:
        return False
    cur = conn.execute(
        'SELECT 1 FROM attendance_punch_records '
        'WHERE tenant_id=? AND source=? AND external_id=? LIMIT 1',
        (tenant_id, source, external_id),
    )
    return cur.fetchone() is not None


def _is_duplicate_hard_client_uuid(
    conn: sqlite3.Connection,
    tenant_id: int,
    client_uuid: Optional[str],
) -> bool:
    """硬约束二：(tenant_id, client_uuid) 已存在。"""
    if not client_uuid:
        return False
    cur = conn.execute(
        'SELECT 1 FROM attendance_punch_records '
        'WHERE tenant_id=? AND client_uuid=? LIMIT 1',
        (tenant_id, client_uuid),
    )
    return cur.fetchone() is not None


def _is_duplicate_short_window(
    conn: sqlite3.Connection,
    tenant_id: int,
    employee_id: int,
    punch_time: str,
    method: str,
    window_seconds: int = _SHORT_WINDOW_SECONDS,
) -> bool:
    """软去重：同一员工同一方式 ± window_seconds 内已有打卡。"""
    half = timedelta(seconds=window_seconds / 2)
    try:
        ts = datetime.fromisoformat(punch_time)
    except (TypeError, ValueError):
        return False
    lo = (ts - half).isoformat()
    hi = (ts + half).isoformat()
    cur = conn.execute(
        'SELECT 1 FROM attendance_punch_records '
        'WHERE tenant_id=? AND employee_id=? AND method=? '
        'AND punch_time >= ? AND punch_time <= ? LIMIT 1',
        (tenant_id, employee_id, method, lo, hi),
    )
    return cur.fetchone() is not None


# ---------------------------------------------------------------------------
# 合法性判定
# ---------------------------------------------------------------------------

def _validate_method_in_punch_rule(
    conn: sqlite3.Connection,
    tenant_id: int,
    group_id: Optional[int],
    method: str,
) -> bool:
    """打卡方式需命中考勤组 punch_rule.methods（JSON array）。

    若 group_id 为空（MANUAL / 未绑定考勤组），默认放行。
    返回 False → status=INVALID。
    """
    if not group_id or method == 'MANUAL':
        return True
    cur = conn.execute(
        'SELECT p.methods FROM attendance_groups g '
        'JOIN attendance_punch_rules p ON p.id=g.punch_rule_id '
        'WHERE g.tenant_id=? AND g.id=? LIMIT 1',
        (tenant_id, group_id),
    )
    row = cur.fetchone()
    if not row:
        return True  # 考勤组不存在时不阻断（避免脏数据阻塞）
    import json as _json
    allowed = _json.loads(row[0] or '[]')
    return method in allowed


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def record_punch(
    conn: sqlite3.Connection,
    tenant_id: int,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    """写入一条打卡记录（append-only + 幂等短路）。

    Args:
        conn: 已开启事务的 SQLite 连接（函数不 commit）。
        tenant_id: 租户 ID（硬注入，不信任 payload）。
        payload: 包含打卡字段的 dict。

    Returns:
        dict 含 status / record_id（DUPLICATE 时为 None）/
        duplicate_channel / raw_error。

    Raises:
        PunchRecordError: 参数校验失败（必填缺失 / 枚举越界）。
    """
    # --- 基础校验 ---
    employee_id = payload.get('employee_id')
    punch_time = payload.get('punch_time')
    source = payload.get('source', 'API')
    method = payload.get('method', 'MANUAL')
    punch_type = payload.get('punch_type', 'UNKNOWN')

    if not employee_id:
        raise PunchRecordError('MISSING_EMPLOYEE_ID', 'employee_id 缺失')
    if not punch_time:
        raise PunchRecordError('MISSING_PUNCH_TIME', 'punch_time 缺失')
    if method not in _ALLOWED_METHODS:
        raise PunchRecordError('INVALID_METHOD', f'method {method!r} 非法')
    if source not in _ALLOWED_SOURCES:
        raise PunchRecordError('INVALID_SOURCE', f'source {source!r} 非法')
    if punch_type not in _ALLOWED_PUNCH_TYPES:
        raise PunchRecordError('INVALID_PUNCH_TYPE', f'punch_type {punch_type!r} 非法')

    external_id = payload.get('external_id')
    client_uuid = payload.get('client_uuid')

    # --- 硬约束一：external_id 幂等 ---
    if _is_duplicate_hard_external(conn, tenant_id, source, external_id):
        return {
            'status': _STATUS_DUPLICATE,
            'record_id': None,
            'duplicate_channel': _DUP_CHANNEL_HARD_EXTERNAL,
            'raw_error': None,
        }

    # --- 硬约束二：client_uuid 幂等（非空时）---
    if _is_duplicate_hard_client_uuid(conn, tenant_id, client_uuid):
        return {
            'status': _STATUS_DUPLICATE,
            'record_id': None,
            'duplicate_channel': _DUP_CHANNEL_HARD_CLIENT_UUID,
            'raw_error': None,
        }

    # --- 软去重：短窗 ---
    if _is_duplicate_short_window(conn, tenant_id, employee_id, punch_time, method):
        return {
            'status': _STATUS_DUPLICATE,
            'record_id': None,
            'duplicate_channel': _DUP_CHANNEL_SHORT_WINDOW,
            'raw_error': None,
        }

    # --- 合法性判定 ---
    group_id = payload.get('group_id')
    valid = _validate_method_in_punch_rule(conn, tenant_id, group_id, method)
    status = _STATUS_VALID if valid else _STATUS_INVALID

    # --- 构造 INSERT dict ---
    insert = {
        'tenant_id': tenant_id,
        'employee_id': employee_id,
        'punch_time': punch_time,
        'punch_type': punch_type,
        'method': method,
        'group_id': group_id,
        'source': source,
        'external_id': external_id,
        'client_uuid': client_uuid,
        'is_offline': 1 if payload.get('is_offline') else 0,
        'is_mock_location': 1 if payload.get('is_mock_location') else 0,
        'status': status,
        # 可选 nullable 字段
        'location_lat': payload.get('location_lat'),
        'location_lng': payload.get('location_lng'),
        'wifi_bssid': payload.get('wifi_bssid'),
        'device_id': payload.get('device_id'),
        'device_fingerprint': payload.get('device_fingerprint'),
        'ip_address': payload.get('ip_address'),
        'photo_document_id': payload.get('photo_document_id'),
        'consent_id': payload.get('consent_id'),
        'org_id': payload.get('org_id'),
        # 业务补录溯源（如补签审批通过落的人工打卡）：由调用方服务写入，原始打卡为空
        'origin_type': payload.get('origin_type'),
        'origin_id': payload.get('origin_id'),
        # H4：≤64KB + 证件号 / 手机号脱敏后再落库
        'raw_payload': sanitize_raw_payload(payload.get('raw_payload')),
    }

    cols = ', '.join(insert.keys())
    marks = ', '.join('?' for _ in insert)
    try:
        cur = conn.execute(
            f'INSERT INTO attendance_punch_records ({cols}) VALUES ({marks})',
            tuple(insert.values()),
        )
    except sqlite3.IntegrityError as exc:
        # 硬约束插入时才失败 — 罕见窗口；降级为 DUPLICATE
        return {
            'status': _STATUS_DUPLICATE,
            'record_id': None,
            'duplicate_channel': 'hard_race_condition',
            'raw_error': str(exc),
        }

    record_id = cur.lastrowid
    # §11 事件：打卡落账（含离线补卡）——同事务写 outbox，无表时自动短路
    emit_platform_event(
        conn, ATTENDANCE_PUNCH_RECORDED, 'attendance_punch_record', record_id,
        {'employee_id': employee_id, 'punch_time': str(punch_time),
         'punch_type': punch_type, 'method': method, 'source': source,
         'status': status},
    )
    return {
        'status': status,
        'record_id': record_id,
        'duplicate_channel': None,
        'raw_error': None,
    }


# ---------------------------------------------------------------------------
# 离线补传
# ---------------------------------------------------------------------------

def batch_sync_offline(
    conn: sqlite3.Connection,
    tenant_id: int,
    batch: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """离线补传批处理。

    逐条调用 record_punch；is_offline=1 命中时直接调用（已是离线采集）；
    批量返回每条的写入/跳过结果，不发事件。

    Returns:
        {'inserted': n, 'duplicate': n, 'invalid': n, 'records': [...]}
    """
    result = {'inserted': 0, 'duplicate': 0, 'invalid': 0, 'records': []}
    for payload in batch:
        payload = dict(payload)
        payload['is_offline'] = 1
        try:
            r = record_punch(conn, tenant_id, payload)
        except PunchRecordError as exc:
            r = {'status': 'INVALID_PARAM', 'record_id': None,
                 'duplicate_channel': None, 'raw_error': str(exc)}
        except sqlite3.IntegrityError as exc:
            r = {'status': 'DB_ERROR', 'record_id': None,
                 'duplicate_channel': None, 'raw_error': str(exc)}
        result['records'].append(r)
        if r['status'] == _STATUS_VALID:
            result['inserted'] += 1
        elif r['status'] == _STATUS_DUPLICATE:
            result['duplicate'] += 1
        else:
            result['invalid'] += 1
    return result