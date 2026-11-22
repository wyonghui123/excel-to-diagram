# -*- coding: utf-8 -*-
"""质量闸门与放行授权（P0）。

依据: docs/specs/spec-quality-inspection-p0-2026-11-21.md
      §17.13.5-b/c、§17.11.3（平台薄改）、§17.13.4（错误码）

口径:
  · 物料可用性唯一真源 = batches.quality_status / serial_numbers.quality_status。
  · 只有「领料 / 消耗 / 发货」需要 unrestricted；调拨、盘点、报废放行（FREE_PASS）。
  · inspection / blocked → unrestricted 必须有 accepted 检验证据，或 override_release 授权。
  · 服务只做断言，不改状态；状态迁移由 QualityInspectionService 写。
"""

from __future__ import annotations

import logging
from typing import Any, Mapping, Optional, Sequence

from meta.services.quality_decision import QualityError

logger = logging.getLogger(__name__)

#: 必须为 unrestricted 才能执行的动作
RELEASABLE_ONLY = frozenset({'issue', 'consume', 'ship'})
#: 不检查质量状态的动作（库内移动，状态保持）
FREE_PASS = frozenset({'transfer_out', 'transfer_in', 'count', 'scrap'})
#: 合法物料质量状态
QUALITY_STATUSES = ('unrestricted', 'inspection', 'blocked')
#: 授权理由最小长度
MIN_REASON_LEN = 5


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


def quality_status_of(conn: Any, *, batch_id=None, serial_id=None) -> str:
    """读取物料当前质量状态；不存在抛 QUALITY_NOT_FOUND。"""
    if batch_id not in (None, ''):
        row = _row(conn, 'SELECT quality_status FROM batches WHERE id=?', (batch_id,))
        if row is None:
            raise QualityError('QUALITY_NOT_FOUND', '批次不存在: {0!r}'.format(batch_id),
                               'batch_id')
        return str(row[0] or 'unrestricted')
    if serial_id not in (None, ''):
        row = _row(conn, 'SELECT quality_status FROM serial_numbers WHERE id=?',
                   (serial_id,))
        if row is None:
            raise QualityError('QUALITY_NOT_FOUND',
                               '序列号不存在: {0!r}'.format(serial_id), 'serial_id')
        return str(row[0] or 'unrestricted')
    return 'unrestricted'


def has_accepted_inspection(conn: Any, *, batch_id=None, serial_id=None) -> bool:
    """是否存在覆盖该批次/序列的 accepted 检验单（质量表未部署按不存在）。"""
    try:
        if batch_id not in (None, ''):
            return _row(conn,
                        "SELECT 1 FROM inspections WHERE batch_id=? "
                        "AND status='accepted' LIMIT 1", (batch_id,)) is not None
        if serial_id not in (None, ''):
            return _row(conn,
                        "SELECT 1 FROM inspections WHERE serial_id=? "
                        "AND status='accepted' LIMIT 1", (serial_id,)) is not None
    except Exception as exc:  # noqa: BLE001 - 老库/精简测试库无 inspections
        logger.debug('[quality] inspections 不可读，按无 accepted 处理: %s', exc)
    return False


def assert_quality_releasable(conn: Any, *, action: str,
                              batch_id=None, serial_id=None) -> None:
    """库存出库/投料前的质量断言。

    FREE_PASS 动作直接返回；RELEASABLE_ONLY 要求 unrestricted，
    其余未知动作按保守策略同样要求 unrestricted（避免漏网）。
    """
    code = str(action or '').strip().lower()
    if code in FREE_PASS:
        return
    status = quality_status_of(conn, batch_id=batch_id, serial_id=serial_id)
    if status == 'unrestricted':
        return
    raise QualityError(
        'QUALITY_HOLD',
        '物料质量状态为 {0}，不允许执行 {1}'.format(status, action or '-'),
        'quality_status',
        {'quality_status': status, 'action': action,
         'batch_id': batch_id, 'serial_id': serial_id})


def assert_status_transfer_allowed(conn: Any, from_status: str, to_status: str,
                                   reason: Optional[str] = None,
                                   user_id=None, *,
                                   batch_id=None, serial_id=None,
                                   has_override: bool = False) -> str:
    """状态变更单转「可用」前的授权断言；返回放行依据。

    规则:
      · to_status != unrestricted → 直接放行（冻结/检验中可自由收紧）
      · from_status == unrestricted → 无意义，放行
      · 有 accepted 检验 → 放行（evidence）
      · 否则必须有 override_release 授权且理由 ≥ 5 字
    """
    target = str(to_status or '').strip()
    source = str(from_status or '').strip()
    if target not in QUALITY_STATUSES:
        raise QualityError('QUALITY_STATE_INVALID',
                           '目标质量状态非法: {0!r}'.format(to_status), 'to_stock_status')
    if source not in QUALITY_STATUSES:
        raise QualityError('QUALITY_STATE_INVALID',
                           '原质量状态非法: {0!r}'.format(from_status), 'from_stock_status')
    if target != 'unrestricted' or source == 'unrestricted':
        return 'no_release_needed'
    if has_accepted_inspection(conn, batch_id=batch_id, serial_id=serial_id):
        return 'accepted_inspection'
    if not has_override:
        raise QualityError(
            'QUALITY_OVERRIDE_FORBIDDEN',
            '从 {0} 转为可用需要 quality_inspection:override_release 授权'.format(source),
            'to_stock_status',
            {'from_stock_status': source, 'to_stock_status': target})
    if len(str(reason or '').strip()) < MIN_REASON_LEN:
        raise QualityError(
            'QUALITY_OVERRIDE_REASON_REQUIRED',
            '强制放行必须填写至少 {0} 个字的理由'.format(MIN_REASON_LEN),
            'reason')
    return 'override'
