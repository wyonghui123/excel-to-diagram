# -*- coding: utf-8 -*-
"""全渠道 O4 会员渠道身份（OneID）服务。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §2.5 / §4.7 / §7.5

口径:
  · 身份值规范化后 SHA-256 入库（identity_value_hash），明文不落表；
    仅保留脱敏展示值 identity_value_mask；
  · 同一 (identity_type, identity_value_hash, channel) 同时只能有一个 active
    （数据库部分唯一索引 uidx_mi_active_identity 兜底）；
  · 平台类身份（platform_member/openid/unionid）写入前查
    member_channel_capabilities，未配置/unsupported 一律拒绝；
  · 冲突不得静默覆盖：返回 MEMBER_IDENTITY_CONFLICT（含候选账户与合并建议）；
  · 手机号明文只存 member_accounts.primary_phone（唯一明文处），身份表只存哈希+掩码。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from typing import Any, Dict, List, Optional

from meta.services.omni_common import (
    OmniError, as_int, dumps_json, now, rows, tenant_id, transaction_scope,
)

__all__ = (
    'CHANNELS', 'IDENTITY_TYPES', 'PLATFORM_IDENTITY_TYPES',
    'normalize_phone', 'hash_identity', 'mask_phone', 'mask_identity',
    'MemberIdentityService',
)

CHANNELS = (
    'global', 'pos', 'web', 'miniprogram', 'taobao', 'tmall', 'jd',
    'douyin', 'pdd', 'wechat_shop', 'xhs', 'kuaishou', 'dewu',
)
SELF_CHANNELS = frozenset({'global', 'pos', 'web', 'miniprogram'})
IDENTITY_TYPES = (
    'phone', 'unionid', 'openid', 'member_card', 'platform_member',
)
PLATFORM_IDENTITY_TYPES = frozenset({'unionid', 'openid', 'platform_member'})
PHONE_RE = re.compile(r'^\+86\d{11}$')


def normalize_phone(raw: Any) -> str:
    """手机号规范化：去空格/连字符，默认 +86；非法抛 MEMBER_PHONE_INVALID。"""
    if raw is None:
        raise OmniError('MEMBER_PHONE_INVALID', '手机号不能为空')
    text = str(raw).strip().replace(' ', '').replace('-', '')
    if text.startswith('0086'):
        text = '+' + text[2:]
    elif re.match(r'^1\d{10}$', text):
        text = '+86' + text
    if not PHONE_RE.match(text):
        raise OmniError('MEMBER_PHONE_INVALID', '手机号格式非法')
    return text


def hash_identity(normalized: str) -> str:
    return hashlib.sha256(str(normalized).encode('utf-8')).hexdigest()


def mask_phone(normalized: Any) -> str:
    text = str(normalized or '').strip()
    if text.startswith('+86'):
        text = text[3:]
    if len(text) >= 7:
        return text[:3] + '****' + text[-4:]
    return '****' if text else ''


def mask_identity(identity_type: str, normalized: Any) -> str:
    text = str(normalized or '').strip()
    if identity_type == 'phone':
        return mask_phone(text)
    if len(text) <= 4:
        return '****'
    return text[:3] + '****' + text[-4:]


class MemberIdentityService:
    def __init__(self, data_source):
        self.ds = data_source
        self._col_cache: Dict[str, set] = {}
        self.emitted_events: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------ SQL 基础
    def _cols(self, table: str) -> set:
        if table not in self._col_cache:
            cols = set()
            try:
                for row in rows(self.ds, 'PRAGMA table_info("%s")' % table, []):
                    name = row.get('name')
                    if name:
                        cols.add(name)
            except Exception:  # noqa: BLE001
                pass
            self._col_cache[table] = cols
        return self._col_cache[table]

    def _has_table(self, table: str) -> bool:
        try:
            return bool(rows(
                self.ds,
                "SELECT 1 AS ok FROM sqlite_master WHERE type='table' AND name=?",
                [table]))
        except Exception:  # noqa: BLE001
            return bool(self._cols(table))

    def _insert(self, table: str, row: Dict[str, Any]) -> int:
        cols = self._cols(table)
        keys = [key for key in row if key in cols]
        if not keys:
            return 0
        cursor = self.ds.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        return as_int(getattr(cursor, 'lastrowid', 0))

    def _update(self, table: str, row_id: Any, values: Dict[str, Any]) -> None:
        cols = self._cols(table)
        updates = {key: value for key, value in (values or {}).items()
                   if key in cols}
        if not updates:
            return
        self.ds.execute(
            'UPDATE %s SET %s WHERE id = ?'
            % (table, ', '.join('%s = ?' % key for key in updates)),
            list(updates.values()) + [row_id])

    def _first(self, sql: str, params: Optional[List[Any]] = None):
        found = rows(self.ds, sql, params or [])
        return found[0] if found else None

    # ------------------------------------------------------------------ 审计/事件
    def _audit(self, object_id: Any, action: str, extra: Any = None,
               actor: Any = None, old: Any = None, new: Any = None) -> None:
        if not self._has_table('audit_logs'):
            return
        try:
            self._insert('audit_logs', {
                'created_by': str(actor or 'system'),
                'updated_by': str(actor or 'system'),
                'log_category': 'business', 'log_level': 'INFO',
                'object_type': 'member_identity',
                'object_id': as_int(object_id),
                'action': action, 'field_name': '*',
                'old_value': dumps_json(old) if old is not None else None,
                'new_value': dumps_json(new) if new is not None else None,
                'extra_data': dumps_json(extra or {}),
                'created_at': now(),
            })
        except Exception:  # noqa: BLE001 - 审计失败不阻断业务
            pass

    def _emit(self, object_id: Any, name: str, payload: Dict[str, Any],
              actor: Any = None) -> None:
        self.emitted_events.append({'event': name, 'payload': payload})
        self._audit(object_id, name, payload, actor=actor)

    # ------------------------------------------------------------------ 能力矩阵
    def capability_row(self, channel: str, capability: str
                       ) -> Optional[Dict[str, Any]]:
        if not self._has_table('member_channel_capabilities'):
            return None
        return self._first(
            'SELECT * FROM member_channel_capabilities WHERE tenant_id = ? '
            'AND channel_code = ? AND capability = ?',
            [tenant_id(), channel, capability])

    def ensure_capability(self, channel: str, capability: str) -> Dict[str, Any]:
        """未配置 → 默认 unsupported，一律拒绝（fail-closed）。"""
        row = self.capability_row(channel, capability)
        if not row:
            raise OmniError(
                'MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED',
                '渠道 %s 未配置能力 %s，默认不支持' % (channel, capability),
                details={'channel_code': channel, 'capability': capability,
                         'support_status': 'unsupported', 'configured': False})
        status = str(row.get('support_status') or 'unsupported')
        enabled = as_int(row.get('is_enabled'), 1)
        valid_from = str(row.get('valid_from') or '')
        valid_to = str(row.get('valid_to') or '')
        moment = now()
        expired = (valid_to and valid_to < moment) or \
            (valid_from and valid_from > moment)
        if status not in ('supported', 'limited') or not enabled or expired:
            raise OmniError(
                'MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED',
                '渠道 %s 的 %s 能力不支持（%s）' % (channel, capability, status),
                details={'channel_code': channel, 'capability': capability,
                         'support_status': status, 'configured': True,
                         'limitation_note': row.get('limitation_note')})
        return row

    # ------------------------------------------------------------------ 查询
    def list_identities(self, member_id: int,
                        include_inactive: bool = False) -> List[Dict[str, Any]]:
        sql = ('SELECT * FROM member_identities WHERE member_id = ? '
               'AND tenant_id = ?')
        if not include_inactive:
            sql += " AND status = 'active'"
        sql += ' ORDER BY is_primary DESC, id ASC'
        return rows(self.ds, sql, [as_int(member_id), tenant_id()])

    def get_identity(self, identity_id: int) -> Dict[str, Any]:
        row = self._first(
            'SELECT * FROM member_identities WHERE id = ? AND tenant_id = ?',
            [as_int(identity_id), tenant_id()])
        if not row:
            raise OmniError('MEMBER_IDENTITY_NOT_FOUND', '会员身份不存在',
                            http_status=404)
        return row

    def serialize(self, row: Dict[str, Any]) -> Dict[str, Any]:
        return {
            'id': row.get('id'),
            'member_id': row.get('member_id'),
            'identity_type': row.get('identity_type'),
            'identity_value_mask': row.get('identity_value_mask'),
            'channel': row.get('channel'),
            'shop_id': row.get('shop_id'),
            'external_member_no': row.get('external_member_no'),
            'is_primary': bool(as_int(row.get('is_primary'))),
            'verified_at': row.get('verified_at'),
            'status': row.get('status'),
            'unbind_reason': row.get('unbind_reason'),
            'created_at': row.get('created_at'),
            'updated_at': row.get('updated_at'),
        }

    def _member(self, member_id: int) -> Dict[str, Any]:
        if not self._has_table('member_accounts'):
            raise OmniError('MEMBER_ACCOUNT_NOT_FOUND', '会员账户不存在',
                            http_status=404)
        row = self._first(
            'SELECT * FROM member_accounts WHERE id = ? AND tenant_id = ?',
            [as_int(member_id), tenant_id()])
        if not row:
            raise OmniError('MEMBER_ACCOUNT_NOT_FOUND', '会员账户不存在',
                            http_status=404)
        return row

    def _ensure_member_active(self, member_id: int) -> Dict[str, Any]:
        member = self._member(member_id)
        if str(member.get('status')) != 'active':
            raise OmniError(
                'MEMBER_ACCOUNT_NOT_ACTIVE', '会员账户非 active，不可操作身份',
                details={'member_id': as_int(member_id),
                         'status': member.get('status')})
        return member

    # ------------------------------------------------------------------ 绑定
    def bind_identity(self, payload: Dict[str, Any], actor: Any = None
                      ) -> Dict[str, Any]:
        data = dict(payload or {})
        member_id = as_int(data.get('member_id'))
        if not member_id:
            raise OmniError('MEMBER_MEMBER_ID_REQUIRED', 'member_id 必填')
        identity_type = str(data.get('identity_type') or '').strip()
        if identity_type not in IDENTITY_TYPES:
            raise OmniError('MEMBER_IDENTITY_TYPE_INVALID',
                            '不支持的 identity_type: %s' % identity_type)
        channel = str(data.get('channel') or
                      ('global' if identity_type == 'phone' else '')).strip()
        if channel not in CHANNELS:
            raise OmniError('MEMBER_CHANNEL_INVALID',
                            '渠道非法: %s' % channel)
        shop_id = as_int(data.get('shop_id')) or None
        if identity_type == 'phone':
            normalized = normalize_phone(data.get('identity_value'))
            value_hash = hash_identity(normalized)
            value_mask = mask_identity('phone', normalized)
        else:
            raw = data.get('identity_value')
            if raw in (None, '') or not str(raw).strip():
                raise OmniError('MEMBER_IDENTITY_VALUE_REQUIRED',
                                'identity_value 必填')
            normalized = str(raw).strip()
            value_hash = hash_identity(normalized)
            value_mask = mask_identity(identity_type, normalized)
        if identity_type in PLATFORM_IDENTITY_TYPES:
            if channel in SELF_CHANNELS:
                raise OmniError(
                    'MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED',
                    '平台类身份不可落在自营渠道 %s' % channel,
                    details={'channel_code': channel, 'capability': 'identity_bind'})
            self.ensure_capability(channel, 'identity_bind')
            if not shop_id:
                raise OmniError('MEMBER_SHOP_REQUIRED',
                                '平台类身份必须填写 shop_id')

        conflict_details = None
        with transaction_scope(self.ds):
            member = self._ensure_member_active(member_id)
            existing = self._first(
                "SELECT * FROM member_identities WHERE tenant_id = ? AND "
                "identity_type = ? AND identity_value_hash = ? AND channel = ? "
                "AND status = 'active'",
                [tenant_id(), identity_type, value_hash, channel])
            if existing:
                if as_int(existing.get('member_id')) == member_id:
                    return {'success': True, 'idempotent': True,
                            'identity': self.serialize(existing)}
                candidate = self._first(
                    'SELECT id, member_no, status FROM member_accounts '
                    'WHERE id = ? AND tenant_id = ?',
                    [existing.get('member_id'), tenant_id()])
                conflict_details = {
                    'existing_member_id': existing.get('member_id'),
                    'existing_member_no':
                        (candidate or {}).get('member_no'),
                    'identity_type': identity_type,
                    'channel': channel,
                    'identity_value_mask': value_mask,
                    'suggested_merge': {
                        'source_member_id': existing.get('member_id'),
                        'target_member_id': member_id,
                        'requires_merge': True,
                    },
                }
                # 冲突审计先提交（事务外抛出错误），确保冲突不静默且可追溯
                self._emit(existing.get('member_id'),
                           'omni.member.identity_conflict',
                           {'member_id': member_id, 'identity_type': identity_type,
                            'channel': channel, 'mask': value_mask},
                           actor=actor)
            else:
                is_primary = 1 if data.get('is_primary') is True or \
                    str(data.get('is_primary')).lower() in ('1', 'true') else 0
                if is_primary:
                    self.ds.execute(
                        "UPDATE member_identities SET is_primary = 0 "
                        "WHERE member_id = ? AND identity_type = ? AND channel = ? "
                        "AND status = 'active'",
                        [member_id, identity_type, channel])
                row = {
                    'member_id': member_id, 'identity_type': identity_type,
                    'identity_value_hash': value_hash,
                    'identity_value_mask': value_mask, 'channel': channel,
                    'shop_id': shop_id,
                    'external_member_no': data.get('external_member_no'),
                    'is_primary': is_primary,
                    'verified_at': data.get('verified_at') or now(),
                    'status': 'active', 'unbind_reason': None,
                    'created_at': now(), 'updated_at': now(),
                    'created_by': str(actor or ''), 'updated_by': str(actor or ''),
                    'tenant_id': tenant_id(),
                }
                try:
                    identity_id = self._insert('member_identities', row)
                except sqlite3.IntegrityError:
                    raise OmniError(
                        'MEMBER_IDENTITY_CONFLICT', '身份并发绑定冲突，拒绝覆盖',
                        http_status=409)
                # 手机号主身份与 member_accounts 派生列同步（G-MA-3）
                if identity_type == 'phone' and channel == 'global' and (
                        is_primary or not member.get('primary_phone_hash')):
                    self._update('member_accounts', member_id, {
                        'primary_phone': normalized,
                        'primary_phone_hash': value_hash,
                        'updated_at': now(),
                        'updated_by': str(actor or ''),
                    })
                    self.ds.execute(
                        "UPDATE member_identities SET is_primary = "
                        "CASE WHEN id = ? THEN 1 ELSE 0 END "
                        "WHERE member_id = ? AND identity_type = 'phone' AND "
                        "channel = 'global' AND status = 'active'",
                        [identity_id, member_id])
                identity = self.get_identity(identity_id)
                self._emit(identity_id, 'omni.member.identity_bound', {
                    'member_id': member_id, 'identity_type': identity_type,
                    'channel': channel, 'identity_value_mask': value_mask},
                    actor=actor)
                return {'success': True, 'idempotent': False,
                        'identity': self.serialize(identity)}
        if conflict_details is not None:
            raise OmniError(
                'MEMBER_IDENTITY_CONFLICT',
                '该身份已绑定其他会员账户，禁止静默覆盖',
                details=conflict_details, http_status=409)

    # ------------------------------------------------------------------ 解绑
    def _append_merge_log(self, action: str, survivor_member_id: int,
                          merged_member_id: Optional[int],
                          identity_ids: List[int], reason: str,
                          snapshot: Dict[str, Any], actor: Any = None) -> int:
        if not self._has_table('member_merge_logs'):
            raise OmniError('MEMBER_MERGE_LOG_UNAVAILABLE',
                            'member_merge_logs 表不存在')
        row = {
            'action': action,
            'survivor_member_id': as_int(survivor_member_id),
            'merged_member_id': (as_int(merged_member_id)
                                 if merged_member_id else None),
            'identity_ids': dumps_json(identity_ids or []),
            'reason': reason,
            'operator_id': as_int(actor) if str(actor or '').isdigit() else None,
            'snapshot': dumps_json(snapshot or {}),
            'occurred_at': now(), 'created_at': now(),
            'created_by': str(actor or ''), 'updated_by': str(actor or ''),
            'tenant_id': tenant_id(),
        }
        return self._insert('member_merge_logs', row)

    def unbind_identity(self, identity_id: int, reason: Any,
                        actor: Any = None) -> Dict[str, Any]:
        reason_text = str(reason or '').strip()
        if not reason_text:
            raise OmniError('MEMBER_UNBIND_REASON_REQUIRED', '解绑原因必填')
        with transaction_scope(self.ds):
            identity = self.get_identity(identity_id)
            if str(identity.get('status')) != 'active':
                raise OmniError('MEMBER_IDENTITY_NOT_ACTIVE',
                                '身份非 active，不可解绑')
            member_id = as_int(identity.get('member_id'))
            self._update('member_identities', identity_id, {
                'status': 'unbound', 'unbind_reason': reason_text,
                'is_primary': 0, 'updated_at': now(),
                'updated_by': str(actor or ''),
            })
            if identity.get('identity_type') == 'phone' and \
                    identity.get('channel') == 'global':
                member = self._member(member_id)
                if str(member.get('primary_phone_hash') or '') == \
                        str(identity.get('identity_value_hash') or ''):
                    self._update('member_accounts', member_id, {
                        'primary_phone': None, 'primary_phone_hash': None,
                        'updated_at': now(),
                        'updated_by': str(actor or ''),
                    })
            self._append_merge_log(
                'unbind', member_id, None, [as_int(identity_id)],
                reason_text,
                {'identity_type': identity.get('identity_type'),
                 'channel': identity.get('channel'),
                 'identity_value_mask': identity.get('identity_value_mask')},
                actor=actor)
            updated = self.get_identity(identity_id)
            self._emit(identity_id, 'omni.member.identity_unbound', {
                'member_id': member_id,
                'identity_type': identity.get('identity_type'),
                'reason': reason_text}, actor=actor)
            return {'success': True, 'identity': self.serialize(updated)}

    # ------------------------------------------------------------------ 换绑
    def rebind_identity(self, payload: Dict[str, Any], actor: Any = None
                        ) -> Dict[str, Any]:
        data = dict(payload or {})
        old_identity_id = as_int(data.get('identity_id'))
        reason_text = str(data.get('reason') or 'rebind').strip()
        with transaction_scope(self.ds):
            old = self.get_identity(old_identity_id)
            if str(old.get('status')) != 'active':
                raise OmniError('MEMBER_IDENTITY_NOT_ACTIVE',
                                '旧身份非 active，不可换绑')
            member_id = as_int(old.get('member_id'))
            self._ensure_member_active(member_id)
            self._update('member_identities', old_identity_id, {
                'status': 'replaced',
                'unbind_reason': 'rebind: %s' % reason_text,
                'is_primary': 0, 'updated_at': now(),
                'updated_by': str(actor or ''),
            })
            result = self.bind_identity({
                'member_id': member_id,
                'identity_type': old.get('identity_type'),
                'identity_value': data.get('identity_value'),
                'channel': data.get('channel') or old.get('channel'),
                'shop_id': data.get('shop_id', old.get('shop_id')),
                'external_member_no': data.get('external_member_no',
                                               old.get('external_member_no')),
                'is_primary': bool(as_int(old.get('is_primary'))) or
                bool(data.get('is_primary')),
                'verified_at': data.get('verified_at'),
            }, actor=actor)
            self._append_merge_log(
                'unbind', member_id, None, [old_identity_id],
                'rebind: %s' % reason_text,
                {'old_identity_id': old_identity_id,
                 'old_mask': old.get('identity_value_mask'),
                 'new_identity_id': result['identity'].get('id'),
                 'new_mask': result['identity'].get('identity_value_mask')},
                actor=actor)
            self._emit(old_identity_id, 'omni.member.identity_rebound', {
                'member_id': member_id,
                'old_identity_id': old_identity_id,
                'new_identity_id': result['identity'].get('id')},
                actor=actor)
            return {'success': True, 'old_identity_id': old_identity_id,
                    'identity': result['identity']}
