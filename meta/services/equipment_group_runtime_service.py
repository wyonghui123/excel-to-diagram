# -*- coding: utf-8 -*-
"""设备组运行时归约（设备集成层 P2 §5.4）。

口径（read-time 派生，不落聚合表，`formula_version='p2_group'`）：

  · 组树：`resource_groups.parent_group_id` + `resource_group_members`；
    `membership_mode='children'` 走子组、其余走成员资源；`visited` 防环，
    深度上限 8（超限 `GROUP_HIERARCHY_CYCLE`）；
  · 设备映射：`members.resource_id → equipment.resource_id`（唯一索引），
    只统计在役（`INSTALLED / IN_SERVICE`）设备；
  · 区间并集：窗口内 `unplanned` 停机裁剪到 `[start, end]` 后合并重叠，
    重叠只算一次（两条设备同时停 30min ⇒ 组停 30min）；
  · `mttr / mtbf` 的事件数取合并后区间数；0 事件 → `null`；
  · `observed_minutes = (end - start)/60`（7×24 口径，无班次日历）。
"""

from __future__ import annotations
from meta.core.metadata_resolver import MetadataResolver

import logging
from collections import deque
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

FORMULA_VERSION = 'p2_group'
MAX_DEPTH = 8
ACTIVE_LIFECYCLE = ('INSTALLED', 'IN_SERVICE')
UNPLANNED = 'unplanned'

GROUP_TABLE = MetadataResolver.table_name('resource_group', 'resource_groups')
MEMBER_TABLE = MetadataResolver.table_name('resource_group_member', 'resource_group_members')
EQUIPMENT_TABLE = MetadataResolver.table_name('equipment', 'equipment')
DOWNTIME_TABLE = MetadataResolver.table_name('equipment_downtime', 'equipment_downtimes')

_TIME_FORMATS = ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d')


class GroupRuntimeError(ValueError):
    """组归约业务错误（机器可读 code + HTTP 状态）。"""

    def __init__(self, code: str, message: str, status: int = 404,
                 details: Optional[Dict[str, Any]] = None):
        self.code = code
        self.status = status
        self.details = details or {}
        super().__init__('{0}: {1}'.format(code, message))


def _parse_dt(value: Any) -> Optional[datetime]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace('T', ' ')
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _merge(intervals: List[Tuple[datetime, datetime]]) -> List[Tuple[datetime, datetime]]:
    """按起点排序并合并重叠/相邻区间。"""
    merged: List[Tuple[datetime, datetime]] = []
    for start, end in sorted(intervals, key=lambda item: item[0]):
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def union_minutes(intervals: List[Tuple[datetime, datetime]]) -> float:
    """区间并集分钟数（重叠只算一次）。"""
    return sum((end - start).total_seconds() / 60.0
               for start, end in _merge(intervals))


class EquipmentGroupRuntimeService:
    """资源组（产线/工作中心）可用率归约。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    # ------------------------------------------------------------------ 组树
    def _group(self, group_id: Any) -> Optional[Dict[str, Any]]:
        return self._fetch(GROUP_TABLE, id=group_id)

    def _children(self, group_id: Any) -> List[Dict[str, Any]]:
        return self.ds.query(
            'SELECT id FROM {0} WHERE parent_group_id = ? AND is_active = 1 '
            'ORDER BY id'.format(GROUP_TABLE), [group_id])

    def _equipment_of_group(self, group_id: Any) -> List[Any]:
        rows = self.ds.query(
            'SELECT e.id AS id FROM {members} m '
            'JOIN {equipment} e ON e.resource_id = m.resource_id '
            'WHERE m.group_id = ? AND e.lifecycle_status IN (?, ?) '
            'ORDER BY e.id'.format(members=MEMBER_TABLE,
                                   equipment=EQUIPMENT_TABLE),
            [group_id, ACTIVE_LIFECYCLE[0], ACTIVE_LIFECYCLE[1]])
        return [row['id'] for row in rows]

    def descendants(self, group_id: Any) -> List[int]:
        """组下全部在役设备 id（去重、保序；含子组成员）。"""
        root = self._group(group_id)
        if not root:
            raise GroupRuntimeError(
                'RESOURCE_GROUP_NOT_FOUND',
                '资源组不存在：{0}'.format(group_id), status=404)

        visited = set()
        equipment_ids: List[int] = []
        queue = deque([(group_id, 0)])
        while queue:
            current, depth = queue.popleft()
            if current in visited:
                continue
            if depth > MAX_DEPTH:
                raise GroupRuntimeError(
                    'GROUP_HIERARCHY_CYCLE',
                    '资源组层级超过 {0} 层（疑似成环）：{1}'.format(
                        MAX_DEPTH, group_id),
                    status=422, details={'path_depth': depth})
            visited.add(current)
            group = self._group(current)
            if not group:
                continue
            mode = str(group.get('membership_mode') or 'members').lower()
            if mode == 'children':
                for child in self._children(current):
                    if child['id'] in visited:
                        raise GroupRuntimeError(
                            'GROUP_HIERARCHY_CYCLE',
                            '资源组层级成环：{0} → {1}'.format(
                                current, child['id']),
                            status=422)
                    queue.append((child['id'], depth + 1))
            else:
                for equipment_id in self._equipment_of_group(current):
                    if equipment_id not in equipment_ids:
                        equipment_ids.append(equipment_id)
        return equipment_ids

    # ------------------------------------------------------------------ KPI
    def kpi(self, group_id: Any, start: Any, end: Any) -> Dict[str, Any]:
        window_from = _parse_dt(start)
        window_to = _parse_dt(end)
        if window_from is None or window_to is None:
            raise GroupRuntimeError(
                'INVALID_ARGUMENT', 'from / to 必填且格式为 YYYY-MM-DD[ HH:MM:SS]',
                status=422)
        if window_to <= window_from:
            raise GroupRuntimeError(
                'INVALID_ARGUMENT', 'to 必须晚于 from', status=422)

        root = self._group(group_id)
        if not root:
            raise GroupRuntimeError(
                'RESOURCE_GROUP_NOT_FOUND',
                '资源组不存在：{0}'.format(group_id), status=404)

        equipment_ids = self.descendants(group_id)
        observed = (window_to - window_from).total_seconds() / 60.0
        intervals = self._intervals(equipment_ids, window_from, window_to)
        merged = _merge(intervals)
        unplanned = union_minutes(intervals)
        events = len(merged)

        mttr = round(unplanned / events, 2) if events else None
        mtbf = round((observed - unplanned) / events, 2) if events else None
        availability = None
        if observed > 0:
            availability = round((observed - unplanned) / observed * 100, 2)

        return {
            'group_id': group_id,
            'group_name': root.get('name'),
            'from': window_from.strftime('%Y-%m-%d %H:%M:%S'),
            'to': window_to.strftime('%Y-%m-%d %H:%M:%S'),
            'equipment_count': len(equipment_ids),
            'observed_minutes': round(observed, 2),
            'unplanned_minutes': round(unplanned, 2),
            'unplanned_events': events,
            'mttr_minutes': mttr,
            'mtbf_minutes': mtbf,
            'unplanned_availability_pct': availability,
            'bottleneck': self._bottleneck(group_id, window_from, window_to),
            'formula_version': FORMULA_VERSION,
        }

    def _intervals(self, equipment_ids: List[Any], window_from: datetime,
                   window_to: datetime) -> List[Tuple[datetime, datetime]]:
        if not equipment_ids:
            return []
        placeholders = ','.join('?' for _ in equipment_ids)
        sql = (
            'SELECT equipment_id, start_at, end_at FROM {table} '
            'WHERE equipment_id IN ({ids}) AND downtime_type = ? '
            '  AND start_at < ? AND (end_at IS NULL OR end_at > ?)'
        ).format(table=DOWNTIME_TABLE, ids=placeholders)
        params = list(equipment_ids) + [
            UNPLANNED,
            window_to.strftime('%Y-%m-%d %H:%M:%S'),
            window_from.strftime('%Y-%m-%d %H:%M:%S'),
        ]
        intervals: List[Tuple[datetime, datetime]] = []
        now = datetime.now().replace(microsecond=0)
        for row in self.ds.query(sql, params):
            left = _parse_dt(row.get('start_at'))
            right = _parse_dt(row.get('end_at')) or min(now, window_to)
            if left is None:
                continue
            left = max(left, window_from)
            right = min(right, window_to)
            if right > left:
                intervals.append((left, right))
        return intervals

    def _bottleneck(self, group_id: Any, window_from: datetime,
                    window_to: datetime) -> Optional[Dict[str, Any]]:
        """按子组 / 直属设备分别算并集，取最大者（不看 is_bottleneck）。"""
        candidates: List[Dict[str, Any]] = []
        for child in self._children(group_id):
            ids = self._safe_descendants(child['id'])
            minutes = union_minutes(self._intervals(ids, window_from, window_to))
            if minutes > 0:
                group = self._group(child['id']) or {}
                candidates.append({'type': 'group', 'id': child['id'],
                                   'name': group.get('name'),
                                   'unplanned_minutes': round(minutes, 2)})
        for equipment_id in self._equipment_of_group(group_id):
            minutes = union_minutes(
                self._intervals([equipment_id], window_from, window_to))
            if minutes > 0:
                equipment = self._fetch(EQUIPMENT_TABLE, id=equipment_id) or {}
                candidates.append({'type': 'equipment', 'id': equipment_id,
                                   'name': equipment.get('name'),
                                   'unplanned_minutes': round(minutes, 2)})
        if not candidates:
            return None
        return max(candidates, key=lambda item: item['unplanned_minutes'])

    def _safe_descendants(self, group_id: Any) -> List[Any]:
        try:
            return self.descendants(group_id)
        except GroupRuntimeError:
            logger.warning('瓶颈计算跳过错层级资源组 %s', group_id)
            return []

    # ------------------------------------------------------------------ 查询
    def _fetch(self, table: str, **filters) -> Optional[Dict[str, Any]]:
        keys = list(filters)
        sql = 'SELECT * FROM {0} WHERE {1}'.format(
            table, ' AND '.join('{0} = ?'.format(k) for k in keys))
        cursor = self.ds.execute(sql, [filters[k] for k in keys])
        row = cursor.fetchone()
        if not row:
            return None
        return dict(zip([item[0] for item in cursor.description], row))