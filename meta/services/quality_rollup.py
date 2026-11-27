# -*- coding: utf-8 -*-
"""批次 / 序列质量状态汇总（P0）。

依据: docs/specs/spec-quality-inspection-p0-2026-11-21.md §17.6 T6、§18.2

口径:
  · 序列级检验完成后，批次质量状态 = 批内序列汇总：
    任一 blocked → blocked；否则任一 inspection → inspection；全 unrestricted → unrestricted。
  · lot 处置模式下批次级检验把状态同步到批内全部序列（blocked 不被回退）。
  · 批次存在自己的未完结批次级检验时，汇总不覆盖批次状态（避免两个作用域互踩）。
"""

from __future__ import annotations

import logging
from typing import Any, Optional, Sequence

logger = logging.getLogger(__name__)

QUALITY_STATUSES = ('unrestricted', 'inspection', 'blocked')
OPEN_STATUSES = ('pending', 'in_progress')


def _exec(conn: Any, sql: str, params: Sequence = ()) -> Any:
    return conn.execute(sql, tuple(params)) if params else conn.execute(sql)


def _rows(conn: Any, sql: str, params: Sequence = ()) -> list:
    cursor = _exec(conn, sql, params)
    if hasattr(cursor, 'fetchall'):
        return list(cursor.fetchall())
    return list(cursor or [])


def _row(conn: Any, sql: str, params: Sequence = ()) -> Optional[Any]:
    rows = _rows(conn, sql, params)
    return rows[0] if rows else None


def batch_has_open_inspection(conn: Any, batch_id) -> bool:
    """批次自身是否有未完结的批次级检验（serial_id 为空）。"""
    return _row(
        conn,
        'SELECT 1 FROM inspections WHERE batch_id=? AND serial_id IS NULL '
        'AND status IN (?, ?) LIMIT 1',
        (batch_id,) + OPEN_STATUSES) is not None


def recompute_batch_quality(conn: Any, batch_id) -> Optional[str]:
    """按批内序列质量状态汇总批次状态；无可汇总序列时维持原值。"""
    if batch_id in (None, ''):
        return None
    serials = _rows(conn, 'SELECT quality_status FROM serial_numbers WHERE batch_id=?',
                    (batch_id,))
    if not serials:
        return None
    import meta.services.status_reducers  # noqa: F401 - 触发 quality_status reducer 注册
    from meta.core.status_projection import reduce_statuses
    status = reduce_statuses(
        [str(row[0] or 'unrestricted') for row in serials], 'quality_status')
    if batch_has_open_inspection(conn, batch_id):
        return status
    _exec(conn, 'UPDATE batches SET quality_status=? WHERE id=?', (status, batch_id))
    return status


def set_batch_serials_status(conn: Any, batch_id, status: str) -> None:
    """批内序列统一置状态；非 blocked 目标不回退已 block 的序列。"""
    if batch_id in (None, '') or status not in QUALITY_STATUSES:
        return
    if status == 'blocked':
        _exec(conn, 'UPDATE serial_numbers SET quality_status=? WHERE batch_id=?',
              ('blocked', batch_id))
        return
    _exec(conn,
          'UPDATE serial_numbers SET quality_status=? '
          "WHERE batch_id=? AND quality_status<>'blocked'", (status, batch_id))
