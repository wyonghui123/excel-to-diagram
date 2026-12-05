# -*- coding: utf-8 -*-
"""批次写入服务 —— 建批与解析的唯一入口（SSOT: S5 / S7）。

口径:
  · 唯一建批入口 `create_or_get()`：按 (item_id, org_id, batch_no) 幂等；
    已存在直接返回既有记录，不覆盖既有 `qty`。
  · 校验复用 `BatchService.validate_batch`（只读校验器），不复制规则。
  · `qty` 是建批产出量快照，不是库存余额；库存事实 = `inventory_balances`。
  · 未显式给 `expiry_date` 时按 `derive_expiry(produced_at, shelf_life_days)` 派生。
  · `resolve()` 是 batch_no → 批次 的唯一解析入口；不吞异常、不静默降级。
"""

import logging
from datetime import datetime
from typing import Any, Dict, Optional

from meta.core.meta_repository import MetaRepository
from meta.core.metadata_resolver import MetadataResolver
from meta.core.batch_eligibility import derive_expiry
from meta.services.batch_service import (
    SOURCE_MANUAL, STATUS_PLANNED, QUALITY_UNRESTRICTED, BatchError,
    BatchService,
)

logger = logging.getLogger(__name__)

BATCH_TABLE = MetadataResolver.table_name('batch', 'batches')
ITEM_TABLE = MetadataResolver.table_name('item', 'items')

#: 可写入的批次列（白名单）
INSERT_COLUMNS = (
    'batch_no', 'item_id', 'org_id', 'status', 'quality_status', 'source',
    'qty', 'qty_uom_id', 'produced_at', 'expiry_date', 'parent_batch_id',
    'potency_pct', 'created_at', 'updated_at',
)


class BatchRequiredError(BatchError):
    """批次物料缺批号 / 批次（错误码 BATCH_REQUIRED）。"""

    def __init__(self, message: str, field_name: str = 'batch_no'):
        super().__init__(message, field_name=field_name, rule='BATCH_REQUIRED')


class BatchNotFoundError(BatchError):
    """指定批号查无批次（错误码 BATCH_NOT_FOUND）。"""

    def __init__(self, message: str, field_name: str = 'batch_no'):
        super().__init__(message, field_name=field_name, rule='BATCH_NOT_FOUND')


def _blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


def _as_int(value: Any) -> Optional[int]:
    if _blank(value):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class BatchWriteService:
    """批次写入（建批 / 解析）服务。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # 建批
    # ------------------------------------------------------------------
    def create_or_get(self, payload: Dict[str, Any],
                      *, old: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """幂等建批：已存在返回既有记录；否则校验后插入。"""
        data = dict(payload or {})
        previous = dict(old or {})
        item_id = _as_int(data.get('item_id') or previous.get('item_id'))
        org_id = _as_int(data.get('org_id') or previous.get('org_id'))
        batch_no = str(data.get('batch_no') or previous.get('batch_no') or '').strip()

        if _blank(data.get('qty_uom_id')) and item_id is not None:
            data['qty_uom_id'] = self.base_uom_id(item_id)
        if _blank(data.get('expiry_date')) and not _blank(data.get('produced_at')):
            data['expiry_date'] = self.derived_expiry(
                item_id, data.get('produced_at'))

        merged = BatchService(self.ds).validate_batch(data, previous or None)

        existing = self.find(item_id, org_id, batch_no)
        if existing:
            return existing

        row = {key: merged.get(key) for key in INSERT_COLUMNS
               if merged.get(key) is not None}
        row.setdefault('status', STATUS_PLANNED)
        row.setdefault('quality_status', QUALITY_UNRESTRICTED)
        row.setdefault('source', SOURCE_MANUAL)
        now = MetaRepository.now()
        row.setdefault('created_at', now)
        row.setdefault('updated_at', now)
        try:
            self.ds.insert(BATCH_TABLE, row)
        except Exception:  # noqa: BLE001 - 唯一键冲突转幂等重读
            existing = self.find(item_id, org_id, batch_no)
            if existing is None:
                raise
            return existing
        found = self.find(item_id, org_id, batch_no)
        if found is None:
            raise BatchError('批次写入后无法读取，请检查数据源。',
                             field_name='batch_no', rule='BATCH_WRITE_FAILED')
        return found

    # ------------------------------------------------------------------
    # 解析
    # ------------------------------------------------------------------
    def resolve(self, item_id: Any, org_id: Any,
                batch_no: Any) -> Optional[Dict[str, Any]]:
        """按 (item_id, org_id, batch_no) 解析批次；查无返回 None。"""
        return self.find(_as_int(item_id), _as_int(org_id), batch_no)

    def find(self, item_id: Any, org_id: Any,
             batch_no: Any) -> Optional[Dict[str, Any]]:
        if _blank(batch_no) or item_id is None or org_id is None:
            return None
        rows = self.ds.query(
            'SELECT * FROM %s WHERE item_id = ? AND org_id = ? '
            'AND batch_no = ? LIMIT 1' % BATCH_TABLE,
            [item_id, org_id, str(batch_no).strip()])
        return dict(rows[0]) if rows else None

    # ------------------------------------------------------------------
    # 主数据
    # ------------------------------------------------------------------
    def base_uom_id(self, item_id: Any) -> Optional[int]:
        """物料基本单位 id（items.base_uom）。"""
        item_id = _as_int(item_id)
        if item_id is None:
            return None
        try:
            rows = self.ds.query(
                'SELECT base_uom FROM %s WHERE id = ?' % ITEM_TABLE,
                [item_id])
        except Exception:  # noqa: BLE001 - 精简夹具缺列
            return None
        return _as_int(rows[0].get('base_uom')) if rows else None

    def shelf_life_days(self, item_id: Any) -> Optional[int]:
        item_id = _as_int(item_id)
        if item_id is None:
            return None
        try:
            rows = self.ds.query(
                'SELECT shelf_life_days FROM %s WHERE id = ?' % ITEM_TABLE,
                [item_id])
        except Exception:  # noqa: BLE001 - 精简夹具缺列
            return None
        return _as_int(rows[0].get('shelf_life_days')) if rows else None

    def derived_expiry(self, item_id: Any, produced_at: Any) -> Optional[str]:
        """按物料保质期派生效期（ISO 字符串）；无法派生返回 None。"""
        expiry = derive_expiry(produced_at, self.shelf_life_days(item_id))
        return expiry.isoformat() if expiry else None