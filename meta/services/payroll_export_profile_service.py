# -*- coding: utf-8 -*-
"""HCM 薪资导出方案服务（B1-T5）。

依据:
  docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.5（导出方案）/ §3（payroll_export_profile_service）

职责:
  · validate_mapping：列映射结构校验 + 源字段白名单（由报文 DTO 键集合派生，不另写清单）
  · render_payload：按方案把报文 DTO 渲染成「目标列 → 值」，数量 / 金额按方案小数位舍入
  · load_profile / get_profile：按 (tenant_id, id) 读取方案

约定:
  · 白名单唯一来源 = attendance_payroll_export_service.LINE_DTO_KEYS，新增明细字段只改那一处。
  · 舍入只发生在渲染层（ROUND_HALF_UP），不回写明细、不改变报文 DTO 原值。
  · 本服务不做币种换算，也不做计税 / 社保计算。
"""
from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Mapping, Optional, Sequence

from meta.services.attendance_payroll_export_service import LINE_DTO_KEYS

_TABLE = 'payroll_export_profiles'

STATUS_ACTIVE = 'active'

#: 列映射必含源字段：员工标识 / 工资项 + 数量或金额之一
REQUIRED_SOURCE_FIELDS = ('employee_no', 'item_code')
REQUIRED_MEASURE_FIELDS = ('quantity', 'amount')

CODE_MAPPING_INVALID = 'PAYROLL_EXPORT_MAPPING_INVALID'
CODE_FIELD_UNKNOWN = 'PAYROLL_EXPORT_MAPPING_FIELD_UNKNOWN'
CODE_FIELD_REQUIRED = 'PAYROLL_EXPORT_MAPPING_REQUIRED'


def allowed_source_fields() -> frozenset:
    """报文明细可用源字段（= DTO 键集合，单一事实源）。"""
    return frozenset(LINE_DTO_KEYS)


# ----------------------------------------------------------------------
# 映射解析 / 校验
# ----------------------------------------------------------------------
def parse_mapping(mapping: Any) -> List[Dict[str, str]]:
    """把列映射（JSON 文本 / dict / list）解析为 [{target_column, source_field}]。"""
    data = mapping
    if isinstance(data, (bytes, bytearray)):
        data = data.decode('utf-8')
    if isinstance(data, str):
        text = data.strip()
        if not text:
            raise ValueError('%s: 列映射不能为空' % CODE_MAPPING_INVALID)
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ValueError('%s: 列映射不是合法 JSON（%s）'
                             % (CODE_MAPPING_INVALID, exc))
    if isinstance(data, Mapping):
        data = data.get('columns')
    if not isinstance(data, Sequence) or isinstance(data, (str, bytes, bytearray)):
        raise ValueError('%s: 列映射必须是数组' % CODE_MAPPING_INVALID)

    entries: List[Dict[str, str]] = []
    for raw in data:
        if not isinstance(raw, Mapping):
            raise ValueError('%s: 映射项必须是对象' % CODE_MAPPING_INVALID)
        target = str(raw.get('target_column') or '').strip()
        source = str(raw.get('source_field') or '').strip()
        if not target or not source:
            raise ValueError('%s: 映射项缺 target_column / source_field'
                             % CODE_MAPPING_INVALID)
        entries.append({'target_column': target, 'source_field': source})
    if not entries:
        raise ValueError('%s: 列映射至少 1 项' % CODE_MAPPING_INVALID)
    return entries


def validate_mapping(mapping: Any) -> List[Dict[str, str]]:
    """校验列映射：结构合法 + 源字段 ∈ DTO 键集合 + 必含字段 + 目标列不重复。"""
    entries = parse_mapping(mapping)
    allowed = allowed_source_fields()

    unknown = sorted({e['source_field'] for e in entries} - allowed)
    if unknown:
        raise ValueError('%s: 源字段不在报文 DTO 内: %s'
                         % (CODE_FIELD_UNKNOWN, ', '.join(unknown)))

    targets = [e['target_column'] for e in entries]
    duplicated = sorted({t for t in targets if targets.count(t) > 1})
    if duplicated:
        raise ValueError('%s: 目标列重复: %s'
                         % (CODE_MAPPING_INVALID, ', '.join(duplicated)))

    sources = {e['source_field'] for e in entries}
    missing = [name for name in REQUIRED_SOURCE_FIELDS if name not in sources]
    if missing:
        raise ValueError('%s: 缺必含源字段: %s'
                         % (CODE_FIELD_REQUIRED, ', '.join(missing)))
    if not (sources & set(REQUIRED_MEASURE_FIELDS)):
        raise ValueError('%s: 缺数量或金额字段（quantity / amount 至少一个）'
                         % (CODE_FIELD_REQUIRED))
    return entries


# ----------------------------------------------------------------------
# 方案读取
# ----------------------------------------------------------------------
def _rows(conn, sql: str, params: Any) -> List[Dict[str, Any]]:
    cursor = conn.execute(sql, params)
    names = [item[0] for item in (cursor.description or [])]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def get_profile(conn, tenant_id: int, profile_id: Any) -> Optional[Dict[str, Any]]:
    rows = _rows(conn, 'SELECT * FROM %s WHERE id = ? AND tenant_id = ?' % _TABLE,
                 (profile_id, tenant_id))
    return rows[0] if rows else None


def load_profile(conn, tenant_id: int, profile_id: Any) -> Dict[str, Any]:
    """读取启用中的方案并校验映射；不存在 / 停用 → PAYROLL_EXPORT_PROFILE_NOT_FOUND。"""
    profile = get_profile(conn, tenant_id, profile_id)
    if profile is None or str(profile.get('status') or '').lower() != STATUS_ACTIVE:
        raise ValueError('PAYROLL_EXPORT_PROFILE_NOT_FOUND: 导出方案 %s 不可用'
                         % profile_id)
    profile = dict(profile)
    profile['_mapping'] = validate_mapping(profile.get('column_mapping_json'))
    return profile


# ----------------------------------------------------------------------
# 渲染
# ----------------------------------------------------------------------
def _round(value: Any, places: Any) -> Any:
    if value is None:
        return None
    try:
        digits = int(places)
    except (TypeError, ValueError):
        digits = 0
    quantum = Decimal(1).scaleb(-digits)
    return float(Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP))


def render_payload(payload: Mapping[str, Any], profile: Mapping[str, Any]) -> Dict[str, Any]:
    """按方案渲染报文：返回 {'header': 原样, 'lines': [{目标列: 值}]}。

    · quantity / amount 按方案小数位 ROUND_HALF_UP 舍入，其余字段原样搬运；
    · 映射引用的源字段在明细中缺失时填 None（不抛错，保留列结构）。
    """
    entries = profile.get('_mapping') or validate_mapping(profile.get('column_mapping_json'))
    quantity_places = profile.get('quantity_decimal_places', 4)
    amount_places = profile.get('amount_decimal_places', 2)

    rendered: List[Dict[str, Any]] = []
    for line in payload.get('lines') or []:
        row: Dict[str, Any] = {}
        for entry in entries:
            source = entry['source_field']
            value = line.get(source)
            if source == 'quantity':
                value = _round(value, quantity_places)
            elif source == 'amount':
                value = _round(value, amount_places)
            row[entry['target_column']] = value
        rendered.append(row)

    return {'header': dict(payload.get('header') or {}), 'lines': rendered}


__all__ = [
    'CODE_FIELD_REQUIRED', 'CODE_FIELD_UNKNOWN', 'CODE_MAPPING_INVALID',
    'REQUIRED_MEASURE_FIELDS', 'REQUIRED_SOURCE_FIELDS',
    'allowed_source_fields', 'get_profile', 'load_profile', 'parse_mapping',
    'render_payload', 'validate_mapping',
]