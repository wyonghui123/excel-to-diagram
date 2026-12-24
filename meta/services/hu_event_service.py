# -*- coding: utf-8 -*-
"""HU 事件唯一写入口（Phase 1）。

口径（spec §9.3.3 / FR-023）：
  · hu_transactions 只允许经 HuEventService.append_event 写入；
  · 幂等键 = SHA1(hu_id|txn_type|doc_type|doc_id|line_id|serial_id|child_hu_id)，
    与 v421 迁移的回填算法完全一致（含 child_hu_id，区分同单据同行的子箱事件）；
  · schema 尚未升级（无 event_key 列）时退回旧幂等键，并累计 legacy_writes，
    便于 Phase 3 观测「旧写点是否清零」。
"""

import hashlib
from typing import Any, Dict, Optional

from meta.core.coercion import now_str
from meta.core.metadata_resolver import MetadataResolver
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query

# 旧写点 shim 观测计数（进程级；Phase 3 要求归零）
_LEGACY_WRITES = 0


def reset_stats() -> None:
    global _LEGACY_WRITES
    _LEGACY_WRITES = 0


def stats() -> Dict[str, int]:
    return {'legacy_writes': _LEGACY_WRITES}


def _tx_table() -> str:
    return MetadataResolver.table_name('hu_transaction')


def _hu_table() -> str:
    return MetadataResolver.table_name('handling_unit')


def event_key(hu_id: Any, txn_type: str, doc_type: Any = None,
              doc_id: Any = None, line_id: Any = None,
              serial_id: Any = None, child_hu_id: Any = None,
              suffix: Any = None) -> str:
    """规范事件键（与 v421 迁移同算法；suffix 仅冲销事件追加原事件 id）。"""
    parts = []
    for value in (hu_id, txn_type, doc_type, doc_id,
                  line_id, serial_id, child_hu_id):
        parts.append('' if value is None else str(value))
    if suffix is not None:
        parts.append(str(suffix))
    return hashlib.sha1('|'.join(parts).encode('utf-8')).hexdigest()


class HuEventService:
    """hu_transactions 的唯一写入者。"""

    def __init__(self, ds):
        self.ds = ds
        self._tx_columns: Optional[set] = None
        self._hu_columns: Optional[set] = None

    # ------------------------------------------------------------------
    # schema 探测
    # ------------------------------------------------------------------
    def _columns(self, table: str) -> set:
        try:
            rows = self.ds.query('PRAGMA table_info(%s)' % table)
        except Exception:  # noqa: BLE001 - 缺表时按无列处理，写入会自然报错
            return set()
        return {row.get('name') for row in rows}

    def tx_columns(self) -> set:
        if self._tx_columns is None:
            self._tx_columns = self._columns(_tx_table())
        return self._tx_columns

    def hu_columns(self) -> set:
        if self._hu_columns is None:
            self._hu_columns = self._columns(_hu_table())
        return self._hu_columns

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def append_event(self, hu_id: Any, txn_type: str,
                     txn_at: Optional[str] = None,
                     **payload) -> Dict[str, Any]:
        """幂等追加一条 HU 事件。

        返回 {txn_id, created, event_key}；created=False 表示命中幂等键。
        """
        global _LEGACY_WRITES
        doc_type = payload.get('doc_type')
        doc_id = payload.get('doc_id')
        line_id = payload.get('line_id')
        serial_id = payload.get('serial_id')
        child_hu_id = payload.get('child_hu_id')
        # 冲销事件按「原事件 id」区分：同箱 seal / unseal 冲销的七个规范字段
        # 完全相同，若不追加后缀会被误判为幂等命中而丢失审计事件。
        key_suffix = payload.pop('key_suffix', None)
        if not txn_at:
            txn_at = now_str()

        columns = self.tx_columns()
        has_event_key = 'event_key' in columns
        key = event_key(hu_id, txn_type, doc_type, doc_id,
                        line_id, serial_id, child_hu_id, key_suffix)

        if has_event_key:
            existing = tenant_scoped_query(
                self.ds,
                'SELECT id FROM %s WHERE event_key = ?' % _tx_table(), [key])
        else:
            _LEGACY_WRITES += 1
            key = None
            existing = tenant_scoped_query(
                self.ds,
                'SELECT id FROM %s WHERE hu_id = ? AND txn_type = ? '
                'AND COALESCE(doc_type, %s) = COALESCE(?, %s) '
                "AND COALESCE(CAST(doc_id AS TEXT), '-1') = "
                "COALESCE(CAST(? AS TEXT), '-1') "
                'AND COALESCE(line_id, -1) = COALESCE(?, -1) '
                'AND COALESCE(serial_id, -1) = COALESCE(?, -1)'
                % (_tx_table(), "''", "''"),
                [hu_id, txn_type, doc_type, doc_id, line_id, serial_id])
        if existing:
            return {'txn_id': int(existing[0]['id']), 'created': False,
                    'event_key': key}

        names = ['hu_id', 'serial_id', 'child_hu_id', 'txn_type',
                 'from_hu_id', 'to_hu_id', 'from_location_id', 'to_location_id',
                 'doc_type', 'doc_id', 'line_id', 'txn_at', 'remark',
                 'created_at']
        values = [hu_id, serial_id, child_hu_id, txn_type,
                  payload.get('from_hu_id'), payload.get('to_hu_id'),
                  payload.get('from_location_id'),
                  payload.get('to_location_id'),
                  doc_type, (None if doc_id is None else str(doc_id)),
                  line_id, txn_at,
                  payload.get('remark'), now_str()]
        if has_event_key:
            names.append('event_key')
            values.append(key)
        placeholders = ', '.join(['?'] * len(names))
        cursor = tenant_scoped_execute(
            self.ds,
            'INSERT OR IGNORE INTO %s (%s) VALUES (%s)'
            % (_tx_table(), ', '.join(names), placeholders), values)
        txn_id = int(getattr(cursor, 'lastrowid', 0) or 0)
        created = txn_id > 0
        if not created and has_event_key:
            # Phase 3 唯一索引下的并发竞争：回读既有事件
            rows = tenant_scoped_query(
                self.ds,
                'SELECT id FROM %s WHERE event_key = ?' % _tx_table(), [key])
            txn_id = int(rows[0]['id']) if rows else 0
        if created and 'last_event_id' in self.hu_columns():
            self.ds.update(_hu_table(), hu_id, {'last_event_id': txn_id})
        return {'txn_id': txn_id, 'created': created, 'event_key': key}