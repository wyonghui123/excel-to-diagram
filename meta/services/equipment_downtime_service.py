# -*- coding: utf-8 -*-
"""设备停机服务（设备运行时 P1）——``equipment_downtimes`` 唯一写入方。

依据: docs/specs/spec-device-runtime-p1-2026-11-30.md §3.3 / §6.1

守卫（D1–D8）：
  D1 同设备最多 1 条进行中            EQUIPMENT_DOWNTIME_ALREADY_OPEN
  D2 区间不重叠（open 视为 [start, ∞)） EQUIPMENT_DOWNTIME_OVERLAP
  D3 end_at >= start_at               EQUIPMENT_DOWNTIME_TIME_INVALID
  D4 unplanned/planned 关闭需原因码    EQUIPMENT_DOWNTIME_REASON_REQUIRED
  D5 已关闭不可再关闭                 EQUIPMENT_DOWNTIME_CLOSED
  D6 无 delete 方法（YAML restrict）
  D7 source='IOT' 人工侧拒收           EQUIPMENT_DOWNTIME_SOURCE_UNSUPPORTED
  D8 退役/报废设备不得新开              EQUIPMENT_DOWNTIME_EQUIPMENT_RETIRED

口径：
  · 时长不落库；end_at 空 = 进行中；
  · 取号（NumberSequenceEngine）必须在事务外完成；
  · 插入 / 关闭与运行状态重算同事务，本服务不自行 commit；
  · 写库同时落 reason_code_id + code/name 快照。
"""

from __future__ import annotations
from meta.core.meta_repository import MetaRepository
from meta.core.metadata_resolver import MetadataResolver

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

DOWNTIME_TABLE = MetadataResolver.table_name('equipment_downtime', 'equipment_downtimes')
EQUIPMENT_TABLE = MetadataResolver.table_name('equipment', 'equipment')
REASON_TABLE = MetadataResolver.table_name('reason_code', 'reason_codes')

DOWNTIME_TYPES = ('unplanned', 'changeover', 'planned')
VALID_SOURCES = ('MANUAL', 'WORK_ORDER', 'IOT')
REASON_REQUIRED_TYPES = ('unplanned', 'planned')
RETIRED_LIFECYCLES = ('RETIRED', 'SCRAPPED')

REASON_SCOPE = 'equipment'
SEQUENCE_CODE = 'EQUIPMENT_DOWNTIME_NO'

_TIME_FORMATS = ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d')


class EquipmentRuntimeError(ValueError):
    """设备运行时业务错误（机器可读 code + 明细）。"""

    def __init__(self, code: str, message: str,
                 details: Optional[Dict[str, Any]] = None):
        self.code = code
        self.details = details or {}
        super().__init__('{0}: {1}'.format(code, message))


def _parse_dt(value: Any, field: str = '时间') -> Optional[datetime]:
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace('T', ' ')
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(text[:len(datetime.now().strftime(fmt))],
                                     fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        raise EquipmentRuntimeError(
            'EQUIPMENT_DOWNTIME_TIME_INVALID',
            '{0}格式非法：{1}'.format(field, value))


def _fmt_dt(value: Optional[datetime]) -> Optional[str]:
    return value.strftime('%Y-%m-%d %H:%M:%S') if value else None


class EquipmentDowntimeService:
    """停机事件流：开停机 / 关停机 / 进行中列表。"""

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
            raise EquipmentRuntimeError(
                'EQUIPMENT_NOT_FOUND', '设备不存在：{0}'.format(equipment_id))
        return rows[0]

    def _get_downtime(self, downtime_id: Any) -> Dict[str, Any]:
        rows = self.ds.find(DOWNTIME_TABLE, {'id': downtime_id})
        if not rows:
            raise EquipmentRuntimeError(
                'EQUIPMENT_DOWNTIME_NOT_FOUND',
                '停机记录不存在：{0}'.format(downtime_id))
        return rows[0]

    def find_open(self, equipment_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE equipment_id = ? AND end_at IS NULL '
            'ORDER BY start_at DESC, id DESC LIMIT 1'.format(DOWNTIME_TABLE),
            [equipment_id],
        )
        return rows[0] if rows else None

    def list_open(self, equipment_id: Any = None,
                  org_id: Any = None) -> List[Dict[str, Any]]:
        conditions = ['d.end_at IS NULL']
        params: List[Any] = []
        if equipment_id is not None:
            conditions.append('d.equipment_id = ?')
            params.append(equipment_id)
        if org_id is not None:
            conditions.append('e.org_id = ?')
            params.append(org_id)
        sql = ('SELECT d.* FROM {0} d JOIN {1} e ON e.id = d.equipment_id '
               'WHERE {2} ORDER BY d.start_at DESC, d.id DESC').format(
                   DOWNTIME_TABLE, EQUIPMENT_TABLE, ' AND '.join(conditions))
        return self.ds.query(sql, params)

    # ------------------------------------------------------------------ 原因
    def _reason_snapshot(self, reason_code_id: Any = None,
                         reason_code: Any = None) -> Optional[Dict[str, Any]]:
        if reason_code_id not in (None, ''):
            rows = self.ds.query(
                'SELECT id, code, name FROM {0} WHERE id = ? AND scope = ? '
                'AND is_active = 1'.format(REASON_TABLE),
                [reason_code_id, REASON_SCOPE])
        elif reason_code not in (None, ''):
            rows = self.ds.query(
                'SELECT id, code, name FROM {0} WHERE scope = ? AND code = ? '
                'AND is_active = 1'.format(REASON_TABLE),
                [REASON_SCOPE, str(reason_code).strip()])
        else:
            return None
        if not rows:
            raise EquipmentRuntimeError(
                'EQUIPMENT_DOWNTIME_REASON_INVALID',
                '停机原因码不存在或已停用：{0}'.format(
                    reason_code_id or reason_code))
        row = rows[0]
        return {'reason_code_id': row['id'], 'reason_code': row['code'],
                'reason_name': row['name']}

    # ------------------------------------------------------------------ 取号
    def _next_downtime_no(self, start_at: str) -> str:
        from meta.services.document_number_service import DocumentNumberService

        row = DocumentNumberService(self.ds).load_sequence_config(SEQUENCE_CODE)
        if not row:
            raise EquipmentRuntimeError(
                'EQUIPMENT_DOWNTIME_SEQUENCE_MISSING',
                '编号序列 {0} 未配置，请先执行 v414 迁移'.format(SEQUENCE_CODE))
        config = {
            'code': row.get('code'),
            'name': row.get('name'),
            'pattern': row.get('pattern'),
            'date_field': row.get('date_field'),
            'start_value': row.get('start_value'),
            'on_exhaust': row.get('on_exhaust'),
            'scope_fields': row.get('scope_fields'),
        }
        from meta.core.number_sequence_engine import NumberSequenceEngine
        engine = NumberSequenceEngine(self.ds)
        date_field = config.get('date_field') or 'created_at'
        date_value = _parse_dt(start_at) or datetime.now()
        return engine.allocate(config, date_values={date_field: date_value})

    # ------------------------------------------------------------------ 写入
    def open(self, equipment_id: Any, *, downtime_type: str = 'unplanned',
             start_at: Any = None, reason_code: Any = None,
             reason_code_id: Any = None, work_order_id: Any = None,
             source: str = 'MANUAL', comment: Optional[str] = None,
             _system: bool = False) -> Dict[str, Any]:
        """开一条停机事件（进行中），并回写运行状态。

        ``_system=True`` 仅由 P2 设备入站通道传入，用于放行 ``source='IOT'``；
        人工动作 / 工单侧保持 D7 拒收。
        """
        if equipment_id in (None, ''):
            raise EquipmentRuntimeError('INVALID_ARGUMENT', '缺少 equipment_id')

        source_value = (source or 'MANUAL').strip().upper()
        if source_value not in VALID_SOURCES:
            raise EquipmentRuntimeError(
                'EQUIPMENT_DOWNTIME_SOURCE_INVALID',
                '未知停机来源：{0}'.format(source), {'allowed': list(VALID_SOURCES)})
        if source_value == 'IOT' and not _system:
            # D7：IOT 只允许内部入站通道写入，人工侧（含工单）拒收
            raise EquipmentRuntimeError(
                'EQUIPMENT_DOWNTIME_SOURCE_UNSUPPORTED',
                '人工侧不支持 IOT 来源停机，请走 P2 设备入站通道')

        type_value = (downtime_type or 'unplanned').strip().lower()
        if type_value not in DOWNTIME_TYPES:
            raise EquipmentRuntimeError(
                'EQUIPMENT_DOWNTIME_TYPE_INVALID',
                '未知停机类型：{0}'.format(downtime_type),
                {'allowed': list(DOWNTIME_TYPES)})

        equipment = self._get_equipment(equipment_id)
        lifecycle = (equipment.get('lifecycle_status') or '').upper()
        if lifecycle in RETIRED_LIFECYCLES:
            raise EquipmentRuntimeError(
                'EQUIPMENT_DOWNTIME_EQUIPMENT_RETIRED',
                '设备已退役/报废（{0}），不得新开停机'.format(lifecycle))

        start_dt = _parse_dt(start_at, '开始时间') or datetime.now()
        start_value = _fmt_dt(start_dt)

        if self.find_open(equipment_id):
            raise EquipmentRuntimeError(
                'EQUIPMENT_DOWNTIME_ALREADY_OPEN',
                '设备 {0} 已有进行中停机'.format(equipment_id))

        # D2：开区间 [start, ∞) 与任何 end_at 晚于 start 的记录都重叠
        overlap = self.ds.query(
            'SELECT id FROM {0} WHERE equipment_id = ? '
            'AND (end_at IS NULL OR end_at > ?) LIMIT 1'.format(DOWNTIME_TABLE),
            [equipment_id, start_value])
        if overlap:
            raise EquipmentRuntimeError(
                'EQUIPMENT_DOWNTIME_OVERLAP',
                '停机区间与已有记录重叠（设备 {0}）'.format(equipment_id),
                {'conflict_id': overlap[0]['id']})

        reason = self._reason_snapshot(reason_code_id, reason_code)
        downtime_no = self._next_downtime_no(start_value)

        from meta.services.equipment_status_service import EquipmentStatusService

        payload = {
            'downtime_no': downtime_no,
            'equipment_id': equipment_id,
            'start_at': start_value,
            'end_at': None,
            'downtime_type': type_value,
            'source': source_value,
            'work_order_id': work_order_id,
            'comment': comment,
            'created_at': MetaRepository.now(),
            'updated_at': MetaRepository.now(),
        }
        if reason:
            payload.update(reason)

        status_service = EquipmentStatusService(self.ds)
        with self.ds.transaction():
            downtime_id = self.ds.insert(DOWNTIME_TABLE, payload)
            status_result = status_service.recompute(equipment_id)

        record = dict(payload, id=downtime_id)
        return {'downtime': record, 'status': status_result}

    def close(self, downtime_id: Any, *, end_at: Any = None,
              reason_code: Any = None, reason_code_id: Any = None,
              comment: Optional[str] = None) -> Dict[str, Any]:
        """关闭一条进行中停机；关闭后事实字段不可改。"""
        record = self._get_downtime(downtime_id)
        if record.get('end_at'):
            raise EquipmentRuntimeError(
                'EQUIPMENT_DOWNTIME_CLOSED',
                '停机记录 {0} 已关闭（{1}）'.format(
                    downtime_id, record.get('end_at')))

        start_dt = _parse_dt(record.get('start_at'), '开始时间')
        end_dt = _parse_dt(end_at, '结束时间') or datetime.now()
        if start_dt and end_dt < start_dt:
            raise EquipmentRuntimeError(
                'EQUIPMENT_DOWNTIME_TIME_INVALID',
                '结束时间不得早于开始时间（{0} < {1}）'.format(
                    _fmt_dt(end_dt), _fmt_dt(start_dt)))

        reason = self._reason_snapshot(reason_code_id, reason_code)
        if (record.get('downtime_type') in REASON_REQUIRED_TYPES
                and not reason and not record.get('reason_code')):
            raise EquipmentRuntimeError(
                'EQUIPMENT_DOWNTIME_REASON_REQUIRED',
                '停机类型 {0} 关闭时必须填写原因码'.format(
                    record.get('downtime_type')))

        update = {'end_at': _fmt_dt(end_dt), 'updated_at': MetaRepository.now()}
        if reason:
            update.update(reason)
        if comment is not None:
            update['comment'] = comment

        from meta.services.equipment_status_service import EquipmentStatusService

        status_service = EquipmentStatusService(self.ds)
        with self.ds.transaction():
            self.ds.update(DOWNTIME_TABLE, downtime_id, update)
            status_result = status_service.recompute(record.get('equipment_id'))

        return {'downtime_id': downtime_id, 'end_at': update['end_at'],
                'equipment_id': record.get('equipment_id'),
                'status': status_result}