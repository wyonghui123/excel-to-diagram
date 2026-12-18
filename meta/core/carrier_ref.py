# -*- coding: utf-8 -*-
"""承运商引用解析 / 快速写入 helper（唯一实现，SSOT S1/S3）。

为什么放在 core 而不是 services：
  · `TransportMasterdataService`（meta/services/transport_*.py，D03/L4）对外
    暴露唯一服务入口并委托本模块实现；
  · 财务域 `freight_order_service`（D08/L4）按分层基线禁止 D08→D03 静态 import，
    只能经 L0 core helper 复用同一实现，避免第二套承运商匹配 SQL。

口径：
  · 承运商主键 = carriers.id；party_id 仅作关联；carrier_name 仅快照/兼容读；
  · 解析优先级 carrier_id → party_id → carrier_name（唯一 active 命中）；
  · 表缺失 / 查询异常 fail-open（返回 None / 未命中），兼容旧库与精简夹具。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from meta.core.tenant_sql_guard import tenant_scoped_query

CARRIER_TABLE = 'carriers'
CARRIER_SELECT = (
    'SELECT id, code, name, party_id, status, time_zone, network_ref '
    'FROM %s' % CARRIER_TABLE
)


def _blank(value: Any) -> bool:
    return value is None or str(value).strip() == ''


def _query(ds: Any, sql: str, params: list) -> list:
    if ds is None:
        return []
    try:
        return list(tenant_scoped_query(ds, sql, params) or [])
    except Exception:  # noqa: BLE001 - 表缺失/夹具精简 fail-open
        return []


def _as_carrier(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        'id': row.get('id'),
        'code': row.get('code'),
        'name': row.get('name'),
        'party_id': row.get('party_id'),
        'status': row.get('status'),
        'time_zone': row.get('time_zone'),
        'network_ref': row.get('network_ref'),
    }


def resolve_carrier(ds: Any, *, carrier_id: Any = None, party_id: Any = None,
                    carrier_name: Any = None,
                    require_active: bool = True) -> Optional[Dict[str, Any]]:
    """按优先级解析唯一承运商；未命中 / 表缺失返回 None。"""
    if not _blank(carrier_id):
        sql = CARRIER_SELECT + ' WHERE id = ?'
        params: list = [carrier_id]
        if require_active:
            sql += " AND status = 'active'"
        rows = _query(ds, sql + ' LIMIT 1', params)
        return _as_carrier(rows[0]) if rows else None
    if not _blank(party_id):
        sql = CARRIER_SELECT + ' WHERE party_id = ?'
        params = [party_id]
        if require_active:
            sql += " AND status = 'active'"
        rows = _query(ds, sql + ' LIMIT 2', params)
        return _as_carrier(rows[0]) if rows else None
    if not _blank(carrier_name):
        name = str(carrier_name).strip()
        sql = CARRIER_SELECT + " WHERE name = ? AND status = 'active' LIMIT 2"
        rows = _query(ds, sql, [name])
        if len(rows) != 1:
            return None
        return _as_carrier(rows[0])
    return None


def resolve_carrier_fields(ds: Any, *, carrier_id: Any = None,
                           party_id: Any = None, carrier_name: Any = None,
                           require_active: bool = False) -> Dict[str, Any]:
    """解析并生成承运商三字段快照 {carrier_id, carrier_name, carrier_party_id}。"""
    normalized_name = None
    if not _blank(carrier_name):
        normalized_name = str(carrier_name).strip()

    matched: Optional[Dict[str, Any]] = None
    if not _blank(carrier_id):
        matched = resolve_carrier(
            ds, carrier_id=carrier_id, require_active=require_active)
    elif not _blank(party_id):
        matched = resolve_carrier(
            ds, party_id=party_id, require_active=require_active)
    elif normalized_name:
        matched = resolve_carrier(
            ds, carrier_name=normalized_name, require_active=True)

    if matched is not None:
        return {
            'carrier_id': matched.get('id'),
            'carrier_name': matched.get('name') or normalized_name,
            'carrier_party_id': matched.get('party_id'),
        }

    has_input = not (_blank(carrier_id) and _blank(party_id)
                     and not normalized_name)
    if require_active and has_input:
        raise ValueError(
            '未匹配到有效承运商（carrier_id=%r, party_id=%r, carrier_name=%r）'
            % (carrier_id, party_id, normalized_name))
    return {
        'carrier_id': None,
        'carrier_name': normalized_name,
        'carrier_party_id': None,
    }


def validate_rate_carrier_party_consistency(
        ds: Any, rate_table_party_id: Any, carrier_id: Any) -> None:
    """rate_tables.party_id 与运价键 carrier_id 的一致性校验。

    · party 为空（内部通用协议）或 party 不是承运商 → 放行；
    · 一致 → 放行；不一致 → ValueError（由运价服务转业务错误码）。
    """
    if _blank(rate_table_party_id):
        return
    rows = _query(
        ds,
        CARRIER_SELECT + ' WHERE party_id = ? LIMIT 1',
        [rate_table_party_id])
    if not rows:
        return
    expected = rows[0].get('id')
    if _blank(carrier_id) or str(carrier_id) != str(expected):
        raise ValueError(
            '运价协议 party_id=%s 归属承运商 id=%s，与运价键 carrier_id=%s 不一致'
            % (rate_table_party_id, expected, carrier_id))
