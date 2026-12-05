# -*- coding: utf-8 -*-
"""设备事件入站：幂等回执 + 业务应用（P2 §5.2 / §6.1）。

固定顺序（不可调整）：
  1. 连接解析（code / enabled=1 / 方向含入站）→ 否则 DEVICE_CONNECTION_DIRECTION_DENIED；
  2. 校验 event_id / event_type / occurred_at（E2 / E4 / E5）；
  3. 幂等：``(connection_id, event_id)`` 命中直接返回首次回执（duplicate=True）；
  4. 映射解析失败 → 落 device_event(REJECTED) 后抛 UNMAPPED_SIGNAL（E3）；
  5. 抢占回执：先 INSERT device_events(status='APPLIED')，唯一键冲突视为并发重投；
  6. 业务应用：失败 → 回执改 REJECTED + error_code（回执不随业务回滚，E6）；
  7. 成功 → 回填 target_object / target_id。

业务事实：
  · DOWNTIME_START：``EquipmentDowntimeService.open(_system=True, source='IOT')``，
    无 reason_code 时由本服务填 ``UNATTRIBUTED``；
  · DOWNTIME_END：取进行中停机，无 → NO_OPEN_DOWNTIME(409)；有 → 显式传原因关闭；
  · MEASUREMENT：写 measurement_records（source='IOT', source_ref=event_id）；
  · 设备运行状态仍由 P1 的 EquipmentStatusService.recompute 派生，本服务不直写。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from meta.core.meta_repository import MetaRepository
from meta.core.metadata_resolver import MetadataResolver
from meta.core.datasource import get_data_source
from meta.services.device_signal_mapping_service import (
    DeviceMappingError,
    DeviceSignalMappingService,
)
from meta.services.equipment_downtime_service import (
    EquipmentDowntimeService,
    EquipmentRuntimeError,
)

EVENT_TABLE = MetadataResolver.table_name('device_event', 'device_events')
CONNECTION_TABLE = MetadataResolver.table_name('integration_connection', 'integration_connection')
MAPPING_TABLE = MetadataResolver.table_name('device_signal_mapping', 'device_signal_mappings')
MEASUREMENT_TABLE = MetadataResolver.table_name('measurement_record', 'measurement_records')
MEASURING_POINT_TABLE = MetadataResolver.table_name('measuring_point', 'measuring_points')

SUPPORTED_EVENT_TYPES = ('DOWNTIME_START', 'DOWNTIME_END', 'MEASUREMENT')
INBOUND_DIRECTIONS = ('inbound', 'both')
QUALITY_CODES = ('GOOD', 'BAD', 'UNCERTAIN')
FUTURE_TOLERANCE = timedelta(minutes=5)
MAX_EVENT_ID_LENGTH = 64
MAX_PAYLOAD_BYTES = 4096
DEFAULT_REASON_CODE = 'UNATTRIBUTED'


class DeviceIngestError(ValueError):
    """入站拒收错误（机器可读 code + HTTP 状态 + 明细）。"""

    def __init__(self, code: str, message: str, status: int = 422,
                 details: Optional[Dict[str, Any]] = None):
        self.code = code
        self.status = status
        self.details = details or {}
        super().__init__('{0}: {1}'.format(code, message))


def _parse_occurred_at(value: Any) -> datetime:
    if value in (None, ''):
        raise DeviceIngestError('EVENT_TIME_INVALID', '缺少 occurred_at')
    text = str(value).strip()
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        raise DeviceIngestError('EVENT_TIME_INVALID',
                                'occurred_at 格式非法：{0}'.format(value))
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    if parsed > datetime.now() + FUTURE_TOLERANCE:
        raise DeviceIngestError(
            'EVENT_TIME_INVALID',
            'occurred_at 超前当前时间 5 分钟以上：{0}'.format(value))
    return parsed


def _payload_summary(raw: Any) -> Optional[str]:
    if raw in (None, ''):
        return None
    try:
        text = json.dumps(raw, ensure_ascii=False, separators=(',', ':'))
    except (TypeError, ValueError):
        text = json.dumps({'value': str(raw)}, ensure_ascii=False)
    if len(text.encode('utf-8')) > MAX_PAYLOAD_BYTES:
        return json.dumps({'_truncated': True,
                           '_original_bytes': len(text.encode('utf-8'))})
    return text


def _receipt(row: Dict[str, Any], *, duplicate: bool) -> Dict[str, Any]:
    return {
        'event_id': row.get('event_id'),
        'status': row.get('status'),
        'target_object': row.get('target_object'),
        'target_id': row.get('target_id'),
        'duplicate': duplicate,
        'error_code': row.get('error_code'),
    }


class DeviceEventIngestService:
    """单一入站入口：``ingest(connection_code, body)``。"""

    def __init__(self, data_source=None, mapping_service=None):
        self._data_source = data_source
        self._mapping_service = mapping_service

    @property
    def ds(self):
        if self._data_source is None:
            self._data_source = get_data_source()
        return self._data_source

    @property
    def mappings(self) -> DeviceSignalMappingService:
        if self._mapping_service is None:
            self._mapping_service = DeviceSignalMappingService(self.ds)
        return self._mapping_service

    # ------------------------------------------------------------------ 入口
    def ingest(self, connection_code: str, body: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(body or {})
        # 1. 连接解析
        connection = self._connection(connection_code)
        if (not connection
                or int(connection.get('enabled') or 0) != 1
                or str(connection.get('direction') or '').strip().lower()
                not in INBOUND_DIRECTIONS):
            raise DeviceIngestError(
                'DEVICE_CONNECTION_DIRECTION_DENIED',
                '连接 {0} 不存在、未启用或方向不含入站'.format(connection_code),
                status=403)
        connection_id = int(connection['id'])

        # 2. 事件基础校验（E2 / E4 / E5）
        event_id = self._validate_event_id(data.get('event_id'))
        event_type = str(data.get('event_type') or '').strip().upper()
        if event_type not in SUPPORTED_EVENT_TYPES:
            raise DeviceIngestError(
                'EVENT_TYPE_NOT_ENABLED',
                'P2 事件端点不接受类型：{0}'.format(data.get('event_type')),
                details={'allowed': list(SUPPORTED_EVENT_TYPES)})
        occurred = _parse_occurred_at(data.get('occurred_at'))
        occurred_at = occurred.strftime('%Y-%m-%d %H:%M:%S')

        # 3. 幂等
        existing = self._find_event(connection_id, event_id)
        if existing:
            return _receipt(existing, duplicate=True)

        # 4. 映射解析（失败也留回执）
        try:
            mapping = self.mappings.resolve(connection_id, data.get('tag'))
        except DeviceMappingError as exc:
            row = self._insert_receipt(
                connection_id=connection_id, event_id=event_id,
                event_type=event_type, occurred_at=occurred_at,
                mapping_id=None, equipment_id=None, data=data,
                status='REJECTED', error_code=exc.code)
            if row is None:  # 并发重投
                return _receipt(
                    self._find_event(connection_id, event_id), duplicate=True)
            raise DeviceIngestError(exc.code, str(exc), status=exc.status,
                                    details=exc.details)

        # 5. 抢占回执
        row = self._insert_receipt(
            connection_id=connection_id, event_id=event_id,
            event_type=event_type, occurred_at=occurred_at,
            mapping_id=mapping.get('id'),
            equipment_id=mapping.get('equipment_id'),
            data=data, status='APPLIED', error_code=None)
        if row is None:
            return _receipt(self._find_event(connection_id, event_id),
                            duplicate=True)
        receipt_id = row['id']

        # 6. 业务应用
        try:
            target_object, target_id = self._apply(
                event_type, connection_id, event_id, occurred, mapping, data)
        except DeviceIngestError as exc:
            self._mark_rejected(receipt_id, exc.code)
            raise
        except EquipmentRuntimeError as exc:
            self._mark_rejected(receipt_id, exc.code)
            raise DeviceIngestError(exc.code, str(exc), status=409,
                                    details=exc.details)
        except sqlite3.IntegrityError as exc:
            self._mark_rejected(receipt_id, 'DEVICE_EVENT_APPLY_FAILED')
            raise DeviceIngestError(
                'DEVICE_EVENT_APPLY_FAILED',
                '业务应用唯一约束冲突：{0}'.format(exc), status=409)

        # 7. 成功回填
        self.ds.update(EVENT_TABLE, receipt_id, {
            'target_object': target_object,
            'target_id': target_id,
        })
        row = self._find_event(connection_id, event_id) or row
        return _receipt(row, duplicate=False)

    # ------------------------------------------------------------------ 业务
    def _apply(self, event_type, connection_id, event_id, occurred, mapping,
               data) -> tuple:
        downtime_service = EquipmentDowntimeService(self.ds)
        if event_type == 'DOWNTIME_START':
            reason = data.get('reason_code') or DEFAULT_REASON_CODE
            opened = downtime_service.open(
                mapping.get('equipment_id'),
                start_at=occurred.strftime('%Y-%m-%d %H:%M:%S'),
                reason_code=reason, source='IOT', _system=True)
            return 'equipment_downtime', opened['downtime']['id']

        if event_type == 'DOWNTIME_END':
            open_row = downtime_service.find_open(mapping.get('equipment_id'))
            if not open_row:
                raise DeviceIngestError(
                    'NO_OPEN_DOWNTIME',
                    '设备 {0} 无进行中停机'.format(mapping.get('equipment_id')),
                    status=409)
            reason = (data.get('reason_code') or open_row.get('reason_code')
                      or DEFAULT_REASON_CODE)
            closed = downtime_service.close(
                open_row['id'],
                end_at=occurred.strftime('%Y-%m-%d %H:%M:%S'),
                reason_code=reason)
            return 'equipment_downtime', closed['downtime_id']

        # MEASUREMENT
        payload = self._measurement_payload(event_id, occurred, mapping, data)
        record_id = self.ds.insert(MEASUREMENT_TABLE, payload)
        return 'measurement_record', record_id

    def _measurement_payload(self, event_id, occurred, mapping, data):
        point = None
        if mapping.get('measuring_point_id'):
            point = self._fetch(MEASURING_POINT_TABLE,
                                id=int(mapping['measuring_point_id']))
        if point:
            subject_type = point.get('object_type') or 'EQUIPMENT'
            subject_id = point.get('object_id')
            characteristic_id = point.get('characteristic_id')
            uom_id = point.get('unit_id') or mapping.get('uom_id')
        elif mapping.get('equipment_id'):
            subject_type, subject_id = 'EQUIPMENT', mapping['equipment_id']
            characteristic_id = None
            uom_id = mapping.get('uom_id')
        elif mapping.get('resource_id'):
            subject_type, subject_id = 'RESOURCE', mapping['resource_id']
            characteristic_id = None
            uom_id = mapping.get('uom_id')
        else:
            raise DeviceIngestError(
                'DEVICE_MAPPING_TARGET_REQUIRED',
                '映射 {0} 缺少测量点/设备/工位归属'.format(mapping.get('id')))
        if subject_id in (None, ''):
            raise DeviceIngestError(
                'DEVICE_MAPPING_TARGET_REQUIRED',
                '映射 {0} 的归属对象未解析到 id'.format(mapping.get('id')))

        value = data.get('value')
        if value in (None, ''):
            raise DeviceIngestError(
                'DEVICE_EVENT_VALUE_INVALID', 'MEASUREMENT 事件缺少 value')
        payload = {
            'subject_type': subject_type,
            'subject_id': int(subject_id),
            'measuring_point_id': mapping.get('measuring_point_id'),
            'characteristic_id': characteristic_id,
            'uom_id': uom_id,
            'observed_at': occurred.strftime('%Y-%m-%d %H:%M:%S'),
            'source': 'IOT',
            'source_ref': event_id,
            'is_rollover': 0,
            'is_reversed': 0,
            'created_at': MetaRepository.now(),
        }
        if isinstance(value, bool):
            payload['value_text'] = str(value)
        elif isinstance(value, (int, float)):
            payload['value_num'] = float(value)
        else:
            payload['value_text'] = str(value)[:200]
        return payload

    # ------------------------------------------------------------------ 回执
    def _insert_receipt(self, *, connection_id, event_id, event_type,
                        occurred_at, mapping_id, equipment_id, data, status,
                        error_code) -> Optional[Dict[str, Any]]:
        record = {
            'event_id': event_id,
            'connection_id': connection_id,
            'mapping_id': mapping_id,
            'event_type': event_type,
            'equipment_id': equipment_id,
            'occurred_at': occurred_at,
            'quality_code': self._quality(data.get('quality')),
            'payload': _payload_summary(data.get('payload')),
            'status': status,
            'error_code': error_code,
            'created_at': MetaRepository.now(),
        }
        try:
            record['id'] = self.ds.insert(EVENT_TABLE, record)
        except sqlite3.IntegrityError:
            return None
        return record

    def _mark_rejected(self, receipt_id: int, error_code: str) -> None:
        self.ds.update(EVENT_TABLE, receipt_id,
                       {'status': 'REJECTED', 'error_code': error_code})

    def _quality(self, value: Any) -> Optional[str]:
        text = str(value or '').strip().upper()
        return text if text in QUALITY_CODES else None

    # ------------------------------------------------------------------ 查询
    def _find_event(self, connection_id: int, event_id: str):
        return self._fetch(EVENT_TABLE, connection_id=connection_id,
                           event_id=event_id)

    def _connection(self, code: Any):
        if code in (None, ''):
            return None
        cursor = self.ds.execute(
            'SELECT * FROM {0} WHERE code = ?'.format(CONNECTION_TABLE),
            [str(code).strip()])
        return self._row(cursor)

    def _fetch(self, table: str, **filters):
        keys = list(filters)
        sql = 'SELECT * FROM {0} WHERE {1}'.format(
            table, ' AND '.join('{0} = ?'.format(k) for k in keys))
        cursor = self.ds.execute(sql, [filters[k] for k in keys])
        return self._row(cursor)

    @staticmethod
    def _row(cursor) -> Optional[Dict[str, Any]]:
        row = cursor.fetchone()
        if not row:
            return None
        return dict(zip([item[0] for item in cursor.description], row))

    # ------------------------------------------------------------------ 校验
    @staticmethod
    def _validate_event_id(value: Any) -> str:
        text = str(value or '').strip()
        if (not text or len(text) > MAX_EVENT_ID_LENGTH
                or any(ord(ch) < 32 for ch in text)):
            raise DeviceIngestError(
                'EVENT_ID_INVALID',
                'event_id 必须非空、≤{0} 字符且不含控制字符'.format(
                    MAX_EVENT_ID_LENGTH))
        return text