# -*- coding: utf-8 -*-
"""停发区域/承运商不可用配置服务（B2C P1 / §2.7 / G-DR-1..2）。

- 配置 CRUD + cancel（状态机唯一真源 delivery_restriction.yaml → apply_state）
- 匹配：按区域码/层级 + 承运商/服务码 + 生效期，输出 is_stop_ship_region /
  blocked_carrier_ids / delay_ship，供 route 规则条件字段与快递优选过滤
- 变更一律审计；变更触发在途重算/告警 task（不自动取消已发货单）
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from meta.core.state_action import apply_state
from meta.services.channel_common import (
    OmniError, as_int, create_exception_task, now, parse_date, rows,
    scoped_rows, tenant_id, transaction_scope, write_audit,
)

OBJECT_TYPE = 'delivery_restriction'
TABLE = 'delivery_restrictions'
EDITABLE = (
    'name', 'restriction_type', 'region_code', 'region_level', 'region_name',
    'carrier_id', 'service_code', 'valid_from', 'valid_to', 'reason',
)
RESTRICTION_TYPES = ('stop_ship', 'delay_ship', 'carrier_unavailable')
REGION_LEVELS = ('province', 'city', 'district', 'zip')


def _normalize_end(value: Optional[str]) -> str:
    text = str(value or '').strip()
    if len(text) == 10:
        return text + ' 23:59:59'
    return text


class DeliveryRestrictionService:
    TABLE = TABLE
    OBJECT_TYPE = OBJECT_TYPE

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------
    def get_restriction(self, restriction_id: int) -> Dict[str, Any]:
        found = scoped_rows(
            self.ds, 'SELECT * FROM delivery_restrictions WHERE id = ?',
            [as_int(restriction_id)], self.TABLE)
        if not found:
            raise OmniError('DELIVERY_RESTRICTION_NOT_FOUND',
                            '停发配置不存在: %s' % restriction_id,
                            {'id': restriction_id}, http_status=404)
        return found[0]

    def list_restrictions(self, status: Optional[str] = None,
                          restriction_type: Optional[str] = None,
                          region_code: Optional[str] = None,
                          carrier_id: Optional[int] = None
                          ) -> List[Dict[str, Any]]:
        sql = 'SELECT * FROM delivery_restrictions WHERE 1 = 1'
        params: List[Any] = []
        if status:
            sql += ' AND status = ?'
            params.append(status)
        if restriction_type:
            sql += ' AND restriction_type = ?'
            params.append(restriction_type)
        if region_code:
            sql += ' AND region_code = ?'
            params.append(region_code)
        if carrier_id:
            sql += ' AND carrier_id = ?'
            params.append(as_int(carrier_id))
        sql += ' ORDER BY id'
        return scoped_rows(self.ds, sql, params, self.TABLE)

    def _validate(self, data: Dict[str, Any]) -> None:
        rtype = str(data.get('restriction_type') or 'stop_ship')
        if rtype not in RESTRICTION_TYPES:
            raise OmniError('DELIVERY_RESTRICTION_TYPE_INVALID',
                            'restriction_type 不合法',
                            {'restriction_type': rtype,
                             'allowed': list(RESTRICTION_TYPES)})
        if not str(data.get('name') or '').strip():
            raise OmniError('DELIVERY_RESTRICTION_REQUIRED_FIELD',
                            'name 必填', {'field_name': 'name'})
        if not str(data.get('reason') or '').strip():
            raise OmniError('DELIVERY_RESTRICTION_REQUIRED_FIELD',
                            'reason 必填', {'field_name': 'reason'})
        region_code = str(data.get('region_code') or '').strip()
        carrier_id = as_int(data.get('carrier_id'))
        if not region_code and not carrier_id:
            raise OmniError('DELIVERY_RESTRICTION_SCOPE_REQUIRED',
                            'region_code 与 carrier_id 至少填一项（G-DR-1）',
                            {'field_name': 'region_code'})
        if rtype == 'carrier_unavailable' and not carrier_id:
            raise OmniError('DELIVERY_RESTRICTION_CARRIER_REQUIRED',
                            'carrier_unavailable 必须指定 carrier_id（G-DR-1）',
                            {'field_name': 'carrier_id'})
        level = str(data.get('region_level') or '').strip()
        if level and level not in REGION_LEVELS:
            raise OmniError('DELIVERY_RESTRICTION_REGION_LEVEL_INVALID',
                            'region_level 不合法',
                            {'region_level': level,
                             'allowed': list(REGION_LEVELS)})
        if region_code and not level:
            data['region_level'] = 'district'
        valid_from = parse_date(data.get('valid_from'))
        valid_to = parse_date(data.get('valid_to'))
        if not valid_from:
            raise OmniError('DELIVERY_RESTRICTION_REQUIRED_FIELD',
                            'valid_from 必填', {'field_name': 'valid_from'})
        if valid_to and str(valid_to) <= str(valid_from):
            raise OmniError('DELIVERY_RESTRICTION_VALIDITY_INVALID',
                            'valid_to 必须晚于 valid_from',
                            {'valid_from': valid_from, 'valid_to': valid_to})

    def _emit_recalc_task(self, record: Dict[str, Any], action: str,
                          actor: Any) -> Optional[str]:
        description = '%s 停发配置 %s（%s），请重算在途订单/快递优选，不自动取消已发货单' % (
            actor or 'system', action, record.get('name'))
        return create_exception_task(
            self.ds, '停发配置变更触发在途重算: %s' % record.get('name'),
            description, biz_type='delivery_restriction',
            biz_id=as_int(record.get('id')), priority='P1')

    def create_restriction(self, data: Dict[str, Any],
                           actor: Any = None) -> Dict[str, Any]:
        source = dict(data or {})
        source.setdefault('restriction_type', 'stop_ship')
        if source.get('status') not in (None, '', 'active'):
            raise OmniError('DELIVERY_RESTRICTION_STATUS_USE_ACTION',
                            '新建仅允许 active；取消请使用 cancel 动作',
                            {'status': source.get('status')})
        if not source.get('valid_from'):
            source['valid_from'] = now()
        self._validate(source)
        stamp = now()
        record = {field: source.get(field) for field in EDITABLE}
        record.update({
            'status': 'active',
            'created_by': str(actor or 'system'),
            'updated_by': str(actor or 'system'),
            'created_at': stamp, 'updated_at': stamp,
            'tenant_id': tenant_id(),
        })
        if not as_int(record.get('carrier_id')):
            record['carrier_id'] = None
        keys = list(record.keys())
        with transaction_scope(self.ds):
            cursor = self.ds.execute(
                'INSERT INTO delivery_restrictions (%s) VALUES (%s)'
                % (', '.join(keys), ', '.join('?' for _ in keys)),
                [record[key] for key in keys])
            restriction_id = as_int(getattr(cursor, 'lastrowid', 0))
            write_audit(self.ds, self.OBJECT_TYPE, restriction_id, 'create',
                        {}, record, actor)
            self._emit_recalc_task(
                dict(record, id=restriction_id), 'create', actor)
        return self.get_restriction(restriction_id)

    def update_restriction(self, restriction_id: int, data: Dict[str, Any],
                           actor: Any = None) -> Dict[str, Any]:
        existing = self.get_restriction(restriction_id)
        if str(existing.get('status')) == 'cancelled':
            raise OmniError('DELIVERY_RESTRICTION_CANCELLED',
                            '已取消配置不可修改，请新建替代',
                            {'id': restriction_id}, http_status=409)
        source = dict(data or {})
        if 'status' in source and \
                str(source.get('status')) != str(existing.get('status')):
            raise OmniError('DELIVERY_RESTRICTION_STATUS_USE_ACTION',
                            '状态变更请使用 cancel 动作',
                            {'status': source.get('status')})
        updates = {field: source[field] for field in EDITABLE if field in source}
        merged = dict(existing)
        merged.update(updates)
        self._validate(merged)
        old_region = existing.get('region_code')
        updates.update({'updated_by': str(actor or 'system'),
                        'updated_at': now()})
        set_clause = ', '.join('%s = ?' % key for key in updates)
        with transaction_scope(self.ds):
            self.ds.execute(
                'UPDATE delivery_restrictions SET %s WHERE id = ?' % set_clause,
                list(updates.values()) + [as_int(restriction_id)])
            write_audit(self.ds, self.OBJECT_TYPE, as_int(restriction_id),
                        'update', existing, updates, actor)
            if 'region_code' in updates and \
                    str(updates['region_code'] or '') != str(old_region or ''):
                write_audit(self.ds, self.OBJECT_TYPE, as_int(restriction_id),
                            'region_code_change',
                            {'region_code': old_region},
                            {'region_code': updates['region_code']}, actor)
            self._emit_recalc_task(
                self.get_restriction(restriction_id), 'update', actor)
        return self.get_restriction(restriction_id)

    def cancel_restriction(self, restriction_id: int,
                           actor: Any = None) -> Dict[str, Any]:
        existing = self.get_restriction(restriction_id)
        try:
            apply_state(
                self.ds, self.OBJECT_TYPE, self.TABLE, 'cancel',
                as_int(restriction_id), audit=False,
                extra_fields={'updated_at': now(),
                              'updated_by': str(actor or 'system')},
                record=existing)
        except Exception as exc:  # noqa: BLE001
            code = str(getattr(exc, 'code', '') or '')
            if 'TRANSITION' in code.upper() or 'CONFLICT' in code.upper():
                raise OmniError(
                    'DELIVERY_RESTRICTION_TRANSITION_INVALID',
                    '停发配置状态迁移不合法（当前 %s）' % existing.get('status'),
                    {'action': 'cancel', 'from': existing.get('status')},
                    http_status=409)
            raise
        updated = self.get_restriction(restriction_id)
        write_audit(self.ds, self.OBJECT_TYPE, as_int(restriction_id),
                    'cancel', existing, updated, actor)
        self._emit_recalc_task(updated, 'cancel', actor)
        return updated

    # ------------------------------------------------------------------
    # 匹配 / 过滤
    # ------------------------------------------------------------------
    def _active_rows(self, moment: Optional[str] = None) -> List[Dict[str, Any]]:
        moment = str(moment or now())
        day = parse_date(moment) or moment[:10]
        result = []
        for row in self.list_restrictions(status='active'):
            valid_from = str(row.get('valid_from') or '').strip()
            if len(valid_from) <= 10:
                if valid_from and valid_from > day:
                    continue
            elif valid_from > moment:
                continue
            valid_to = _normalize_end(row.get('valid_to'))
            if valid_to and valid_to < moment:
                continue
            result.append(row)
        return result

    @staticmethod
    def _region_match(restriction: Dict[str, Any],
                      receiver_region_code: Optional[str]) -> bool:
        code = str(restriction.get('region_code') or '').strip()
        if not code:
            return True
        if not str(receiver_region_code or '').strip():
            return False
        target = str(receiver_region_code).strip()
        if target == code:
            return True
        level = str(restriction.get('region_level') or 'district')
        if level == 'province' and len(code) >= 2:
            return target[:2] == code[:2]
        if level == 'city' and len(code) >= 4:
            return target[:4] == code[:4]
        if level == 'district' and len(code) >= 6:
            return target[:6] == code[:6]
        return False

    @staticmethod
    def _carrier_match(restriction: Dict[str, Any],
                       carrier_id: Optional[int]) -> bool:
        restricted_carrier = as_int(restriction.get('carrier_id'))
        if restricted_carrier and \
                restricted_carrier != as_int(carrier_id):
            return False
        return True

    def active_matches(self, receiver_region_code: Optional[str] = None,
                       moment: Optional[str] = None) -> List[Dict[str, Any]]:
        return [row for row in self._active_rows(moment)
                if self._region_match(row, receiver_region_code)]

    def is_stop_ship_region(self, receiver_region_code: Optional[str] = None,
                            moment: Optional[str] = None) -> bool:
        return any(
            str(row.get('restriction_type')) == 'stop_ship'
            for row in self.active_matches(receiver_region_code, moment))

    def blocked_carrier_ids(self, receiver_region_code: Optional[str] = None,
                            moment: Optional[str] = None,
                            carrier_ids: Optional[Iterable[int]] = None
                            ) -> List[int]:
        candidates = {as_int(x) for x in (carrier_ids or []) if as_int(x)}
        blocked = []
        for row in self.active_matches(receiver_region_code, moment):
            rtype = str(row.get('restriction_type') or '')
            carrier_id = as_int(row.get('carrier_id'))
            if rtype not in ('carrier_unavailable', 'stop_ship') or not carrier_id:
                continue
            if candidates and carrier_id not in candidates:
                continue
            if carrier_id not in blocked:
                blocked.append(carrier_id)
        return blocked

    def match(self, receiver_region_code: Optional[str] = None,
              carrier_id: Optional[int] = None,
              service_code: Optional[str] = None,
              moment: Optional[str] = None) -> Dict[str, Any]:
        moment = str(moment or now())
        region_rows = self.active_matches(receiver_region_code, moment)
        if service_code:
            compared = []
            for row in region_rows:
                row_service = str(row.get('service_code') or '').strip()
                if row_service and row_service != str(service_code).strip():
                    continue
                compared.append(row)
            region_rows = compared
        matched = [row for row in region_rows
                   if self._carrier_match(row, carrier_id)]
        stop_ship = any(str(row.get('restriction_type')) == 'stop_ship'
                        for row in region_rows)
        blocked = sorted({
            as_int(row.get('carrier_id'))
            for row in region_rows
            if str(row.get('restriction_type')) in (
                'carrier_unavailable', 'stop_ship')
            and as_int(row.get('carrier_id'))})
        delay = any(str(row.get('restriction_type')) == 'delay_ship'
                    for row in region_rows)
        is_blocked = stop_ship or (
            bool(as_int(carrier_id)) and as_int(carrier_id) in blocked)
        return {
            'moment': moment,
            'receiver_region_code': receiver_region_code,
            'carrier_id': as_int(carrier_id) or None,
            'is_stop_ship_region': stop_ship,
            'blocked_carrier_ids': blocked,
            'delay_ship': delay,
            'is_blocked': is_blocked,
            'matched_restriction_ids': [as_int(row.get('id'))
                                        for row in matched],
            'restrictions': matched,
        }

    def filter_carriers(self, carrier_ids: Iterable[int],
                        receiver_region_code: Optional[str] = None,
                        moment: Optional[str] = None,
                        create_task_on_empty: bool = False,
                        biz_id: Any = None) -> Dict[str, Any]:
        candidates = [as_int(x) for x in carrier_ids if as_int(x)]
        summary = self.match(receiver_region_code=receiver_region_code,
                             moment=moment)
        if summary['is_stop_ship_region']:
            allowed: List[int] = []
            blocked = list(candidates)
        else:
            blocked_set = set(summary['blocked_carrier_ids'])
            allowed = [cid for cid in candidates if cid not in blocked_set]
            blocked = [cid for cid in candidates if cid in blocked_set]
        result = {
            'is_stop_ship_region': summary['is_stop_ship_region'],
            'blocked_carrier_ids': summary['blocked_carrier_ids'],
            'delay_ship': summary['delay_ship'],
            'allowed': allowed,
            'blocked': blocked,
            'matched_restriction_ids': summary['matched_restriction_ids'],
            'fallback_task_id': None,
            'reason': None,
        }
        if not allowed:
            result['reason'] = ('STOP_SHIP_REGION'
                                if summary['is_stop_ship_region']
                                else 'NO_AVAILABLE_CARRIER')
            if create_task_on_empty:
                result['fallback_task_id'] = create_exception_task(
                    self.ds, '停发/无可用承运商兜底处理',
                    '候选承运商为空：%s（区域 %s）' % (
                        result['reason'], receiver_region_code),
                    biz_type='delivery_restriction', biz_id=biz_id,
                    priority='P1')
        return result

    def rule_context(self, receiver_region_code: Optional[str] = None,
                     carrier_id: Optional[int] = None,
                     service_code: Optional[str] = None,
                     moment: Optional[str] = None) -> Dict[str, Any]:
        """route 规则条件字段：is_stop_ship_region / blocked_carrier_ids 等。"""
        summary = self.match(
            receiver_region_code=receiver_region_code, carrier_id=carrier_id,
            service_code=service_code, moment=moment)
        return {
            'receiver_region_code': receiver_region_code,
            'carrier_id': as_int(carrier_id) or None,
            'service_code': service_code,
            'is_stop_ship_region': summary['is_stop_ship_region'],
            'blocked_carrier_ids': summary['blocked_carrier_ids'],
            'delay_ship': summary['delay_ship'],
            'is_blocked': summary['is_blocked'],
        }
