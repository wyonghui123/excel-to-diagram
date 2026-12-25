# -*- coding: utf-8 -*-
"""全渠道 O1 · 门店履约档案 CRUD / 动作 / 守卫 / 审计。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §2.2 / §5.1 / §11.4

口径:
  · 组织范围 = 数据范围（allowed_org_ids 传入时强制校验，越权 403）；
  · 状态机唯一真源 = YAML transitions（apply_state 执行）；
  · G-LFP-1..4 与 YAML guards 同一规则，服务层前置校验后落库；
  · 写操作留审计（audit_logs 可用时写入）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.state_action import apply_state
from meta.services.omni_common import (
    OmniError, as_bool, as_float, as_int, dumps_json, loads_json, now,
    parse_date, rows, scoped_rows, table_has_column, today, transaction_scope,
)

BOOL_ALIASES = {
    'ship_from_store_enabled': 'is_ship_from_store_enabled',
    'bopis_enabled': 'is_bopis_enabled',
    'curbside_enabled': 'is_curbside_enabled',
    'instant_delivery_enabled': 'is_instant_delivery_enabled',
    'return_center_enabled': 'is_return_center_enabled',
    'exchange_receive_enabled': 'is_exchange_receive_enabled',
}
BOOL_FIELDS = tuple(BOOL_ALIASES.values())
OWNERSHIP_TYPES = ('direct', 'franchise', 'consignment', 'agency')
SHARE_POLICIES = ('shared', 'excluded', 'display_only')
from meta.generated.state_codes import states_of as _states_of
STATUSES = _states_of('location_fulfillment_profile')
ACTIONS = ('pause', 'resume', 'disable', 'enable')

EDITABLE_FIELDS = (
    'org_id', 'location_id', 'ownership_type', 'share_policy',
    'pause_reason', 'is_ship_from_store_enabled', 'is_bopis_enabled',
    'is_curbside_enabled', 'is_instant_delivery_enabled',
    'is_return_center_enabled', 'is_exchange_receive_enabled',
    'cutoff_time', 'handling_time_minutes', 'daily_capacity_qty',
    'max_open_orders', 'default_display_lock_qty',
    'default_safety_buffer_qty', 'return_to_location_id',
    'return_address_id', 'default_carrier_id', 'priority',
    'effective_from', 'effective_to', 'remark',
)
INT_FIELDS = ('org_id', 'location_id', 'handling_time_minutes',
              'daily_capacity_qty', 'max_open_orders',
              'return_to_location_id', 'return_address_id',
              'default_carrier_id', 'priority')
NUMBER_FIELDS = ('default_display_lock_qty', 'default_safety_buffer_qty')


def normalize_profile_input(data: Dict[str, Any]) -> Dict[str, Any]:
    """兼容规格字段别名（无 is_ 前缀）→ YAML 列名。"""
    source = dict(data or {})
    normalized: Dict[str, Any] = {}
    for key, value in source.items():
        target = BOOL_ALIASES.get(key, key)
        if target in EDITABLE_FIELDS or target == 'status':
            normalized[target] = value
    for field in BOOL_FIELDS:
        if field in normalized:
            normalized[field] = as_bool(normalized[field])
    for field in INT_FIELDS:
        if field in normalized and normalized[field] not in (None, ''):
            normalized[field] = as_int(normalized[field])
    for field in NUMBER_FIELDS:
        if field in normalized and normalized[field] not in (None, ''):
            normalized[field] = as_float(normalized[field])
    return normalized


class OmniProfileService:
    """location_fulfillment_profile 服务（1:1 门店）。"""

    TABLE = 'location_fulfillment_profiles'
    OBJECT_TYPE = 'location_fulfillment_profile'

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def _scope_check(self, org_id: int, allowed_org_ids: Optional[Iterable[int]]):
        if allowed_org_ids is None:
            return
        allowed = {as_int(x) for x in allowed_org_ids}
        if allowed and as_int(org_id) not in allowed:
            raise OmniError('OMNI_DATA_SCOPE_DENIED',
                            '超出可管理组织数据范围',
                            {'org_id': as_int(org_id),
                             'allowed_org_ids': sorted(allowed)},
                            http_status=403)

    def get_profile(self, profile_id: int,
                    allowed_org_ids: Optional[Iterable[int]] = None) -> Dict[str, Any]:
        found = scoped_rows(
            self.ds,
            'SELECT * FROM location_fulfillment_profiles WHERE id = ?',
            [as_int(profile_id)], self.TABLE)
        if not found:
            raise OmniError('OMNI_PROFILE_NOT_FOUND',
                            '门店履约档案不存在: %s' % profile_id,
                            {'id': profile_id}, http_status=404)
        profile = found[0]
        self._scope_check(as_int(profile.get('org_id')), allowed_org_ids)
        return profile

    def get_by_location(self, location_id: int) -> Optional[Dict[str, Any]]:
        found = scoped_rows(
            self.ds,
            'SELECT * FROM location_fulfillment_profiles '
            'WHERE location_id = ? ORDER BY id DESC LIMIT 1',
            [as_int(location_id)], self.TABLE)
        return found[0] if found else None

    def list_profiles(self, org_id: Optional[int] = None,
                      location_id: Optional[int] = None,
                      status: Optional[str] = None,
                      share_policy: Optional[str] = None,
                      allowed_org_ids: Optional[Iterable[int]] = None
                      ) -> List[Dict[str, Any]]:
        sql = 'SELECT * FROM location_fulfillment_profiles WHERE 1 = 1'
        params: List[Any] = []
        if org_id:
            sql += ' AND org_id = ?'
            params.append(as_int(org_id))
        if location_id:
            sql += ' AND location_id = ?'
            params.append(as_int(location_id))
        if status:
            sql += ' AND status = ?'
            params.append(status)
        if share_policy:
            sql += ' AND share_policy = ?'
            params.append(share_policy)
        sql += ' ORDER BY priority, id'
        profiles = scoped_rows(self.ds, sql, params, self.TABLE)
        if allowed_org_ids is not None:
            allowed = {as_int(x) for x in allowed_org_ids}
            if not allowed:
                return []
            profiles = [item for item in profiles
                        if as_int(item.get('org_id')) in allowed]
        return profiles

    # ------------------------------------------------------------------
    # 校验（与 YAML guards G-LFP-1..4 同口径）
    # ------------------------------------------------------------------
    def _location_row(self, location_id: int) -> Dict[str, Any]:
        found = rows(self.ds,
                     'SELECT id, org_id, status FROM locations WHERE id = ?',
                     [as_int(location_id)])
        if not found:
            raise OmniError('OMNI_LOCATION_NOT_FOUND',
                            '门店/仓不存在: %s' % location_id,
                            {'location_id': location_id}, http_status=400)
        return found[0]

    def _validate(self, merged: Dict[str, Any]) -> None:
        org_id = as_int(merged.get('org_id'))
        location_id = as_int(merged.get('location_id'))
        if not org_id or not location_id:
            raise OmniError('OMNI_REQUIRED_FIELD', 'org_id 与 location_id 必填',
                            {'org_id': org_id, 'location_id': location_id})
        location = self._location_row(location_id)
        loc_org = as_int(location.get('org_id'))
        if loc_org and loc_org != org_id:
            raise OmniError('OMNI_ORG_SCOPE_MISMATCH',
                            '档案 org_id 与 location.org_id 不一致（G-LFP-1）',
                            {'org_id': org_id, 'location_org_id': loc_org},
                            http_status=403)
        status = str(merged.get('status') or 'active')
        if status not in STATUSES:
            raise OmniError('OMNI_STATUS_INVALID', 'status 不合法: %s' % status,
                            {'status': status, 'field_name': 'status'})
        if status == 'active' and str(location.get('status') or 'active') != 'active':
            raise OmniError('OMNI_LOCATION_INACTIVE',
                            'location 非 active，不可启用履约档案（G-LFP-1）',
                            {'location_id': location_id,
                             'location_status': location.get('status')})

        ownership = str(merged.get('ownership_type') or 'direct')
        if ownership not in OWNERSHIP_TYPES:
            raise OmniError('OMNI_OWNERSHIP_TYPE_INVALID',
                            'ownership_type 不合法: %s' % ownership,
                            {'ownership_type': ownership,
                             'field_name': 'ownership_type'})
        share_policy = str(merged.get('share_policy') or 'excluded')
        if share_policy not in SHARE_POLICIES:
            raise OmniError('OMNI_SHARE_POLICY_INVALID',
                            'share_policy 不合法: %s' % share_policy,
                            {'share_policy': share_policy,
                             'field_name': 'share_policy'})
        if share_policy == 'shared' and ownership != 'direct':
            raise OmniError(
                'OMNI_SHARE_OWNERSHIP_FORBIDDEN',
                '加盟/寄售/代理门店不可声明 share_policy=shared（G-LFP-2）',
                {'ownership_type': ownership, 'share_policy': share_policy,
                 'field_name': 'share_policy'}, http_status=403)

        bopis = as_bool(merged.get('is_bopis_enabled'))
        curbside = as_bool(merged.get('is_curbside_enabled'))
        instant = as_bool(merged.get('is_instant_delivery_enabled'))
        ship_from_store = as_bool(merged.get('is_ship_from_store_enabled'))
        if curbside and not bopis:
            raise OmniError(
                'OMNI_CAPABILITY_DEPENDENCY',
                'curbside_enabled=true 需 bopis_enabled=true（G-LFP-3）',
                {'field_name': 'is_curbside_enabled'})
        if instant and not ship_from_store:
            raise OmniError(
                'OMNI_CAPABILITY_DEPENDENCY',
                'instant_delivery_enabled=true 需 ship_from_store_enabled=true（G-LFP-3）',
                {'field_name': 'is_instant_delivery_enabled'})

        handling = as_int(merged.get('handling_time_minutes'), 60)
        if handling < 0:
            raise OmniError('OMNI_CAPACITY_NEGATIVE',
                            'handling_time_minutes 不可为负（G-LFP-4）',
                            {'handling_time_minutes': handling})
        capacity = merged.get('daily_capacity_qty')
        max_open = merged.get('max_open_orders')
        if capacity is not None and as_int(capacity) < 0:
            raise OmniError('OMNI_CAPACITY_NEGATIVE',
                            'daily_capacity_qty 不可为负（G-LFP-4）',
                            {'daily_capacity_qty': capacity})
        if max_open is not None and as_int(max_open) < 0:
            raise OmniError('OMNI_CAPACITY_NEGATIVE',
                            'max_open_orders 不可为负（G-LFP-4）',
                            {'max_open_orders': max_open})
        if capacity is not None and max_open is not None and \
                as_int(capacity) == 0 and as_int(max_open) == 0:
            raise OmniError(
                'OMNI_CAPACITY_NEGATIVE',
                'daily_capacity_qty 与 max_open_orders 不可同时为 0（G-LFP-4）',
                {'daily_capacity_qty': capacity, 'max_open_orders': max_open})

        cutoff = merged.get('cutoff_time')
        if cutoff:
            try:
                datetime.strptime(str(cutoff), '%H:%M')
            except ValueError:
                raise OmniError('OMNI_CUTOFF_TIME_INVALID',
                                'cutoff_time 需为 HH:MM',
                                {'cutoff_time': cutoff,
                                 'field_name': 'cutoff_time'})
        effective_from = parse_date(merged.get('effective_from'))
        effective_to = parse_date(merged.get('effective_to'))
        if not effective_from:
            raise OmniError('OMNI_REQUIRED_FIELD', 'effective_from 必填',
                            {'field_name': 'effective_from'})
        if effective_to and effective_to < effective_from:
            raise OmniError('OMNI_EFFECTIVE_RANGE_INVALID',
                            'effective_to 不可早于 effective_from',
                            {'effective_from': effective_from,
                             'effective_to': effective_to})

    # ------------------------------------------------------------------
    # 审计
    # ------------------------------------------------------------------
    def _audit(self, action: str, profile_id: int, old: Dict[str, Any],
               new: Dict[str, Any], actor: Any = None) -> None:
        if not table_has_column(self.ds, 'audit_logs', 'action'):
            return
        try:
            self.ds.execute(
                'INSERT INTO audit_logs (created_by, updated_by, '
                'log_category, log_level, object_type, object_id, action, '
                'field_name, old_value, new_value, user_name, created_at) '
                "VALUES (?, ?, 'business', 'INFO', ?, ?, ?, '*', ?, ?, ?, ?)",
                [str(actor or 'system'), str(actor or 'system'),
                 self.OBJECT_TYPE, as_int(profile_id), action,
                 dumps_json(old or None), dumps_json(new or None),
                 str(actor or 'system'), now()])
        except Exception:  # noqa: BLE001 - 审计失败不影响业务
            pass

    # ------------------------------------------------------------------
    # 写操作
    # ------------------------------------------------------------------
    def create_profile(self, data: Dict[str, Any], actor: Any = None,
                       allowed_org_ids: Optional[Iterable[int]] = None
                       ) -> Dict[str, Any]:
        source = normalize_profile_input(data)
        if source.get('status') and source['status'] != 'active':
            raise OmniError('OMNI_PROFILE_STATUS_USE_ACTION',
                            '建档仅允许 active；暂停/停用请使用动作接口',
                            {'status': source['status']}, http_status=400)
        merged: Dict[str, Any] = {
            'ownership_type': 'direct', 'share_policy': 'excluded',
            'status': 'active', 'is_ship_from_store_enabled': False,
            'is_bopis_enabled': False, 'is_curbside_enabled': False,
            'is_instant_delivery_enabled': False,
            'is_return_center_enabled': False,
            'is_exchange_receive_enabled': False,
            'handling_time_minutes': 60, 'daily_capacity_qty': None,
            'max_open_orders': None, 'default_display_lock_qty': 0.0,
            'default_safety_buffer_qty': 0.0, 'priority': 100,
            'effective_from': today(), 'effective_to': None,
            'pause_reason': None, 'cutoff_time': None,
            'return_to_location_id': None, 'return_address_id': None,
            'default_carrier_id': None, 'remark': None,
        }
        merged.update(source)
        self._scope_check(as_int(merged.get('org_id')), allowed_org_ids)
        self._validate(merged)
        location_id = as_int(merged.get('location_id'))
        existing = self.get_by_location(location_id)
        if existing:
            raise OmniError('OMNI_PROFILE_LOCATION_EXISTS',
                            '该门店/仓已存在履约档案（1:1）',
                            {'location_id': location_id,
                             'profile_id': existing.get('id')},
                            http_status=409)
        stamp = now()
        record = {field: merged.get(field) for field in EDITABLE_FIELDS}
        record.update({
            'status': 'active',
            'created_by': str(actor or 'system'),
            'updated_by': str(actor or 'system'),
            'created_at': stamp, 'updated_at': stamp,
            'tenant_id': self._tenant_id(),
        })
        keys = list(record.keys())
        with transaction_scope(self.ds):
            cursor = self.ds.execute(
                'INSERT INTO location_fulfillment_profiles (%s) VALUES (%s)'
                % (', '.join(keys), ', '.join('?' for _ in keys)),
                [record[key] for key in keys])
            profile_id = as_int(getattr(cursor, 'lastrowid', 0))
            self._audit('create', profile_id, {}, record, actor)
        return self.get_profile(profile_id)

    def _tenant_id(self) -> int:
        from meta.services.omni_common import tenant_id
        return tenant_id()

    def update_profile(self, profile_id: int, data: Dict[str, Any],
                       actor: Any = None,
                       allowed_org_ids: Optional[Iterable[int]] = None
                       ) -> Dict[str, Any]:
        existing = self.get_profile(profile_id, allowed_org_ids)
        if str(existing.get('status') or '') in ('paused', 'disabled'):
            raise OmniError(
                'OMNI_PROFILE_READONLY',
                'paused/disabled 行履约配置只读（请先恢复/启用）',
                {'id': profile_id, 'status': existing.get('status')},
                http_status=409)
        source = normalize_profile_input(data)
        if 'status' in (data or {}) and \
                str(data.get('status')) != str(existing.get('status')):
            raise OmniError('OMNI_PROFILE_STATUS_USE_ACTION',
                            '状态变更请使用动作接口（pause/resume/disable/enable）',
                            {'status': data.get('status')})
        if 'location_id' in source and \
                as_int(source.get('location_id')) != as_int(existing.get('location_id')):
            raise OmniError('OMNI_PROFILE_LOCATION_IMMUTABLE',
                            'location_id 不可修改（1:1 归属）',
                            {'location_id': source.get('location_id')})
        source.pop('location_id', None)
        merged = {field: existing.get(field) for field in EDITABLE_FIELDS}
        merged['status'] = existing.get('status')
        merged.update(source)
        self._scope_check(as_int(merged.get('org_id')), allowed_org_ids)
        self._validate(merged)
        stamp = now()
        updates = {field: merged.get(field) for field in EDITABLE_FIELDS}
        updates.pop('location_id', None)
        updates.update({'updated_by': str(actor or 'system'),
                        'updated_at': stamp})
        set_clause = ', '.join('%s = ?' % key for key in updates)
        params = list(updates.values()) + [as_int(profile_id)]
        with transaction_scope(self.ds):
            self.ds.execute(
                'UPDATE location_fulfillment_profiles SET %s WHERE id = ?'
                % set_clause, params)
            self._audit('update', profile_id, existing, updates, actor)
        return self.get_profile(profile_id)

    def transition(self, profile_id: int, action: str,
                   reason: str = None, actor: Any = None,
                   allowed_org_ids: Optional[Iterable[int]] = None
                   ) -> Dict[str, Any]:
        action = str(action or '').strip()
        if action not in ACTIONS:
            raise OmniError('OMNI_ACTION_INVALID',
                            '不支持的动作: %s' % action,
                            {'action': action,
                             'allowed_actions': list(ACTIONS)})
        existing = self.get_profile(profile_id, allowed_org_ids)
        target_status = {
            'pause': 'paused', 'resume': 'active',
            'disable': 'disabled', 'enable': 'active'}[action]
        if action == 'pause' and not str(reason or '').strip():
            raise OmniError('OMNI_PAUSE_REASON_REQUIRED',
                            '暂停履约必须填写 pause_reason',
                            {'field_name': 'pause_reason'})
        if action == 'enable':
            candidate = dict(existing)
            candidate['status'] = 'active'
            self._validate(candidate)
        extra_fields: Dict[str, Any] = {}
        if action == 'pause':
            extra_fields['pause_reason'] = str(reason).strip()
        elif action == 'resume':
            extra_fields['pause_reason'] = None
        try:
            apply_state(
                self.ds, self.OBJECT_TYPE, self.TABLE, action,
                as_int(profile_id), extra_fields=extra_fields or None,
                reason_code=str(reason).strip() if action == 'pause' else None,
                record=existing, audit=True)
        except Exception as exc:
            code = getattr(exc, 'code', '') or ''
            if 'TRANSITION' in str(code).upper() or 'CONFLICT' in str(code).upper():
                raise OmniError(
                    'OMNI_TRANSITION_INVALID',
                    '状态迁移不合法: %s（当前 %s → %s）' % (
                        action, existing.get('status'), target_status),
                    {'action': action, 'from': existing.get('status'),
                     'to': target_status}, http_status=409)
            raise
        updated = self.get_profile(profile_id, allowed_org_ids)
        self._audit(action, profile_id, existing, updated, actor)
        return updated


# ----------------------------------------------------------------------
# BO Action handlers（YAML action_runtime）
# ----------------------------------------------------------------------
def _action_data_source():
    from meta.core.action_audit import resolve_action_data_source
    data_source = resolve_action_data_source()
    if data_source is None:
        raise RuntimeError('全渠道动作需要可用的数据源')
    return data_source


def _action_actor(params: Dict[str, Any]) -> Any:
    for key in ('actor', 'user_id', 'operator'):
        value = params.get(key)
        if value not in (None, ''):
            return value
    try:
        from meta.core.user_context import current_user
        user = current_user() or {}
    except Exception:  # noqa: BLE001
        user = {}
    return (user.get('user_id') or user.get('id') or user.get('username')
            or 'system')


def _action_run(action):
    from meta.core.action_kernel import failure as _fail, success as _ok
    try:
        return action()
    except OmniError as exc:
        return _fail(exc.message, exc.code)


def _transition_handler(params: Dict[str, Any], action: str,
                        context=None) -> Dict[str, Any]:
    params = dict(params or {})

    def _run():
        service = OmniProfileService(_action_data_source())
        record = service.transition(
            as_int(params.get('id') or params.get('profile_id')), action,
            reason=params.get('pause_reason') or params.get('reason'),
            actor=_action_actor(params))
        from meta.core.action_kernel import success as _ok
        return _ok({'record': record})

    return _action_run(_run)


def pause_action_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    return _transition_handler(params, 'pause', context)


def resume_action_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    return _transition_handler(params, 'resume', context)


def disable_action_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    return _transition_handler(params, 'disable', context)


def enable_action_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    return _transition_handler(params, 'enable', context)
