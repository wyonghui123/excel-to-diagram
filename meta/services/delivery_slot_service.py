# -*- coding: utf-8 -*-
"""配送时段容量守卫 —— OMS 统一架构 T08。

依据: docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md
      §2.7.21.9 D / §9.2.2 T08

口径:
  · `delivery_slots.capacity` 是时段容量唯一真源；`capacity = 0` 即黑名单。
  · `cutoff_at` 是截单时刻唯一真源（含准备时间），过期不再接受预约。
  · 扣减用单条条件 UPDATE（`reserved_qty + qty <= capacity`）完成，
    并发请求只有一个能命中，避免「先读后写」超卖。
  · reserved_qty 恒 >= 0；释放不得小于 0。
"""

from datetime import datetime
from typing import Any, Dict, Optional
from meta.core.coercion import now_str
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query

SLOT_TABLE = 'delivery_slots'


class DeliverySlotError(ValueError):
    """时段容量守卫拒绝写入。`field_name` / `rule` 供前端定位字段与规则。"""

    def __init__(self, message: str, field_name: str = '', rule: str = '',
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule
        self.details = details or {}


def _parse_dt(value: Any) -> Optional[datetime]:
    text = str(value or '').strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00')).replace(tzinfo=None)
    except ValueError:
        pass
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _qty(value: Any) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise DeliverySlotError('数量必须是数字：%s' % (value,),
                                field_name='qty', rule='DELIVERY_SLOT_QTY_INVALID')
    if number <= 0 or int(number) != number:
        raise DeliverySlotError('数量必须是正整数：%s' % (value,),
                                field_name='qty', rule='DELIVERY_SLOT_QTY_INVALID')
    return int(number)


class DeliverySlotService:
    """时段预约的 reserve / release 容量守卫。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 查询
    def available(self, slot_id: Any, qty: Any = 1,
                  at: Any = None) -> Dict[str, Any]:
        """返回时段余量与可预约判定（不写库）。"""
        amount = _qty(qty)
        slot = self._require_slot(slot_id)
        reason = self._blocked_reason(slot, at)
        capacity = int(slot.get('capacity') or 0)
        reserved = int(slot.get('reserved_qty') or 0)
        remaining = max(0, capacity - reserved)
        return {
            'slot_id': slot.get('id'),
            'capacity': capacity,
            'reserved_qty': reserved,
            'remaining': remaining,
            'bookable': reason == '' and remaining >= amount,
            'reason': reason,
        }

    # ------------------------------------------------------------------ 扣减
    def reserve(self, slot_id: Any, qty: Any = 1,
                at: Any = None) -> Dict[str, Any]:
        """占用时段容量；超额 / 黑名单 / 已截单均拒绝。"""
        amount = _qty(qty)
        slot = self._require_slot(slot_id)
        self._assert_bookable(slot, amount, at)
        cursor = tenant_scoped_execute(
            self.ds,
            'UPDATE %s SET reserved_qty = reserved_qty + ?, updated_at = ? '
            'WHERE id = ? AND capacity > 0 AND reserved_qty + ? <= capacity'
            % SLOT_TABLE,
            [amount, now_str(), slot_id, amount])
        if int(getattr(cursor, 'rowcount', 0) or 0) != 1:
            current = self._require_slot(slot_id)
            capacity = int(current.get('capacity') or 0)
            reserved = int(current.get('reserved_qty') or 0)
            raise DeliverySlotError(
                '时段容量不足：剩余 %s，需要 %s' % (max(0, capacity - reserved), amount),
                field_name='reserved_qty', rule='DELIVERY_SLOT_CAPACITY_EXCEEDED',
                details={'capacity': capacity, 'reserved_qty': reserved,
                         'requested': amount})
        return self.available(slot_id, amount, at)

    def release(self, slot_id: Any, qty: Any = 1,
                at: Any = None) -> Dict[str, Any]:
        """释放已占用的时段容量；释放量不得超过已预留。"""
        amount = _qty(qty)
        self._require_slot(slot_id)
        cursor = tenant_scoped_execute(
            self.ds,
            'UPDATE %s SET reserved_qty = reserved_qty - ?, updated_at = ? '
            'WHERE id = ? AND reserved_qty >= ?' % SLOT_TABLE,
            [amount, now_str(), slot_id, amount])
        if int(getattr(cursor, 'rowcount', 0) or 0) != 1:
            current = self._require_slot(slot_id)
            raise DeliverySlotError(
                '释放数量超过已预留：已预留 %s，释放 %s' % (
                    int(current.get('reserved_qty') or 0), amount),
                field_name='reserved_qty', rule='DELIVERY_SLOT_RELEASE_EXCEEDED',
                details={'reserved_qty': int(current.get('reserved_qty') or 0),
                         'requested': amount})
        return self.available(slot_id, amount, at)

    # ------------------------------------------------------------------ 内部
    def _require_slot(self, slot_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(
            self.ds, 'SELECT * FROM %s WHERE id = ?' % SLOT_TABLE, [slot_id])
        if not rows:
            raise DeliverySlotError('配送时段不存在: %s' % (slot_id,),
                                    field_name='delivery_slot_id',
                                    rule='DELIVERY_SLOT_NOT_FOUND')
        return rows[0]

    @staticmethod
    def _blocked_reason(slot: Dict[str, Any], at: Any = None) -> str:
        if int(slot.get('capacity') or 0) <= 0:
            return 'blacklisted'
        cutoff = _parse_dt(slot.get('cutoff_at'))
        moment = _parse_dt(at) if at is not None else datetime.now()
        if cutoff and moment and moment > cutoff:
            return 'cutoff_passed'
        return ''

    def _assert_bookable(self, slot: Dict[str, Any], amount: int,
                         at: Any = None) -> None:
        reason = self._blocked_reason(slot, at)
        if reason == 'blacklisted':
            raise DeliverySlotError(
                '时段已列入黑名单（容量 0），不接受预约',
                field_name='delivery_slot_id', rule='DELIVERY_SLOT_BLACKLISTED',
                details={'slot_id': slot.get('id')})
        if reason == 'cutoff_passed':
            raise DeliverySlotError(
                '已过截单时间 %s，不能预约该时段' % (slot.get('cutoff_at'),),
                field_name='cutoff_at', rule='DELIVERY_SLOT_CUTOFF_PASSED',
                details={'slot_id': slot.get('id'),
                         'cutoff_at': slot.get('cutoff_at')})
        capacity = int(slot.get('capacity') or 0)
        reserved = int(slot.get('reserved_qty') or 0)
        if capacity - reserved < amount:
            raise DeliverySlotError(
                '时段容量不足：剩余 %s，需要 %s' % (max(0, capacity - reserved), amount),
                field_name='reserved_qty', rule='DELIVERY_SLOT_CAPACITY_EXCEEDED',
                details={'capacity': capacity, 'reserved_qty': reserved,
                         'requested': amount})