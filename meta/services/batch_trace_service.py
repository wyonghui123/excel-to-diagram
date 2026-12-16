# -*- coding: utf-8 -*-
"""批次三元双向追溯（FR-008 / Phase B）。

只读入口：输入批次号，一次返回「批次 → 序列 → 容器 → 单据 → 事件」。
  · forward：批次 → 序列 / 容器 → 单据 → 事件；
  · backward：由单据 / 容器回溯序列与批次（结果集合与 forward 一致，
    仅分页方向相反），用于满足「双向一致」验收。
不写任何表；缺表（旧库/测试替身）时对应集合返回空列表。
"""

from typing import Any, Dict, List, Optional
from meta.core.coercion import as_int
from meta.core.metadata_resolver import MetadataResolver
from meta.core.tenant_sql_guard import tenant_scoped_query


def _as_int(value: Any) -> int:
    return as_int(value, default=0)


class BatchTraceService:
    """批次双向追溯（只读）。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    # ------------------------------------------------------------------
    # 内部查询
    # ------------------------------------------------------------------
    def _tenant_scoped_query(self, sql: str,
                             params: List[Any]) -> List[Dict[str, Any]]:
        try:
            return list(tenant_scoped_query(self.ds, sql, params))
        except Exception:  # noqa: BLE001 - 旧库缺表按空结果处理
            return []

    def _batch(self, batch_id: int) -> Optional[Dict[str, Any]]:
        rows = self._tenant_scoped_query(
            'SELECT * FROM %s WHERE id = ?' % MetadataResolver.table_name('batch'),
            [batch_id])
        return rows[0] if rows else None

    def _serials(self, batch_id: int, limit: int, offset: int,
                 backward: bool) -> List[Dict[str, Any]]:
        order = 'DESC' if backward else 'ASC'
        return self._tenant_scoped_query(
            'SELECT id, serial_no, item_id, batch_id, usage_status, '
            'quality_status, current_location_id, shipped_at '
            'FROM %s WHERE batch_id = ? ORDER BY id %s LIMIT ? OFFSET ?'
            % (MetadataResolver.table_name('serial_number'), order),
            [batch_id, limit, offset])

    def _hus(self, batch_id: int, serial_ids: List[int],
             limit: int) -> List[Dict[str, Any]]:
        clauses = ['i.batch_id = ?']
        params: List[Any] = [batch_id]
        if serial_ids:
            clauses.append('i.serial_id IN (%s)' % ','.join('?' * len(serial_ids)))
            params.extend(serial_ids)
        sql = (
            'SELECT DISTINCT h.id, h.hu_no, h.status, h.location_id, '
            'h.parent_hu_id FROM %s i JOIN %s h ON h.id = i.hu_id '
            "WHERE i.content_type = 'material' AND (%s) "
            'ORDER BY h.id LIMIT ?'
            % (MetadataResolver.table_name('handling_unit_item'),
               MetadataResolver.table_name('handling_unit'),
               ' OR '.join(clauses)))
        params.append(limit)
        return self._tenant_scoped_query(sql, params)

    def _documents(self, serial_ids: List[int],
                   hu_ids: List[int], limit: int) -> List[Dict[str, Any]]:
        documents: List[Dict[str, Any]] = []
        if serial_ids:
            documents.extend(self._tenant_scoped_query(
                'SELECT doc_type, doc_id, line_id, direction, serial_id, '
                'NULL AS hu_id FROM %s WHERE serial_id IN (%s) '
                'ORDER BY id LIMIT ?'
                % (MetadataResolver.table_name('document_serial_link'),
                   ','.join('?' * len(serial_ids))),
                list(serial_ids) + [limit]))
        if hu_ids:
            documents.extend(self._tenant_scoped_query(
                'SELECT doc_type, doc_id, line_id, direction, NULL AS serial_id, '
                'hu_id FROM %s WHERE hu_id IN (%s) ORDER BY id LIMIT ?'
                % (MetadataResolver.table_name('document_hu_link'),
                   ','.join('?' * len(hu_ids))),
                list(hu_ids) + [limit]))
        return documents[:limit]

    def _events(self, serial_ids: List[int], hu_ids: List[int],
                limit: int) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if serial_ids:
            clauses.append('serial_id IN (%s)' % ','.join('?' * len(serial_ids)))
            params.extend(serial_ids)
        if hu_ids:
            clauses.append('hu_id IN (%s)' % ','.join('?' * len(hu_ids)))
            params.extend(hu_ids)
        if not clauses:
            return []
        params.append(limit)
        return self._tenant_scoped_query(
            'SELECT id, hu_id, txn_type, serial_id, child_hu_id, doc_type, '
            'doc_id, line_id, txn_at, created_at FROM %s '
            'WHERE %s ORDER BY id DESC LIMIT ?'
            % (MetadataResolver.table_name('hu_transaction'),
               ' OR '.join(clauses)),
            params)

    # ------------------------------------------------------------------
    # 公共入口
    # ------------------------------------------------------------------
    def trace_batch(self, batch_id: Any, direction: str = 'forward',
                    limit: int = 50, offset: int = 0) -> Dict[str, Any]:
        """批次双向追溯；返回 {batch, serials, hus, documents, events}。"""
        batch_id = _as_int(batch_id)
        backward = str(direction or 'forward').strip().lower() == 'backward'
        limit = max(1, min(_as_int(limit) or 50, 500))
        offset = max(0, _as_int(offset))
        batch = self._batch(batch_id) if batch_id else None
        result: Dict[str, Any] = {
            'batch': batch, 'serials': [], 'hus': [], 'documents': [],
            'events': []}
        if not batch_id:
            return result
        serials = self._serials(batch_id, limit, offset, backward)
        serial_ids = [_as_int(row.get('id')) for row in serials]
        hus = self._hus(batch_id, serial_ids, limit)
        hu_ids = [_as_int(row.get('id')) for row in hus]
        result.update({
            'serials': serials,
            'hus': hus,
            'documents': self._documents(serial_ids, hu_ids, limit),
            'events': self._events(serial_ids, hu_ids, limit),
        })
        return result