# -*- coding: utf-8 -*-
"""设备信号映射：解析 + 保存校验（P2 §5.1）。

职责边界：
  · 映射是配置数据，CRUD 走通用 BO；本服务只做「解析（resolve）」与
    「保存前不变量校验（validate，M1–M4）」，不承担写入。
  · 解析结果按 ``(connection_id, tag)`` 进程内缓存；映射写操作后调用
    :meth:`DeviceSignalMappingService.invalidate` 清缓存（不跨进程）。

不变量（spec §3.2）：
  M1 equipment_id / measuring_point_id / resource_id 至少一个非空
  M2 tag_kind='MEASUREMENT' ⇒ measuring_point_id 必填
  M3 tag_kind='DOWNTIME'    ⇒ equipment_id 必填
  M4 connection_id 必须启用且方向含 inbound / both
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from meta.core.metadata_resolver import MetadataResolver
from meta.core.datasource import get_data_source

MAPPING_TABLE = MetadataResolver.table_name('device_signal_mapping', 'device_signal_mappings')
CONNECTION_TABLE = MetadataResolver.table_name('integration_connection', 'integration_connection')

TAG_KINDS = ('MEASUREMENT', 'DOWNTIME')
INBOUND_DIRECTIONS = ('inbound', 'both')

#: 进程内解析缓存；空实现即可满足「写后 invalidate」语义
_CACHE: Dict[tuple, Dict[str, Any]] = {}
_CACHE_LIMIT = 1024


class DeviceMappingError(ValueError):
    """映射解析 / 校验错误（机器可读 code + 明细）。"""

    def __init__(self, code: str, message: str, status: int = 422,
                 details: Optional[Dict[str, Any]] = None):
        self.code = code
        self.status = status
        self.details = details or {}
        super().__init__('{0}: {1}'.format(code, message))


def _as_int(value: Any) -> Optional[int]:
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class DeviceSignalMappingService:
    """按连接 + tag 解析启用映射，并校验映射保存入参。"""

    def __init__(self, data_source=None):
        self._data_source = data_source

    @property
    def ds(self):
        if self._data_source is None:
            self._data_source = get_data_source()
        return self._data_source

    # ------------------------------------------------------------------ 解析
    def resolve(self, connection_id: int, tag: str) -> Dict[str, Any]:
        """返回 ``(connection_id, tag)`` 命中的启用映射；未命中抛 UNMAPPED_SIGNAL。"""
        key = (int(connection_id), str(tag))
        cached = _CACHE.get(key)
        if cached is not None:
            return dict(cached)

        cursor = self.ds.execute(
            'SELECT * FROM {0} WHERE connection_id = ? AND tag = ? '
            'AND is_active = 1'.format(MAPPING_TABLE),
            [key[0], key[1]])
        row = cursor.fetchone()
        if not row:
            raise DeviceMappingError(
                'UNMAPPED_SIGNAL',
                '连接 {0} 无启用的信号映射：{1}'.format(connection_id, tag),
                details={'connection_id': key[0], 'tag': key[1]})
        columns = [item[0] for item in cursor.description]
        mapping = dict(zip(columns, row))
        if len(_CACHE) >= _CACHE_LIMIT:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = mapping
        return dict(mapping)

    def invalidate(self, connection_id: Optional[int] = None) -> None:
        """清缓存；传 connection_id 时只清该连接的条目。"""
        if connection_id is None:
            _CACHE.clear()
            return
        target = _as_int(connection_id)
        for key in [k for k in _CACHE if k[0] == target]:
            _CACHE.pop(key, None)

    # ------------------------------------------------------------------ 校验
    def validate(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """校验并归一化映射保存入参（M1–M4），返回可直接落库的字段子集。"""
        data = dict(payload or {})
        connection_id = _as_int(data.get('connection_id'))
        if connection_id is None:
            raise DeviceMappingError(
                'DEVICE_CONNECTION_DIRECTION_DENIED', '缺少 connection_id')

        tag = str(data.get('tag') or '').strip()
        if not tag:
            raise DeviceMappingError(
                'DEVICE_MAPPING_TAG_REQUIRED', 'tag 不能为空')

        tag_kind = str(data.get('tag_kind') or 'MEASUREMENT').strip().upper()
        if tag_kind not in TAG_KINDS:
            raise DeviceMappingError(
                'DEVICE_MAPPING_KIND_INVALID',
                '未知 tag_kind：{0}'.format(data.get('tag_kind')),
                details={'allowed': list(TAG_KINDS)})

        equipment_id = _as_int(data.get('equipment_id'))
        measuring_point_id = _as_int(data.get('measuring_point_id'))
        resource_id = _as_int(data.get('resource_id'))

        # M1：至少一个归属目标
        if equipment_id is None and measuring_point_id is None and resource_id is None:
            raise DeviceMappingError(
                'DEVICE_MAPPING_TARGET_REQUIRED',
                'equipment_id / measuring_point_id / resource_id 至少填一个')
        # M2 / M3：类型与目标匹配
        if tag_kind == 'MEASUREMENT' and measuring_point_id is None:
            raise DeviceMappingError(
                'DEVICE_MAPPING_POINT_REQUIRED',
                'MEASUREMENT 映射必须指定 measuring_point_id')
        if tag_kind == 'DOWNTIME' and equipment_id is None:
            raise DeviceMappingError(
                'DEVICE_MAPPING_EQUIPMENT_REQUIRED',
                'DOWNTIME 映射必须指定 equipment_id')

        # M4：连接启用且方向含 inbound / both
        connection = self._connection(connection_id)
        if (not connection or int(connection.get('enabled') or 0) != 1
                or str(connection.get('direction') or '').strip().lower()
                not in INBOUND_DIRECTIONS):
            raise DeviceMappingError(
                'DEVICE_CONNECTION_DIRECTION_DENIED',
                '连接 {0} 未启用或方向不含入站'.format(connection_id),
                status=403)

        return {
            'connection_id': connection_id,
            'tag': tag,
            'tag_kind': tag_kind,
            'equipment_id': equipment_id,
            'measuring_point_id': measuring_point_id,
            'resource_id': resource_id,
            'uom_id': _as_int(data.get('uom_id')),
            'is_active': 1 if data.get('is_active', True) else 0,
            'note': data.get('note'),
        }

    def _connection(self, connection_id: int) -> Optional[Dict[str, Any]]:
        cursor = self.ds.execute(
            'SELECT * FROM {0} WHERE id = ?'.format(CONNECTION_TABLE),
            [int(connection_id)])
        row = cursor.fetchone()
        if not row:
            return None
        columns = [item[0] for item in cursor.description]
        return dict(zip(columns, row))