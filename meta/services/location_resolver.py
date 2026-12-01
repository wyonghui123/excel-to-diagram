# -*- coding: utf-8 -*-
"""位置解析（L2 主数据 · 只读）。

依据: docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md §FR-009

口径:
  · 输入一个位置（可用 id 或 code 定位），沿 ``locations.parent_id`` 向上补齐祖先，
    按 ``location_type`` 落到统一结构：site / warehouse / zone / bin 四层归属。
  · ``work_area_id`` 由 ``work_area_locations`` 反查（库位/区域可挂多个作业区，取最小 id）。
  · ``resource_group_id`` 由 ``work_area_resource_groups`` 反查（可空）。
  · 只读：不改表、不新增 location_type、不建平行表。
  · 该结构与具体场景（工厂内仓储 / 仓库内加工 / 配送交付）无关，三类交叉场景返回同一结构。
"""
from typing import Any, Dict, Optional

from meta.core.coercion import is_blank

#: 统一返回结构的键（顺序固定，便于前后端对齐）
RESOLVED_KEYS = ('site_id', 'warehouse_id', 'zone_id', 'bin_id',
                 'work_area_id', 'resource_group_id')

#: location_type -> 结果字段（仅四个结构层参与映射；supplier_site / transit 等不落结构位）
_LOCATION_TYPE_FIELD = {
    'site': 'site_id',
    'warehouse': 'warehouse_id',
    'zone': 'zone_id',
    'bin': 'bin_id',
}

_NODE_SELECT = ('SELECT id, code, parent_id, location_type '
                'FROM locations WHERE %s = ? LIMIT 1')


def _empty_result() -> Dict[str, Any]:
    return {key: None for key in RESOLVED_KEYS}


def _table_exists(ds, name: str) -> bool:
    try:
        if hasattr(ds, 'table_exists'):
            return bool(ds.table_exists(name))
        return bool(ds.query(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
            [name]))
    except Exception:  # noqa: BLE001 - 精简夹具可能无 sqlite_master
        return False


def _first(ds, sql: str, params: list) -> Optional[Dict[str, Any]]:
    rows = ds.query(sql, params)
    return rows[0] if rows else None


def _load_node(ds, value: Any, kind: Optional[str]) -> Optional[Dict[str, Any]]:
    """按 id 或 code 定位位置节点；kind 可显式指定 'id' / 'code'。"""
    if is_blank(value):
        return None
    hint = str(kind or '').strip().lower()
    text = str(value).strip()
    if hint == 'code' or (hint != 'id' and isinstance(value, str)):
        node = _first(ds, _NODE_SELECT % 'code', [text])
        if node or hint == 'code':
            return node
    if hint == 'id' or not isinstance(value, str):
        return _first(ds, _NODE_SELECT % 'id', [int(value)])
    # 字符串且按 code 未命中：再按 id 兜底（纯数字 code 与 id 共存的场景）
    try:
        return _first(ds, _NODE_SELECT % 'id', [int(text)])
    except (TypeError, ValueError):
        return None


def resolve_location(ds, value: Any,
                     kind: Optional[str] = None) -> Dict[str, Any]:
    """把位置解析为统一主数据层级归属（只读）。

    Args:
        ds: DataSource（需支持 ``query``）。
        value: 位置 id 或 code。
        kind: 可选定位提示，'id' 或 'code'；缺省时自动判断（数字/整数按 id）。

    Returns:
        dict: 固定包含 ``RESOLVED_KEYS`` 六个键，未命中的层与派生值为 None。
    """
    result = _empty_result()
    node = _load_node(ds, value, kind)
    if not node:
        return result

    node_id = node.get('id')
    # 沿 parent_id 上溯，按 location_type 填充结构层（防环 + 只填最近一次）
    seen = set()
    current = node
    while current is not None:
        current_id = current.get('id')
        if current_id in seen:
            break
        seen.add(current_id)
        field = _LOCATION_TYPE_FIELD.get(
            str(current.get('location_type') or '').strip().lower())
        if field and result[field] is None:
            result[field] = current_id
        parent_id = current.get('parent_id')
        if is_blank(parent_id):
            break
        current = _first(ds, _NODE_SELECT % 'id', [int(parent_id)])

    # work_area：按节点自身与所在库位反查（work_area_locations 是唯一成员关系写点）
    candidate_ids = [node_id, result.get('bin_id')]
    candidate_ids = [cid for i, cid in enumerate(candidate_ids)
                     if cid is not None and cid not in candidate_ids[:i]]
    if candidate_ids and _table_exists(ds, 'work_area_locations'):
        marks = ', '.join('?' for _ in candidate_ids)
        row = _first(
            ds,
            'SELECT work_area_id FROM work_area_locations '
            'WHERE location_id IN (%s) ORDER BY work_area_id LIMIT 1' % marks,
            candidate_ids)
        if row:
            result['work_area_id'] = row.get('work_area_id')

    # resource_group：由所属作业区映射到工作中心（可空）
    work_area_id = result.get('work_area_id')
    if work_area_id is not None and _table_exists(
            ds, 'work_area_resource_groups'):
        row = _first(
            ds,
            'SELECT resource_group_id FROM work_area_resource_groups '
            'WHERE work_area_id = ? ORDER BY resource_group_id LIMIT 1',
            [work_area_id])
        if row:
            result['resource_group_id'] = row.get('resource_group_id')

    return result