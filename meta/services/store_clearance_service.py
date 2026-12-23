# -*- coding: utf-8 -*-
"""零售 D11 · R3 门店日清执行（D-R40 / D-R41）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §4.4.9 / §12.7.7（C）

口径:
  · **清货价格不落价目表**（D-R40）：执行时按行 ``discount_tiers`` 生成当日
    ``time_window_discount`` 促销实例（``promotions`` + ``promotion_rules`` +
    ``promotion_scopes``），编码 ``CLEAR-<store_id>-<business_date>-<line_no>``；
    时间窗 = 本营业日切点 → 次日切点（失效点复用营业日口径，不新写换算）。
  · **清货库存只生成调整单**（D-R41）：``inventory_adjustment``（类型 scrap，
    ``source_doc_type='store_stock_clearance'`` 的语义由原因码承载），
    本服务不写 ``inventory_balances``、不回写日清行数量。
  · 数量勾稽 ``qty_before = qty_cleared + qty_damaged`` 在服务层与守卫
    ``retail_clearance_apply`` 各校验一次（服务层是 SSOT，守卫只拦通用 CRUD）。
  · 单表状态机：``store_stock_clearances.status``，一个 ``_transition()``。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.coercion import as_int, as_json
from meta.core.tolerance import KIND_AMOUNT, epsilon
from meta.services.retail_audit import log_retail_event
from meta.services.retail_common import (
    RetailError, date_key, now, scoped_rows, tenant_id, transaction_scope,
)

CLEARANCE_TABLE = 'store_stock_clearances'
LINE_TABLE = 'store_stock_clearance_lines'
PROMOTION_TABLE = 'promotions'
RULE_TABLE = 'promotion_rules'
BINDING_TABLE = 'promotion_rule_bindings'
SCOPE_TABLE = 'promotion_scopes'
ADJUSTMENT_TABLE = 'inventory_adjustments'
ADJUSTMENT_LINE_TABLE = 'inventory_adjustment_lines'
ITEM_TABLE = 'items'

STATUS_DRAFT = 'draft'
STATUS_APPROVED = 'approved'
STATUS_EXECUTED = 'executed'
STATUS_CANCELLED = 'cancelled'

STATUSES = frozenset({
    STATUS_DRAFT, STATUS_APPROVED, STATUS_EXECUTED, STATUS_CANCELLED,
})

PROMOTION_CODE_PREFIX = 'CLEAR'
PROMOTION_CHANNEL = 'pos'
PROMOTION_ACTIVE = 'active'
RULE_TYPE_TIME_WINDOW = 'time_window_discount'
SCOPE_TYPE_STORE = 'store'
SCOPE_TYPE_ITEM = 'item'

ADJUSTMENT_TYPE = 'scrap'
ADJUSTMENT_REASON_CODE = 'store_clearance'

#: 数量勾稽容差 = 4 位小数最小单位（由 core.tolerance 派生，不写死字面量）。
QTY_TOLERANCE = float(epsilon(KIND_AMOUNT, 4, half=False))


def _cutoff_text(value: Any) -> str:
    """切点归一为 ``HH:MM``（非法 / 空值按 00:00，与营业日默认值一致）。"""
    text = str(value or '00:00').strip()
    return text[:5] if len(text) >= 5 else '00:00'


def _shift_minutes(moment: str, minutes: int) -> str:
    """``HH:MM`` + 分钟 → ``HH:MM``（跨日按 24h 取模）。"""
    base = datetime.strptime(moment, '%H:%M')
    shifted = base + timedelta(minutes=max(0, int(minutes)))
    return shifted.strftime('%H:%M')


def _tier_rows(value: Any) -> List[Dict[str, Any]]:
    """折价档位 JSON 列为对象或文本；只保留 dict 行，非法回落空列表。"""
    loaded = value if isinstance(value, list) else as_json(value, [])
    if not isinstance(loaded, list):
        return []
    return [row for row in loaded if isinstance(row, dict)]


class StoreClearanceService:
    """门店日清：审批后执行，生成促销实例与报损调整单。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读
    def get_clearance(self, clearance_id: Any) -> Optional[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds, 'SELECT * FROM store_stock_clearances WHERE id = ?',
            [clearance_id], CLEARANCE_TABLE)
        return rows[0] if rows else None

    def require_clearance(self, clearance_id: Any) -> Dict[str, Any]:
        clearance = self.get_clearance(clearance_id)
        if clearance is None:
            raise RetailError('CLEARANCE_NOT_FOUND',
                              '日清单不存在: %s' % clearance_id,
                              {'clearance_id': clearance_id})
        return clearance

    def list_lines(self, clearance_id: Any) -> List[Dict[str, Any]]:
        return scoped_rows(
            self.ds,
            'SELECT * FROM store_stock_clearance_lines '
            'WHERE store_stock_clearance_id = ? ORDER BY line_no ASC, id ASC',
            [clearance_id], LINE_TABLE)

    # --------------------------------------------------------------- 执行
    def apply(self, clearance_id: Any, payload: Dict[str, Any] = None,
              actor: Optional[str] = None) -> Dict[str, Any]:
        """执行日清：``approved → executed``（促销实例 + 报损调整单）。"""
        payload = dict(payload or {})
        clearance = self.require_clearance(clearance_id)
        status = str(clearance.get('status') or '').strip()
        if status == STATUS_EXECUTED:
            raise RetailError(
                'CLEARANCE_ALREADY_EXECUTED',
                '日清单 %s 已执行（executed 不可逆，更正走新清单）' % clearance_id,
                {'clearance_id': clearance_id, 'status': status})
        if status != STATUS_APPROVED:
            raise RetailError(
                'CLEARANCE_NOT_APPROVED',
                '日清单 %s 处于 %s，只有 approved 状态可执行'
                % (clearance_id, status),
                {'clearance_id': clearance_id, 'status': status})

        store_id = as_int(clearance.get('store_id'))
        business_date = date_key(clearance.get('business_date'))
        cutoff = _cutoff_text(clearance.get('cutoff_time'))
        lines = self.list_lines(clearance_id)
        if not lines:
            raise RetailError('CLEARANCE_LINES_REQUIRED',
                              '日清单 %s 没有明细行，不能执行' % clearance_id,
                              {'clearance_id': clearance_id})
        self._assert_lines(lines)

        valid_from = '%s %s' % (business_date, cutoff)
        next_day = (datetime.strptime(business_date, '%Y-%m-%d')
                    + timedelta(days=1)).date().isoformat()
        valid_to = '%s %s' % (next_day, cutoff)

        promotions: List[Dict[str, Any]] = []
        adjustment: Dict[str, Any] = {}
        with transaction_scope(self.ds):
            for line in lines:
                promotion = self._create_promotion(
                    store_id, business_date, valid_from, valid_to, line,
                    actor=actor)
                promotions.append(promotion)
            adjustment = self._create_adjustment(
                clearance, lines, actor=actor, reason=payload.get('reason'))
            self._transition(clearance_id, STATUS_EXECUTED, actor=actor)

        log_retail_event(
            self.ds, object_type='store_stock_clearance',
            object_id=clearance_id, action='apply', actor=actor,
            store_id=store_id,
            before={'status': STATUS_APPROVED},
            after={'status': STATUS_EXECUTED,
                   'promotion_ids': [row.get('id') for row in promotions],
                   'adjustment_id': adjustment.get('adjustment_id'),
                   'adjustment_no': adjustment.get('adjustment_no')},
            reason_code=str(payload.get('reason') or '') or None,
            extra={'line_count': len(lines)})
        return {
            'clearance': self.get_clearance(clearance_id) or {},
            'promotions': promotions,
            'adjustment_id': adjustment.get('adjustment_id'),
            'adjustment_no': adjustment.get('adjustment_no'),
        }

    # ---------------------------------------------------------------- 内部
    @staticmethod
    def _assert_lines(lines: List[Dict[str, Any]]) -> None:
        for line in lines:
            line_no = as_int(line.get('line_no'))
            before = float(line.get('qty_before') or 0.0)
            cleared = float(line.get('qty_cleared') or 0.0)
            damaged = float(line.get('qty_damaged') or 0.0)
            if cleared < 0 or damaged < 0:
                raise RetailError(
                    'CLEARANCE_QTY_INVALID',
                    '日清行 %s 数量不能为负（清零 %s / 报损 %s）'
                    % (line_no, cleared, damaged),
                    {'line_no': line_no})
            if abs(before - (cleared + damaged)) > QTY_TOLERANCE:
                raise RetailError(
                    'CLEARANCE_QTY_MISMATCH',
                    '日清行 %s 数量不勾稽：qty_before=%s ≠ qty_cleared+qty_damaged=%s'
                    % (line_no, before, cleared + damaged),
                    {'line_no': line_no, 'qty_before': before,
                     'qty_cleared': cleared, 'qty_damaged': damaged})
            if cleared + damaged <= 0:
                continue
            if not _tier_rows(line.get('discount_tiers')):
                raise RetailError(
                    'CLEARANCE_TIER_REQUIRED',
                    '日清行 %s 缺少折价档位 discount_tiers' % line_no,
                    {'line_no': line_no, 'field_name': 'discount_tiers'})
            if damaged > 0 and not str(line.get('disposal_mode') or '').strip():
                raise RetailError(
                    'CLEARANCE_DISPOSAL_REQUIRED',
                    '日清行 %s 报损数量大于 0，必须填写废弃方式' % line_no,
                    {'line_no': line_no, 'field_name': 'disposal_mode'})

    def _create_promotion(self, store_id: Any, business_date: str,
                          valid_from: str, valid_to: str,
                          line: Dict[str, Any],
                          actor: Optional[str] = None) -> Dict[str, Any]:
        """按行档位生成当日 time_window_discount 促销实例（D-R40）。"""
        line_no = as_int(line.get('line_no'))
        item_id = as_int(line.get('item_id'))
        code = '%s-%s-%s-%s' % (PROMOTION_CODE_PREFIX, store_id, business_date,
                                line_no)
        existing = scoped_rows(
            self.ds, 'SELECT * FROM promotions WHERE code = ?', [code],
            PROMOTION_TABLE)
        if existing:
            return existing[0]

        promotion_id = self.ds.insert(PROMOTION_TABLE, {
            'code': code,
            'name': '日清折价 %s 行%s' % (business_date, line_no),
            'channel': PROMOTION_CHANNEL,
            'status': PROMOTION_ACTIVE,
            'valid_from': valid_from,
            'valid_to': valid_to,
            'tenant_id': tenant_id(),
            'created_at': now(),
            'created_by': actor,
        })

        cutoff = valid_from[11:16]
        tiers = _tier_rows(line.get('discount_tiers'))
        for index, tier in enumerate(tiers):
            after_minutes = int(float(tier.get('after_minutes') or 0))
            percent = float(tier.get('discount_pct') or 0.0)
            if percent <= 0:
                continue
            window_from = _shift_minutes(cutoff, after_minutes)
            window_to = valid_to[11:16]
            if index + 1 < len(tiers):
                later = tiers[index + 1]
                window_to = _shift_minutes(
                    cutoff, int(float(later.get('after_minutes') or 0)))
            priority = 100 + index
            rule_id = self.ds.insert(RULE_TABLE, {
                'type': RULE_TYPE_TIME_WINDOW,
                'concurrency_mode': 'exclusive',
                'priority': priority,
                'condition': _dump({'time_window': {'from': window_from,
                                                    'to': window_to}}),
                'benefit': _dump({'percent': percent}),
                'params_schema_version': 'v1',
                'version': 1,
                'tenant_id': tenant_id(),
                'created_at': now(),
                'created_by': actor,
            })
            self.ds.insert(BINDING_TABLE, {
                'promotion_id': promotion_id,
                'promotion_rule_id': rule_id,
                'priority': priority,
                'status': 'active',
                'tenant_id': tenant_id(),
                'created_at': now(),
                'created_by': actor,
            })

        self.ds.insert(SCOPE_TABLE, {
            'promotion_id': promotion_id,
            'scope_type': SCOPE_TYPE_STORE,
            'scope_ref': str(store_id),
            'store_id': store_id,
            'tenant_id': tenant_id(),
            'created_at': now(),
            'created_by': actor,
        })
        self.ds.insert(SCOPE_TABLE, {
            'promotion_id': promotion_id,
            'scope_type': SCOPE_TYPE_ITEM,
            'scope_ref': str(item_id),
            'item_id': item_id,
            'tenant_id': tenant_id(),
            'created_at': now(),
            'created_by': actor,
        })
        return self.get_promotion(promotion_id)

    def get_promotion(self, promotion_id: Any) -> Dict[str, Any]:
        rows = scoped_rows(
            self.ds, 'SELECT * FROM promotions WHERE id = ?', [promotion_id],
            PROMOTION_TABLE)
        return rows[0] if rows else {}

    def _create_adjustment(self, clearance: Dict[str, Any],
                           lines: List[Dict[str, Any]],
                           actor: Optional[str] = None,
                           reason: Any = None) -> Dict[str, Any]:
        """报损调整单（草稿）：只生成单据，不直接改余额（D-R41）。

        只写 ``inventory_adjustments`` / ``inventory_adjustment_lines`` 两张既有表；
        过账仍由库存域 ``InventoryAdjustmentService.release/post`` 承担，
        本服务不复制库存口径、不碰 ``inventory_balances``。
        """
        from meta.services.inventory_document_sequence import next_document_no

        store_id = as_int(clearance.get('store_id'))
        location = self._load_store(store_id)
        org_id = as_int(location.get('org_id'))
        if not org_id:
            return {}
        rows = []
        for line in lines:
            qty = float(line.get('qty_cleared') or 0.0) + \
                float(line.get('qty_damaged') or 0.0)
            if qty <= 0:
                continue
            item_id = as_int(line.get('item_id'))
            rows.append({
                'item_id': item_id,
                'location_id': store_id,
                'uom_id': self._item_base_uom(item_id),
                'qty': qty,
                'batch_id': as_int(line.get('batch_id')) or None,
                'from_stock_status': 'unrestricted',
                'remark': '日清行 %s（%s）' % (line.get('line_no'),
                                              line.get('disposal_mode') or '-'),
            })
        if not rows:
            return {}

        posting_date = date_key(clearance.get('business_date')) or now()
        stamp = now()
        adjustment_no = next_document_no(
            self.ds, 'ADJ', posting_date, 'ADJ-{DATE:yyyymm}-{SEQ:6}')
        adjustment_id = self.ds.insert(ADJUSTMENT_TABLE, {
            'adjustment_no': adjustment_no,
            'adjustment_type': ADJUSTMENT_TYPE,
            'status': 'draft',
            'org_id': org_id,
            'location_id': store_id,
            'reason_code': ADJUSTMENT_REASON_CODE,
            'reason_text': str(reason or '门店日清报损 %s' % posting_date),
            'posting_date': posting_date,
            'created_at': stamp,
            'updated_at': stamp,
            'created_by': actor,
            'tenant_id': tenant_id(),
        })
        for index, row in enumerate(rows, start=1):
            row = dict(row)
            row.update({
                'adjustment_id': adjustment_id,
                'line_no': index,
                'created_at': stamp,
                'tenant_id': tenant_id(),
            })
            self.ds.insert(ADJUSTMENT_LINE_TABLE, row)
        return {'adjustment_id': adjustment_id, 'adjustment_no': adjustment_no}

    def _load_store(self, store_id: Any) -> Dict[str, Any]:
        rows = scoped_rows(
            self.ds, 'SELECT id, code, name, org_id FROM locations WHERE id = ?',
            [store_id], 'locations')
        return rows[0] if rows else {}

    def _item_base_uom(self, item_id: Any) -> Any:
        rows = scoped_rows(
            self.ds, 'SELECT base_uom FROM items WHERE id = ?', [item_id],
            ITEM_TABLE)
        return (rows[0] or {}).get('base_uom') if rows else None

    def _transition(self, clearance_id: Any, to_status: str,
                    actor: Optional[str] = None) -> Dict[str, Any]:
        clearance = self.require_clearance(clearance_id)
        current = str(clearance.get('status') or '').strip()
        if current == to_status:
            return clearance
        if current != STATUS_APPROVED:
            raise RetailError(
                'CLEARANCE_STATE_INVALID',
                '日清单 %s 处于 %s，不能转为 %s'
                % (clearance_id, current, to_status),
                {'clearance_id': clearance_id, 'status': current})
        self.ds.update(CLEARANCE_TABLE, clearance_id, {
            'status': to_status,
            'updated_by': actor,
        })
        return self.get_clearance(clearance_id) or {}


def _dump(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)


__all__ = (
    'StoreClearanceService', 'CLEARANCE_TABLE', 'LINE_TABLE', 'STATUSES',
    'STATUS_DRAFT', 'STATUS_APPROVED', 'STATUS_EXECUTED', 'STATUS_CANCELLED',
)
