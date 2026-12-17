# -*- coding: utf-8 -*-
"""渠道店铺服务（B2C P0 / §2.2 / G-CS-1..4）。

- 状态机唯一真源 = channel_shop.yaml transitions（apply_state）
- 凭据只存引用；status_mapping 白名单与版本校验；所有变更审计
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.state_action import apply_state
from meta.services.channel_adapter_registry import has_adapter
from meta.services.channel_common import (
    INTERNAL_EVENTS, PLATFORM_CODES, OmniError, as_int, dumps_json,
    loads_json, now, parse_date, rows, scoped_rows, table_has_column,
    tenant_id, transaction_scope, write_audit,
)

EDITABLE = (
    'channel_code', 'shop_name', 'external_shop_id', 'auth_type',
    'connection_id', 'token_expires_at', 'token_refreshed_at',
    'auth_token_ref', 'default_location_id', 'default_return_location_id',
    'return_address_id', 'waybill_account_ref', 'settlement_account_ref',
    'status_mapping', 'sync_config', 'remark',
)
ACTIONS = ('activate', 'auth_expire', 'ren_authorize', 'disable')


def validate_status_mapping(mapping: Any) -> Dict[str, Any]:
    if mapping in (None, ''):
        return {}
    if not isinstance(mapping, dict):
        raise OmniError('CHANNEL_STATUS_MAPPING_INVALID',
                        'status_mapping 必须为对象',
                        {'field_name': 'status_mapping'})
    normalized: Dict[str, Any] = {}
    for external_status, config in mapping.items():
        if str(external_status).startswith('_'):
            continue
        if not isinstance(config, dict):
            raise OmniError('CHANNEL_STATUS_MAPPING_INVALID',
                            'status_mapping 值必须为对象',
                            {'external_status': external_status})
        event = str(config.get('internal_event') or '')
        if event and event not in INTERNAL_EVENTS:
            raise OmniError(
                'CHANNEL_STATUS_MAPPING_INVALID',
                'internal_event 不在白名单: %s' % event,
                {'external_status': external_status,
                 'allowed_events': sorted(INTERNAL_EVENTS),
                 'field_name': 'status_mapping'})
        normalized[str(external_status)] = {
            'internal_event': event,
            'active': bool(config.get('active', True)),
            'remark': config.get('remark'),
        }
    return normalized


class ChannelShopService:
    TABLE = 'channel_shops'
    OBJECT_TYPE = 'channel_shop'

    def __init__(self, data_source):
        self.ds = data_source

    def get_shop(self, shop_id: int) -> Dict[str, Any]:
        found = scoped_rows(
            self.ds, 'SELECT * FROM channel_shops WHERE id = ?',
            [as_int(shop_id)], self.TABLE)
        if not found:
            raise OmniError('CHANNEL_SHOP_NOT_FOUND',
                            '渠道店铺不存在: %s' % shop_id,
                            {'id': shop_id}, http_status=404)
        return found[0]

    def list_shops(self, channel_code: Optional[str] = None,
                   status: Optional[str] = None,
                   allowed_shop_ids: Optional[List[int]] = None
                   ) -> List[Dict[str, Any]]:
        sql = 'SELECT * FROM channel_shops WHERE 1 = 1'
        params: List[Any] = []
        if channel_code:
            sql += ' AND channel_code = ?'
            params.append(channel_code)
        if status:
            sql += ' AND status = ?'
            params.append(status)
        sql += ' ORDER BY id'
        shops = scoped_rows(self.ds, sql, params, self.TABLE)
        if allowed_shop_ids is not None:
            allowed = {as_int(x) for x in allowed_shop_ids}
            shops = [row for row in shops
                     if as_int(row.get('id')) in allowed]
        return shops

    def _validate_base(self, data: Dict[str, Any]) -> None:
        if str(data.get('channel_code') or '') not in PLATFORM_CODES:
            raise OmniError('CHANNEL_CODE_NOT_PLATFORM',
                            'channel_code 仅允许平台码子集（G-CS-4）',
                            {'channel_code': data.get('channel_code'),
                             'allowed': sorted(PLATFORM_CODES)})
        if str(data.get('auth_type') or 'self_developed') not in (
                'self_developed', 'isv'):
            raise OmniError('CHANNEL_AUTH_TYPE_INVALID',
                            'auth_type 不合法', {'auth_type': data.get('auth_type')})

    def create_shop(self, data: Dict[str, Any], actor: Any = None) -> Dict[str, Any]:
        source = dict(data or {})
        source.setdefault('auth_type', 'self_developed')
        source.setdefault('status', 'draft')
        if source.get('status') != 'draft':
            raise OmniError('CHANNEL_STATUS_USE_ACTION',
                            '建店仅允许 draft；激活/停用请使用动作接口')
        self._validate_base(source)
        if not str(source.get('shop_name') or '').strip() or \
                not str(source.get('external_shop_id') or '').strip():
            raise OmniError('CHANNEL_REQUIRED_FIELD',
                            'shop_name 与 external_shop_id 必填')
        mapping = validate_status_mapping(loads_json(source.get('status_mapping'), source.get('status_mapping')))
        mapping['_version'] = 1
        sync_config = loads_json(source.get('sync_config'), source.get('sync_config')) or {}
        existing = scoped_rows(
            self.ds,
            'SELECT id FROM channel_shops WHERE channel_code = ? '
            'AND external_shop_id = ?',
            [source['channel_code'], source['external_shop_id']],
            self.TABLE)
        if existing:
            raise OmniError('CHANNEL_SHOP_EXISTS',
                            '同渠道平台店铺已存在',
                            {'shop_id': existing[0].get('id')},
                            http_status=409)
        stamp = now()
        record = {field: source.get(field) for field in EDITABLE}
        record.update({
            'status': 'draft', 'status_mapping': dumps_json(mapping),
            'sync_config': dumps_json(sync_config),
            'created_by': str(actor or 'system'),
            'updated_by': str(actor or 'system'),
            'created_at': stamp, 'updated_at': stamp,
            'tenant_id': tenant_id(),
        })
        keys = list(record.keys())
        with transaction_scope(self.ds):
            cursor = self.ds.execute(
                'INSERT INTO channel_shops (%s) VALUES (%s)'
                % (', '.join(keys), ', '.join('?' for _ in keys)),
                [record[key] for key in keys])
            shop_id = as_int(getattr(cursor, 'lastrowid', 0))
            write_audit(self.ds, self.OBJECT_TYPE, shop_id, 'create', {}, record, actor)
        return self.get_shop(shop_id)

    def update_shop(self, shop_id: int, data: Dict[str, Any],
                    actor: Any = None) -> Dict[str, Any]:
        existing = self.get_shop(shop_id)
        source = dict(data or {})
        if 'status' in source and str(source.get('status')) != str(existing.get('status')):
            raise OmniError('CHANNEL_STATUS_USE_ACTION',
                            '状态变更请使用动作接口（activate/auth_expire/ren_authorize/disable）',
                            {'status': source.get('status')})
        if 'channel_code' in source and \
                str(source.get('channel_code')) != str(existing.get('channel_code')):
            raise OmniError('CHANNEL_CODE_IMMUTABLE',
                            'channel_code 变更禁止（G-CS-3）', {'field_name': 'channel_code'})
        if 'external_shop_id' in source and \
                str(source.get('external_shop_id')) != str(existing.get('external_shop_id')):
            raise OmniError('CHANNEL_SHOP_ID_IMMUTABLE',
                            'external_shop_id 不可复用（G-CS-3）',
                            {'field_name': 'external_shop_id'})
        allowed_fields = [f for f in EDITABLE if f not in ('channel_code', 'external_shop_id')]
        updates = {f: source[f] for f in allowed_fields if f in source}
        if 'status_mapping' in updates:
            mapping = validate_status_mapping(loads_json(
                updates['status_mapping'], updates['status_mapping']))
            old_mapping = loads_json(existing.get('status_mapping'), {}) or {}
            mapping['_version'] = as_int(old_mapping.get('_version'), 0) + 1
            updates['status_mapping'] = dumps_json(mapping)
        if 'sync_config' in updates:
            updates['sync_config'] = dumps_json(loads_json(
                updates['sync_config'], updates['sync_config']) or {})
        merged = dict(existing)
        merged.update(updates)
        self._validate_base(merged)
        updates.update({'updated_by': str(actor or 'system'),
                        'updated_at': now()})
        set_clause = ', '.join('%s = ?' % key for key in updates)
        with transaction_scope(self.ds):
            self.ds.execute(
                'UPDATE channel_shops SET %s WHERE id = ?' % set_clause,
                list(updates.values()) + [as_int(shop_id)])
            write_audit(self.ds, self.OBJECT_TYPE, as_int(shop_id), 'update',
                        existing, updates, actor)
            if 'status_mapping' in updates:
                write_audit(self.ds, self.OBJECT_TYPE, as_int(shop_id),
                            'status_mapping_change',
                            {'status_mapping': existing.get('status_mapping')},
                            {'status_mapping': updates['status_mapping']}, actor)
        return self.get_shop(shop_id)

    def _connection_enabled(self, connection_id: int) -> bool:
        if not table_has_column(self.ds, 'integration_connection', 'id'):
            return True
        found = rows(
            self.ds,
            'SELECT enabled FROM integration_connection WHERE id = ?',
            [connection_id])
        if not found:
            return False
        return as_int(found[0].get('enabled'), 1) == 1

    def transition(self, shop_id: int, action: str, actor: Any = None,
                   token_expires_at: Optional[str] = None) -> Dict[str, Any]:
        action = str(action or '').strip()
        if action not in ACTIONS:
            raise OmniError('CHANNEL_ACTION_INVALID',
                            '不支持的动作: %s' % action,
                            {'allowed_actions': list(ACTIONS)})
        existing = self.get_shop(shop_id)
        if action in ('activate', 'ren_authorize'):
            if not has_adapter(existing.get('channel_code')):
                raise OmniError('CHANNEL_ADAPTER_NOT_FOUND',
                                '渠道适配器未注册: %s' % existing.get('channel_code'),
                                {'channel_code': existing.get('channel_code')})
            if not as_int(existing.get('connection_id')):
                raise OmniError('CHANNEL_ACTIVE_REQUIRES_CONNECTION',
                                '激活店铺需要 connection_id（G-CS-1）')
            if not self._connection_enabled(as_int(existing.get('connection_id'))):
                raise OmniError('CHANNEL_CONNECTION_DISABLED',
                                '集成连接不存在或未启用（G-CS-1）',
                                {'connection_id': existing.get('connection_id')})
            if not as_int(existing.get('default_location_id')):
                raise OmniError('CHANNEL_ACTIVE_REQUIRES_CONNECTION',
                                '激活店铺需要 default_location_id（G-CS-1）')
            expires = token_expires_at or existing.get('token_expires_at')
            if expires and parse_date(expires) and \
                    str(expires) <= now():
                raise OmniError('CHANNEL_TOKEN_EXPIRED',
                                '授权已过期，请先续期/re-authorize',
                                {'token_expires_at': expires}, http_status=409)
        extra = {}
        if action == 'ren_authorize' and token_expires_at:
            extra['token_expires_at'] = token_expires_at
            extra['token_refreshed_at'] = now()
        try:
            apply_state(self.ds, self.OBJECT_TYPE, self.TABLE, action,
                        as_int(shop_id), extra_fields=extra or None,
                        record=existing, audit=True)
        except Exception as exc:
            code = str(getattr(exc, 'code', '') or '')
            if 'TRANSITION' in code.upper() or 'CONFLICT' in code.upper():
                raise OmniError('CHANNEL_TRANSITION_INVALID',
                                '店铺状态迁移不合法: %s（当前 %s）' % (
                                    action, existing.get('status')),
                                {'action': action, 'from': existing.get('status')},
                                http_status=409)
            raise
        updated = self.get_shop(shop_id)
        write_audit(self.ds, self.OBJECT_TYPE, as_int(shop_id), action,
                    existing, updated, actor)
        return updated

    def mark_auth_expired(self, actor: Any = 'system') -> List[int]:
        """定时任务：active 且 token_expires_at 已到期 → auth_expire。"""
        candidates = scoped_rows(
            self.ds,
            "SELECT * FROM channel_shops WHERE status = 'active' "
            'AND token_expires_at IS NOT NULL ORDER BY id',
            [], self.TABLE)
        expired_ids = []
        for shop in candidates:
            if str(shop.get('token_expires_at')) and \
                    str(shop.get('token_expires_at')) <= now():
                try:
                    self.transition(as_int(shop['id']), 'auth_expire', actor)
                    expired_ids.append(as_int(shop['id']))
                except Exception:  # noqa: BLE001
                    continue
        return expired_ids

    def record_signature_failure(self, shop_id: int, reason: str,
                                 actor: Any = None) -> None:
        write_audit(self.ds, self.OBJECT_TYPE, as_int(shop_id),
                    'SIGNATURE_VERIFY_FAILED', None, None, actor,
                    {'reason': reason})
