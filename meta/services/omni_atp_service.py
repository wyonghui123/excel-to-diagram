# -*- coding: utf-8 -*-
"""全渠道 O1 · 四层库存 ATP 只读计算 + 软/硬锁生命周期。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §0.6 / §4.1 / §4.4 / §6.1

纪律（防超卖）:
  · ATP 公式本服务唯一实现；展示锁/安全缓冲只读预占，不再二次扣减 policy 数值；
  · 下单即软锁（peg_type=soft，TTL），支付/审核转硬锁（同事务释放软锁+建硬锁）；
  · 不足即拒绝（OMNI ATP_INSUFFICIENT），不静默超卖；返回值逐层可解释。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

from meta.services.omni_common import (
    OmniError, add_minutes, as_bool, as_float, as_int, dumps_json, now,
    parse_date, rows, scoped_rows, table_has_column, tenant_clause,
    tenant_id, today, transaction_scope,
)
from meta.services.omni_policy_service import OmniPolicyService

ACTIVE_RESERVATION_STATUSES = ('open', 'partially_fulfilled')
BUFFER_TYPES = ('stock_display', 'stock_safety')

DEFAULT_UOM_FALLBACK = 0


def _floor(value: float) -> float:
    if value <= 0:
        return 0.0
    return float(math.floor(value + 1e-9))


class OmniAtpService:
    """ATP 查询/校验 + 软锁、硬锁、到期与离线仲裁。"""

    def __init__(self, data_source, policy_service=None,
                 reservation_service=None):
        self.ds = data_source
        self.policy_service = policy_service or OmniPolicyService(
            data_source, reservation_service=reservation_service)
        self._reservation_service = reservation_service

    # ------------------------------------------------------------------
    # 内部依赖
    # ------------------------------------------------------------------
    def _reservation_api(self):
        if self._reservation_service is None:
            from meta.services.inventory_reservation_service import (
                InventoryReservationService,
            )
            self._reservation_service = InventoryReservationService(self.ds)
        return self._reservation_service

    def _base_uom(self, item_id: int) -> int:
        try:
            found = rows(self.ds, 'SELECT base_uom FROM items WHERE id = ?',
                         [item_id])
        except Exception:  # noqa: BLE001
            return DEFAULT_UOM_FALLBACK
        return as_int(found[0].get('base_uom')) if found else DEFAULT_UOM_FALLBACK

    def _location(self, location_id: int) -> Dict[str, Any]:
        found = rows(self.ds,
                     'SELECT id, org_id, status FROM locations WHERE id = ?',
                     [location_id])
        if not found:
            raise OmniError('ATP_LOCATION_NOT_FOUND',
                            '地点不存在: %s' % location_id,
                            {'location_id': location_id}, http_status=404)
        return found[0]

    def _profile(self, location_id: int) -> Optional[Dict[str, Any]]:
        found = scoped_rows(
            self.ds,
            'SELECT * FROM location_fulfillment_profiles '
            'WHERE location_id = ? ORDER BY id DESC LIMIT 1',
            [location_id], 'location_fulfillment_profiles')
        return found[0] if found else None

    # ------------------------------------------------------------------
    # 分层计数
    # ------------------------------------------------------------------
    def _on_hand(self, location_id: int, item_id: int) -> float:
        sql = ('SELECT COALESCE(SUM(qty_on_hand), 0) AS qty '
               'FROM inventory_balances WHERE location_id = ? AND item_id = ? '
               "AND stock_status = 'unrestricted'")
        params: List[Any] = [location_id, item_id]
        if table_has_column(self.ds, 'inventory_balances', 'stock_segment_type'):
            sql += " AND stock_segment_type = 'owned'"
        clause, extra = tenant_clause(self.ds, 'inventory_balances')
        found = rows(self.ds, sql + clause, params + extra)
        return as_float(found[0].get('qty')) if found else 0.0

    def _reservations(self, location_id: int, item_id: int, uom_id: int,
                      moment: str) -> Dict[str, Any]:
        sql = (
            'SELECT demand_object_type, peg_type, qty_reserved, qty_fulfilled '
            'FROM inventory_reservations WHERE location_id = ? AND item_id = ? '
            "AND status IN ('open', 'partially_fulfilled') "
            "AND (valid_to IS NULL OR valid_to = '' OR valid_to > ?)")
        params: List[Any] = [location_id, item_id, moment]
        if uom_id and table_has_column(self.ds, 'inventory_reservations',
                                       'uom_id'):
            sql += ' AND uom_id = ?'
            params.append(uom_id)
        clause, extra = tenant_clause(self.ds, 'inventory_reservations')
        found = rows(self.ds, sql + clause, params + extra)
        breakdown = {
            'stock_display': 0.0, 'stock_safety': 0.0,
            'soft': 0.0, 'hard': 0.0, 'other': 0.0,
        }
        total = 0.0
        for row in found:
            qty = max(0.0, as_float(row.get('qty_reserved')) -
                      as_float(row.get('qty_fulfilled')))
            total += qty
            demand = str(row.get('demand_object_type') or '')
            if demand in BUFFER_TYPES:
                breakdown[demand] += qty
            elif str(row.get('peg_type') or '') == 'hard':
                breakdown['hard'] += qty
            elif str(row.get('peg_type') or '') == 'soft':
                breakdown['soft'] += qty
            else:
                breakdown['other'] += qty
        return {'total': total, 'breakdown': breakdown}

    def _locks(self, location_id: int, item_id: int,
               on_hand: float) -> float:
        if not table_has_column(self.ds, 'inventory_locks', 'status'):
            return 0.0
        sql = (
            'SELECT qty FROM inventory_locks WHERE status = \'active\' '
            'AND (location_id = ? OR location_id IS NULL) '
            'AND (item_id = ? OR item_id IS NULL)')
        params: List[Any] = [location_id, item_id]
        clause, extra = tenant_clause(self.ds, 'inventory_locks')
        try:
            found = rows(self.ds, sql + clause, params + extra)
        except Exception:  # noqa: BLE001
            return 0.0
        locked = 0.0
        for row in found:
            if row.get('qty') is None:
                # 范围锁定（未定量）= 该范围全部在架量不可承诺
                locked = max(locked, on_hand)
            else:
                locked += as_float(row.get('qty'))
        return locked

    def _quota_remaining(self, resolved: Dict[str, Any], channel: str,
                         location_id: int, item_id: int,
                         category_id: Optional[int],
                         location_group_ids: Sequence[int],
                         moment: str) -> tuple:
        params = resolved['params']
        rule_id = as_int(params.get('allocation_rule_id'))
        rule = None
        if rule_id:
            found = scoped_rows(
                self.ds,
                'SELECT * FROM inventory_allocation_rules WHERE id = ?',
                [rule_id], 'inventory_allocation_rules')
            rule = found[0] if found else None
        else:
            candidates = scoped_rows(
                self.ds,
                'SELECT * FROM inventory_allocation_rules '
                'WHERE channel = ? ORDER BY priority, id',
                [channel], 'inventory_allocation_rules')
            day = parse_date(moment) or today()
            groups = [as_int(x) for x in (location_group_ids or [])]
            for row in candidates:
                if row.get('cap_qty') is None:
                    continue
                valid_from = parse_date(row.get('valid_from'))
                valid_to = parse_date(row.get('valid_to'))
                if valid_from and valid_from > day:
                    continue
                if valid_to and valid_to < day:
                    continue
                group = as_int(row.get('location_group_id'))
                if group and group not in groups:
                    continue
                level = str(row.get('scope_level') or '')
                scope_id = as_int(row.get('scope_id'))
                if level == 'channel':
                    pass
                elif level == 'item' and scope_id == as_int(item_id):
                    pass
                elif level == 'category' and scope_id and \
                        scope_id == as_int(category_id):
                    pass
                else:
                    continue
                rule = row
                break
        if not rule or rule.get('cap_qty') is None:
            return None, (as_int(rule.get('id')) if rule else None)
        cap = as_float(rule.get('cap_qty'))
        used = as_float(rule.get('used_qty'))
        return max(0.0, cap - used), as_int(rule.get('id'))

    # ------------------------------------------------------------------
    # ATP 计算（§4.1 唯一口径）
    # ------------------------------------------------------------------
    def compute_atp(self, location_id: int, item_id: int,
                    channel: str = 'retail', uom_id: Optional[int] = None,
                    category_id: Optional[int] = None,
                    location_group_ids: Sequence[int] = None,
                    listing_override: Dict[str, Any] = None,
                    on_date: Any = None, moment: str = None) -> Dict[str, Any]:
        location_id = as_int(location_id)
        item_id = as_int(item_id)
        if not location_id or not item_id:
            raise OmniError('ATP_SCOPE_REQUIRED', 'ATP 需要 location_id 与 item_id',
                            {'location_id': location_id, 'item_id': item_id})
        location = self._location(location_id)
        moment = moment or now()
        day = parse_date(on_date) or moment[:10]
        resolved = self.policy_service.resolve_policy(
            channel=channel, location_id=location_id,
            location_group_ids=location_group_ids, item_id=item_id,
            category_id=category_id, on_date=day,
            include_profile_default=False)
        params = resolved['params']
        profile = resolved.get('profile') or self._profile(location_id)

        uom = as_int(uom_id) or self._base_uom(item_id)
        on_hand = self._on_hand(location_id, item_id)
        resv = self._reservations(location_id, item_id, uom, moment)
        reserved_active = resv['total']
        locked_active = self._locks(location_id, item_id, on_hand)
        atp_base = max(0.0, on_hand - reserved_active - locked_active)
        sellable_ratio = params.get('sellable_ratio')
        ratio = 1.0 if sellable_ratio is None else as_float(sellable_ratio, 1.0)
        atp_sellable = _floor(atp_base * ratio)
        quota_remaining, allocation_rule_id = self._quota_remaining(
            resolved, channel, location_id, item_id, category_id,
            location_group_ids or [], moment)
        if quota_remaining is None:
            atp_channel = atp_sellable
        else:
            atp_channel = min(atp_sellable, quota_remaining)
        sync_buffer = as_float(params.get('sync_buffer_qty'), 0.0)
        atp_report_channel = max(0.0, atp_channel - sync_buffer)

        # listing_override（B2C channel_listing 单一口径）
        listing = dict(listing_override or {})
        listing_safety = max(0.0, as_float(listing.get('safety_stock_buffer'), 0.0))
        platform_report_qty = max(0.0, atp_report_channel - listing_safety)
        threshold_raw = listing.get('off_shelf_threshold')
        threshold = threshold_raw if threshold_raw is not None \
            else params.get('off_shelf_threshold_qty')
        off_shelf = False
        if threshold is not None:
            off_shelf = platform_report_qty < as_float(threshold, 0.0)
        virtual_applied = False
        if str(listing.get('stock_sync_mode') or '') == 'fixed_virtual':
            presale_flag = listing.get('is_pre_sale',
                                       listing.get('is_presale'))
            if presale_flag is not None and not as_bool(presale_flag):
                raise OmniError('VIRTUAL_STOCK_NOT_ALLOWED',
                                'fixed_virtual 仅预售类目可用',
                                {'is_pre_sale': presale_flag})
            approval_ok = bool(listing.get('fixed_virtual_approval_approved')
                               or listing.get('approval_valid'))
            approval_id = as_int(listing.get('fixed_virtual_approval_id'))
            if not approval_ok and approval_id and \
                    table_has_column(self.ds, 'approvals', 'status'):
                try:
                    found = rows(
                        self.ds,
                        'SELECT status FROM approvals WHERE id = ?',
                        [approval_id])
                    approval_ok = bool(found and str(
                        found[0].get('status') or '').lower() == 'approved')
                except Exception:  # noqa: BLE001
                    approval_ok = False
            if not approval_ok:
                raise OmniError('VIRTUAL_STOCK_NOT_ALLOWED',
                                'fixed_virtual 需要已批准的审批引用',
                                {'fixed_virtual_approval_id': approval_id})
            virtual_qty = listing.get('virtual_stock_qty')
            if virtual_qty is None or as_float(virtual_qty) < 0:
                raise OmniError('VIRTUAL_STOCK_NOT_ALLOWED',
                                'fixed_virtual 需要有效的 virtual_stock_qty',
                                {'virtual_stock_qty': virtual_qty})
            platform_report_qty = min(
                platform_report_qty, as_float(virtual_qty))
            virtual_applied = True

        reason = None
        profile_reason = None
        if profile is not None:
            profile_status = str(profile.get('status') or 'active')
            share_policy = str(profile.get('share_policy') or 'excluded')
            effective_from = parse_date(profile.get('effective_from'))
            effective_to = parse_date(profile.get('effective_to'))
            if profile_status == 'paused':
                profile_reason = 'PROFILE_PAUSED'
            elif profile_status == 'disabled':
                profile_reason = 'PROFILE_DISABLED'
            elif share_policy != 'shared':
                profile_reason = 'PROFILE_NOT_SHARED'
            elif effective_from and effective_from > day:
                profile_reason = 'PROFILE_OUT_OF_EFFECTIVE'
            elif effective_to and effective_to < day:
                profile_reason = 'PROFILE_OUT_OF_EFFECTIVE'
        if profile_reason:
            atp_base = 0.0
            atp_sellable = 0.0
            atp_channel = 0.0
            atp_report_channel = 0.0
            platform_report_qty = 0.0
            reason = profile_reason
        else:
            if on_hand <= 0:
                reason = 'NO_STOCK'
            elif atp_base <= 0:
                reason = 'ALL_RESERVED_OR_LOCKED'
            elif atp_sellable <= 0:
                reason = 'SELLABLE_RATIO_ZERO'
            elif quota_remaining is not None and quota_remaining <= 0:
                reason = 'QUOTA_EXHAUSTED'
            elif atp_report_channel <= 0:
                reason = 'SYNC_BUFFER_ZERO'

        return {
            'tenant_id': tenant_id(),
            'channel': channel,
            'location_id': location_id,
            'item_id': item_id,
            'uom_id': uom,
            'as_of': moment,
            'atp_version': resolved.get('atp_version'),
            'on_hand': on_hand,
            'reserved_active': reserved_active,
            'reserved_breakdown': resv['breakdown'],
            'display_lock': resv['breakdown']['stock_display'],
            'safety_buffer': resv['breakdown']['stock_safety'],
            'locked_active': locked_active,
            'atp_base': atp_base,
            'sellable_ratio': ratio,
            'atp_sellable': atp_sellable,
            'quota_remaining': quota_remaining,
            'allocation_rule_id': allocation_rule_id,
            'atp_channel': atp_channel,
            'sync_buffer_qty': sync_buffer,
            'atp_report_channel': atp_report_channel,
            'platform_report_qty': platform_report_qty,
            'off_shelf_threshold': (as_float(threshold, 0.0)
                                    if threshold is not None else None),
            'off_shelf': off_shelf,
            'virtual_applied': virtual_applied,
            'atp': atp_channel,
            'reason': reason,
            'policy': {
                'resolved': resolved.get('resolved'),
                'matched_policy_ids': [
                    item['id'] for item in resolved.get('matched_policies', [])],
                'params': {key: params.get(key) for key in (
                    'display_lock_qty', 'display_lock_ratio',
                    'safety_buffer_qty', 'safety_buffer_ratio',
                    'safety_buffer_days', 'sellable_ratio',
                    'sync_buffer_qty', 'off_shelf_threshold_qty',
                    'soft_lock_ttl_minutes')},
            },
            'profile_status': (profile or {}).get('status'),
            'share_policy': (profile or {}).get('share_policy'),
            'location_status': location.get('status'),
        }

    def query(self, items: Sequence[Any], **kwargs) -> List[Dict[str, Any]]:
        """批量 ATP 查询（≤200 行）；items 支持 dict 或 (location_id, item_id)。"""
        if len(items or []) > 200:
            raise OmniError('ATP_BATCH_LIMIT_EXCEEDED',
                            'ATP 批量查询最多 200 行', {'count': len(items)})
        results: List[Dict[str, Any]] = []
        for entry in items:
            if isinstance(entry, dict):
                args = dict(kwargs)
                args.update(entry)
                results.append(self.compute_atp(**args))
            else:
                loc_id, item_id = entry[0], entry[1]
                results.append(self.compute_atp(
                    location_id=loc_id, item_id=item_id, **kwargs))
        return results

    def check_availability(self, location_id: int, item_id: int, qty: float,
                           **kwargs) -> Dict[str, Any]:
        """不足即拒绝（不静默超卖）。"""
        needed = as_float(qty)
        result = self.compute_atp(location_id, item_id, **kwargs)
        if needed <= 0:
            raise OmniError('ATP_QTY_INVALID', '需求量必须大于 0',
                            {'qty': qty}, http_status=400)
        if result['atp'] + 1e-9 < needed:
            raise OmniError(
                'ATP_INSUFFICIENT', '可承诺量不足（不足即拒绝）',
                {'requested': needed, 'atp': result['atp'],
                 'reason': result.get('reason'), 'breakdown': result},
                http_status=409)
        result['requested'] = needed
        return result

    # ------------------------------------------------------------------
    # 软锁 / 硬锁 / 到期 / 取消（§4.4）
    # ------------------------------------------------------------------
    def _find_reservation(self, **filters) -> Optional[Dict[str, Any]]:
        if not filters:
            return None
        where = ' AND '.join('%s = ?' % key for key in filters)
        found = rows(
            self.ds,
            'SELECT * FROM inventory_reservations WHERE ' + where +
            ' ORDER BY id DESC LIMIT 1',
            list(filters.values()))
        return found[0] if found else None

    def create_soft_lock(self, location_id: int, item_id: int, qty: float,
                         org_id: Optional[int] = None,
                         uom_id: Optional[int] = None,
                         channel: str = 'retail',
                         order_id: Optional[int] = None,
                         line_id: Optional[int] = None,
                         reservation_key: str = None,
                         ttl_minutes: Optional[int] = None,
                         batch_id: Optional[int] = None,
                         source_doc_type: str = 'sales_order',
                         category_id: Optional[int] = None,
                         listing_override: Dict[str, Any] = None,
                         actor: str = None) -> Dict[str, Any]:
        """提交订单生成软锁（幂等 key；ATP 不足即拒绝）。"""
        location_id = as_int(location_id)
        item_id = as_int(item_id)
        needed = as_float(qty)
        if needed <= 0:
            raise OmniError('OMNI_LOCK_QTY_INVALID', '锁定数量必须大于 0',
                            {'qty': qty}, http_status=400)
        location = self._location(location_id)
        resolved = self.policy_service.resolve_policy(
            channel=channel, location_id=location_id, item_id=item_id,
            category_id=category_id)
        ttl = as_int(ttl_minutes) or as_int(
            resolved['params'].get('soft_lock_ttl_minutes'), 30)
        if not reservation_key:
            if order_id and line_id:
                reservation_key = 'order:%s:line:%s' % (order_id, line_id)
            else:
                raise OmniError('OMNI_LOCK_KEY_REQUIRED',
                                '软锁需要 reservation_key 或 order_id+line_id',
                                {'order_id': order_id, 'line_id': line_id})
        existing = self._find_reservation(reservation_key=reservation_key)
        if existing and existing.get('status') in ACTIVE_RESERVATION_STATUSES:
            existing_qty = max(0.0, as_float(existing.get('qty_reserved')) -
                               as_float(existing.get('qty_fulfilled')))
            if needed <= existing_qty + 1e-9:
                atp = self.compute_atp(
                    location_id, item_id, channel=channel, uom_id=existing.get('uom_id'),
                    category_id=category_id, listing_override=listing_override)
                return {'reservation': existing, 'atp': atp,
                        'ttl_minutes': ttl, 'created': False,
                        'idempotent': True}
            # 同 key 增量：仅校验增量部分
            atp = self.compute_atp(
                location_id, item_id, channel=channel, uom_id=existing.get('uom_id'),
                category_id=category_id, listing_override=listing_override)
            if atp['atp'] + existing_qty + 1e-9 < needed:
                raise OmniError(
                    'ATP_INSUFFICIENT', '可承诺量不足（不足即拒绝）',
                    {'requested': needed, 'atp': atp['atp'],
                     'existing_qty': existing_qty,
                     'reason': atp.get('reason'), 'breakdown': atp},
                    http_status=409)
        else:
            atp = self.compute_atp(
                location_id, item_id, channel=channel,
                uom_id=uom_id, category_id=category_id,
                listing_override=listing_override)
            if atp['atp'] + 1e-9 < needed:
                raise OmniError(
                    'ATP_INSUFFICIENT', '可承诺量不足（不足即拒绝）',
                    {'requested': needed, 'atp': atp['atp'],
                     'reason': atp.get('reason'), 'breakdown': atp},
                    http_status=409)
        uom = as_int(uom_id) or as_int(
            existing.get('uom_id') if existing else 0) or self._base_uom(item_id)
        if not uom:
            raise OmniError('OMNI_UOM_REQUIRED', '缺少物料基本单位',
                            {'item_id': item_id})
        demand_object_id = as_int(line_id) or as_int(order_id) or location_id
        payload = {
            'reservation_key': reservation_key,
            'org_id': as_int(org_id) or as_int(location.get('org_id')),
            'item_id': item_id,
            'uom_id': uom,
            'location_id': location_id,
            'batch_id': as_int(batch_id) or None,
            'demand_object_type': 'sales_order_line',
            'demand_object_id': demand_object_id,
            'demand_line_id': as_int(line_id),
            'qty_reserved': needed,
            'peg_type': 'soft',
            'valid_to': add_minutes(minutes=ttl),
            'source_doc_type': source_doc_type,
            'source_doc_id': as_int(order_id) or None,
            'source_line_id': as_int(line_id) or None,
            'created_by': actor,
            'remark': '全渠道软锁 TTL=%s 分钟' % ttl,
        }
        result = self._reservation_api().sync_reservation(payload)
        return {'reservation': result.get('reservation'),
                'atp': atp, 'ttl_minutes': ttl,
                'created': bool(result.get('created')),
                'idempotent': not result.get('created', False)}

    def convert_soft_to_hard(self, soft_reservation_id: int,
                             fulfillment_line_id: Optional[int] = None,
                             reservation_key: str = None,
                             actor: str = None) -> Dict[str, Any]:
        """支付/审核通过：同事务释放软锁 + 建硬锁（幂等）。"""
        found = rows(
            self.ds,
            'SELECT * FROM inventory_reservations WHERE id = ?',
            [as_int(soft_reservation_id)])
        if not found:
            raise OmniError('OMNI_LOCK_NOT_FOUND',
                            '软锁不存在: %s' % soft_reservation_id,
                            {'reservation_id': soft_reservation_id},
                            http_status=404)
        soft = found[0]
        if str(soft.get('peg_type') or '') != 'soft':
            raise OmniError('OMNI_LOCK_STATE_INVALID', '仅软锁可转硬锁',
                            {'reservation_id': soft_reservation_id,
                             'peg_type': soft.get('peg_type')})
        fol_id = as_int(fulfillment_line_id) or as_int(soft.get('demand_object_id'))
        hard_key = reservation_key or (
            'fol:%s' % fol_id if fulfillment_line_id
            else '%s:hard' % str(soft.get('reservation_key') or soft.get('id')))
        existing_hard = self._find_reservation(reservation_key=hard_key)
        if existing_hard and existing_hard.get('status') in ACTIVE_RESERVATION_STATUSES:
            return {'soft': soft, 'hard': existing_hard, 'converted': True,
                    'idempotent': True}
        remaining = max(0.0, as_float(soft.get('qty_reserved')) -
                        as_float(soft.get('qty_fulfilled')))
        if remaining <= 0:
            raise OmniError('OMNI_LOCK_STATE_INVALID', '软锁剩余可转数量为 0',
                            {'reservation_id': soft_reservation_id})
        payload = {
            'reservation_key': hard_key,
            'org_id': as_int(soft.get('org_id')),
            'item_id': as_int(soft.get('item_id')),
            'uom_id': as_int(soft.get('uom_id')),
            'location_id': as_int(soft.get('location_id')),
            'batch_id': as_int(soft.get('batch_id')) or None,
            'demand_object_type': 'fulfillment_line',
            'demand_object_id': fol_id or as_int(soft.get('demand_object_id')) or 1,
            'demand_line_id': as_int(soft.get('demand_line_id')),
            'qty_reserved': remaining,
            'peg_type': 'hard',
            'valid_to': None,
            'source_doc_type': 'fulfillment_order',
            'source_doc_id': fol_id or None,
            'source_line_id': fol_id or None,
            'created_by': actor,
            'remark': '由软锁 %s 转硬锁' % soft.get('id'),
        }
        service = self._reservation_api()
        with transaction_scope(self.ds):
            if soft.get('status') in ACTIVE_RESERVATION_STATUSES:
                service.release_reservation(
                    as_int(soft.get('id')),
                    reason='软锁转硬锁（同事务释放）')
            created = service.sync_reservation(payload)
        return {'soft': self._find_reservation_by_id(as_int(soft.get('id'))),
                'hard': created.get('reservation'),
                'converted': True, 'idempotent': False}

    def _find_reservation_by_id(self, reservation_id: int) -> Optional[Dict[str, Any]]:
        found = rows(
            self.ds,
            'SELECT * FROM inventory_reservations WHERE id = ?',
            [as_int(reservation_id)])
        return found[0] if found else None

    def expire_soft_locks(self, moment: str = None) -> Dict[str, Any]:
        """到期释放软锁（hard 不随 TTL 丢弃）；幂等。"""
        service = self._reservation_api()
        expired = service.expire_reservations(moment or now())
        return {'expired': as_int(expired), 'as_of': moment or now()}

    def cancel_lock(self, reservation_id: int, reason: str = 'cancelled') -> Dict[str, Any]:
        service = self._reservation_api()
        try:
            updated = service.release_reservation(as_int(reservation_id), reason)
        except Exception as exc:
            code = getattr(exc, 'code', None)
            raise OmniError(
                code or 'OMNI_LOCK_CANCEL_FAILED',
                str(exc), {'reservation_id': reservation_id},
                http_status=404 if code == 'INV_RESERVATION_NOT_FOUND' else 400)
        return {'reservation': updated}

    # ------------------------------------------------------------------
    # 离线仲裁（§4.4）
    # ------------------------------------------------------------------
    def arbitrate_offline_conflict(self, location_id: int, item_id: int,
                                   qty: float, occurred_at: str = None,
                                   order_id: Optional[int] = None,
                                   line_id: Optional[int] = None) -> Dict[str, Any]:
        location_id = as_int(location_id)
        item_id = as_int(item_id)
        resolved = self.policy_service.resolve_policy(
            channel='retail', location_id=location_id, item_id=item_id)
        offline_priority = as_bool(
            resolved['params'].get('is_offline_priority'), True)
        clause, extra = tenant_clause(self.ds, 'inventory_reservations')
        moment = now()
        hard = rows(
            self.ds,
            'SELECT id FROM inventory_reservations WHERE location_id = ? '
            'AND item_id = ? AND peg_type = \'hard\' AND status IN '
            "('open', 'partially_fulfilled')" + clause,
            [location_id, item_id] + extra)
        if hard:
            return {'conflict': 'HARD_LOCK', 'requires_task': True,
                    'hard_reservation_ids': [as_int(x.get('id')) for x in hard],
                    'released_soft_ids': [], 'offline_priority': offline_priority}
        if not offline_priority:
            return {'conflict': 'OFFLINE_PRIORITY_DISABLED',
                    'requires_task': True, 'hard_reservation_ids': [],
                    'released_soft_ids': [], 'offline_priority': False}
        soft = rows(
            self.ds,
            'SELECT id, reservation_key FROM inventory_reservations '
            'WHERE location_id = ? AND item_id = ? AND peg_type = \'soft\' '
            "AND status IN ('open', 'partially_fulfilled') "
            "AND demand_object_type = 'sales_order_line'" + clause,
            [location_id, item_id] + extra)
        released = []
        service = self._reservation_api()
        with transaction_scope(self.ds):
            for row in soft:
                service.release_reservation(
                    as_int(row.get('id')),
                    reason='离线成交优先释放线上软锁 occurred_at=%s' %
                    (occurred_at or moment))
                released.append(as_int(row.get('id')))
            trace = 'offline:%s:%s:%s' % (
                location_id, item_id, occurred_at or order_id or moment)
            try:
                self.policy_service.log_rule_hit(
                    0, 0, 'redispatch', 'sales_order',
                    as_int(order_id) or location_id, as_int(line_id) or None,
                    trace, True, 'applied',
                    {'event': 'offline_conflict', 'released_soft_ids': released,
                     'location_id': location_id, 'item_id': item_id,
                     'qty': as_float(qty), 'occurred_at': occurred_at or moment},
                    decided_at=moment)
            except Exception:  # noqa: BLE001 - 命中日志缺失不阻断仲裁
                pass
        return {'conflict': None, 'requires_task': False,
                'hard_reservation_ids': [], 'released_soft_ids': released,
                'offline_priority': True}
