# -*- coding: utf-8 -*-
"""设备运行状态服务（设备运行时 P1）。

职责边界（唯一写入方）：
- ``equipment.operational_status`` 只由本服务写入：报工成功（RUNNING）、停机开/关
  （DOWN/SETUP/MAINTENANCE → 回退）、退役（OFFLINE）、人工修正（IDLE/OFFLINE）。

设计约束（spec-device-runtime-p1 §4）：
1. 状态集合 6 态：RUNNING / IDLE / SETUP / DOWN / MAINTENANCE / OFFLINE。
2. ``resolve()`` 优先级：OFFLINE（生命周期不在册/已退役）> 进行中停机映射态 > IDLE；
   RUNNING 不参与 resolve（P1 无定时器，避免状态抖动）。
3. ``transition()`` 目标 = 现值时跳过（幂等，返回 skipped='same_status'）；
   已退役设备除 OFFLINE 外一律跳过（skipped='equipment_offline'）。
4. 本服务不自行 commit：调用方事务（open/close/report）负责边界。
"""

from __future__ import annotations
from meta.core.metadata_resolver import MetadataResolver

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

EQUIPMENT_TABLE = MetadataResolver.table_name('equipment', 'equipment')
DOWNTIME_TABLE = MetadataResolver.table_name('equipment_downtime', 'equipment_downtimes')

STATUS_VALUES = ('RUNNING', 'IDLE', 'SETUP', 'DOWN', 'MAINTENANCE', 'OFFLINE')

#: 参与「已在册」判定的生命周期（其余一律 OFFLINE）
ONLINE_LIFECYCLES = ('INSTALLED', 'IN_SERVICE')

#: 停机类型 → 运行状态
DOWNTIME_STATUS_MAP = {
    'unplanned': 'DOWN',
    'changeover': 'SETUP',
    'planned': 'MAINTENANCE',
}

RETIRED_LIFECYCLES = ('RETIRED', 'SCRAPPED')


class EquipmentStatusError(ValueError):
    """设备运行状态业务错误（机器可读 code）。"""

    def __init__(self, code: str, message: str,
                 details: Optional[Dict[str, Any]] = None):
        self.code = code
        self.details = details or {}
        super().__init__('{0}: {1}'.format(code, message))


class EquipmentStatusService:
    """运行状态唯一写入方：派生 + 写库。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    # ------------------------------------------------------------------ 读取
    def _get_equipment(self, equipment_id: Any) -> Dict[str, Any]:
        rows = self.ds.find(EQUIPMENT_TABLE, {'id': equipment_id})
        if not rows:
            raise EquipmentStatusError(
                'EQUIPMENT_NOT_FOUND', '设备不存在：{0}'.format(equipment_id))
        return rows[0]

    def open_downtime(self, equipment_id: Any) -> Optional[Dict[str, Any]]:
        """当前进行中的停机记录（最多 1 条）。"""
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE equipment_id = ? AND end_at IS NULL '
            'ORDER BY start_at DESC, id DESC LIMIT 1'.format(DOWNTIME_TABLE),
            [equipment_id],
        )
        return rows[0] if rows else None

    def resolve(self, equipment_id: Any) -> str:
        """按事实派生运行状态（纯读，不写库）。"""
        equipment = self._get_equipment(equipment_id)
        lifecycle = (equipment.get('lifecycle_status') or '').upper()
        if lifecycle not in ONLINE_LIFECYCLES:
            return 'OFFLINE'
        open_row = self.open_downtime(equipment_id)
        if open_row:
            mapped = DOWNTIME_STATUS_MAP.get(open_row.get('downtime_type'))
            if mapped:
                return mapped
        return 'IDLE'

    # ------------------------------------------------------------------ 写入
    def transition(self, equipment_id: Any, to_status: str, *, source: str,
                   source_ref: Optional[str] = None,
                   occurred_at: Optional[str] = None) -> Dict[str, Any]:
        """受控状态写入；同状态跳过，已退役设备除 OFFLINE 外跳过。"""
        target = (to_status or '').upper()
        if target not in STATUS_VALUES:
            raise EquipmentStatusError(
                'EQUIPMENT_STATUS_INVALID',
                '未知运行状态：{0}'.format(to_status),
                {'allowed': list(STATUS_VALUES)},
            )

        equipment = self._get_equipment(equipment_id)
        current = (equipment.get('operational_status') or '').upper() or None
        lifecycle = (equipment.get('lifecycle_status') or '').upper()

        if lifecycle in RETIRED_LIFECYCLES and target != 'OFFLINE':
            logger.info('[equipment_status] 跳过：设备 %s 已退役（%s）',
                        equipment_id, lifecycle)
            return {'equipment_id': equipment_id, 'from_status': current,
                    'to_status': target, 'skipped': 'equipment_offline',
                    'source': source, 'source_ref': source_ref}

        if current == target:
            return {'equipment_id': equipment_id, 'from_status': current,
                    'to_status': target, 'skipped': 'same_status',
                    'source': source, 'source_ref': source_ref}

        self.ds.update(EQUIPMENT_TABLE, equipment_id,
                       {'operational_status': target})
        logger.info('[equipment_status] %s: %s → %s（%s%s）', equipment_id,
                    current, target, source,
                    ': ' + source_ref if source_ref else '')
        return {'equipment_id': equipment_id, 'from_status': current,
                'to_status': target, 'skipped': None,
                'source': source, 'source_ref': source_ref,
                'occurred_at': occurred_at}

    def recompute(self, equipment_id: Any) -> Dict[str, Any]:
        """按事实重算并写入（停机开/关、退役后调用）。"""
        target = self.resolve(equipment_id)
        return self.transition(equipment_id, target, source='RECOMPUTE')