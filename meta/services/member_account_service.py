# -*- coding: utf-8 -*-
"""全渠道 O4 会员账户服务（OneID 注册 / 合并 / 拆分 / 状态机）。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §2.5 / §4.7 / §6.5

口径:
  · 手机号明文只落 member_accounts.primary_phone，身份表只存哈希 + 掩码；
  · 绑定/唯一性真源 = member_identities(phone, channel='global')；
  · 合并前先判冲突并留快照，合并写 member_merge_logs(action='merge')；
  · 拆分按快照还原身份与余额，积分不足不出现负余额（生成调整差额）；
  · 账本只追加（append-only 触发器），余额变更一律走台账。
"""
from __future__ import annotations

import sqlite3
from typing import Any, Dict, List, Optional

from meta.services.member_identity_service import (
    CHANNELS, MemberIdentityService, hash_identity, mask_identity,
    mask_phone, normalize_phone,
)
from meta.services.member_attribution_service import MemberAttributionService
from meta.services.omni_common import (
    OmniError, as_float, as_int, dumps_json, loads_json, now, rows,
    tenant_id, transaction_scope,
)

from meta.generated.state_codes import states_of as _states_of
ACCOUNT_STATUSES = _states_of('member_account')
MARKETING_CONSENTS = ('marketing_sms', 'marketing_push', 'marketing_email')
ALLOWED_TRANSITIONS = (
    ('active', 'frozen'),
    ('frozen', 'active'),
    ('active', 'closed'),
)
EPS = 1e-9


class MemberAccountService:
    def __init__(self, data_source):
        self.ds = data_source
        self.identity = MemberIdentityService(data_source)
        self._col_cache: Dict[str, set] = {}
        self.emitted_events: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------ 基础 SQL
    def _cols(self, table: str) -> set:
        if table not in self._col_cache:
            cols = set()
            try:
                for row in self.ds.query('PRAGMA table_info("%s")' % table):
                    name = row.get('name') if isinstance(row, dict) else (
                        row[1] if len(row) > 1 else None)
                    if name:
                        cols.add(name)
            except Exception:  # noqa: BLE001
                pass
            self._col_cache[table] = cols
        return self._col_cache[table]

    def _has_table(self, table: str) -> bool:
        try:
            found = rows(
                self.ds,
                "SELECT 1 AS ok FROM sqlite_master WHERE type='table' AND name=?",
                [table])
            return bool(found)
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
        updates = {k: v for k, v in (values or {}).items() if k in cols}
        if not updates:
            return
        self.ds.execute(
            'UPDATE %s SET %s WHERE id = ?'
            % (table, ', '.join('%s = ?' % key for key in updates)),
            list(updates.values()) + [row_id])

    def _first(self, sql: str, params: Optional[List[Any]] = None
               ) -> Optional[Dict[str, Any]]:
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
                'object_type': 'member_account',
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

    def _sync_identity_events(self) -> None:
        if self.identity.emitted_events:
            self.emitted_events.extend(self.identity.emitted_events)
            self.identity.emitted_events = []

    # ------------------------------------------------------------------ 账户/等级
    def _member(self, member_id: Any) -> Dict[str, Any]:
        row = self._first(
            'SELECT * FROM member_accounts WHERE id = ? AND tenant_id = ?',
            [as_int(member_id), tenant_id()]) if self._has_table(
                'member_accounts') else None
        if not row:
            raise OmniError('MEMBER_ACCOUNT_NOT_FOUND', '会员账户不存在',
                            http_status=404)
        return row

    def _tier_row(self, tier_id: Any) -> Optional[Dict[str, Any]]:
        if not as_int(tier_id) or not self._has_table('member_tiers'):
            return None
        return self._first(
            'SELECT * FROM member_tiers WHERE id = ? AND tenant_id = ?',
            [as_int(tier_id), tenant_id()])

    def _default_tier_id(self) -> Optional[int]:
        if not self._has_table('member_tiers'):
            return None
        row = self._first(
            'SELECT id FROM member_tiers WHERE tenant_id = ? AND is_enabled = 1 '
            'ORDER BY rank ASC, id ASC LIMIT 1', [tenant_id()])
        return as_int((row or {}).get('id')) or None

    def _resolve_tier_id(self, tier_code: Any) -> Optional[int]:
        code = str(tier_code or '').strip()
        if code and self._has_table('member_tiers'):
            row = self._first(
                'SELECT id FROM member_tiers WHERE tenant_id = ? AND '
                'tier_code = ?', [tenant_id(), code])
            if not row:
                raise OmniError('MEMBER_TIER_NOT_FOUND',
                                '会员等级不存在: %s' % code,
                                details={'tier_code': code}, http_status=400)
            return as_int(row.get('id')) or None
        return self._default_tier_id()

    def _phone_verified_at(self, member_id: int) -> str:
        if not self._has_table('member_identities'):
            return ''
        row = self._first(
            "SELECT verified_at FROM member_identities WHERE member_id = ? "
            "AND tenant_id = ? AND identity_type = 'phone' AND "
            "channel = 'global' AND status = 'active' "
            "ORDER BY verified_at DESC, id DESC LIMIT 1",
            [as_int(member_id), tenant_id()])
        return str((row or {}).get('verified_at') or '')

    def serialize_account(self, row: Dict[str, Any]) -> Dict[str, Any]:
        member_id = as_int(row.get('id'))
        tier = self._tier_row(row.get('tier_id'))
        identities: List[Dict[str, Any]] = []
        if self._has_table('member_identities'):
            identities = [
                self.identity.serialize(item)
                for item in self.identity.list_identities(member_id)]
        consents: List[Dict[str, Any]] = []
        if self._has_table('member_consents'):
            for item in rows(
                    self.ds,
                    'SELECT * FROM member_consents WHERE member_id = ? AND '
                    'tenant_id = ? ORDER BY id ASC',
                    [member_id, tenant_id()]):
                consents.append({
                    'id': item.get('id'),
                    'consent_type': item.get('consent_type'),
                    'channel': item.get('channel'),
                    'status': item.get('status'),
                    'policy_version': item.get('policy_version'),
                    'granted_at': item.get('granted_at'),
                    'revoked_at': item.get('revoked_at'),
                })
        phone = row.get('primary_phone')
        masked_phone = mask_phone(phone) if phone else None
        return {
            'id': member_id,
            'member_no': row.get('member_no'),
            'party_id': row.get('party_id'),
            'status': row.get('status'),
            'merged_into_member_id': row.get('merged_into_member_id'),
            'tier_id': row.get('tier_id'),
            'tier_code': (tier or {}).get('tier_code'),
            'tier_name': (tier or {}).get('name'),
            'tier_rank': (tier or {}).get('rank'),
            'tier_valid_until': row.get('tier_valid_until'),
            'growth_total': as_float(row.get('growth_total')),
            'points_balance': as_float(row.get('points_balance')),
            'primary_phone': masked_phone,
            'primary_phone_mask': masked_phone,
            'register_channel': row.get('register_channel'),
            'register_shop_id': row.get('register_shop_id'),
            'home_location_id': row.get('home_location_id'),
            'register_at': row.get('register_at'),
            'last_active_at': row.get('last_active_at'),
            'remark': row.get('remark'),
            'created_at': row.get('created_at'),
            'updated_at': row.get('updated_at'),
            'identity_count': len(identities),
            'identities': identities,
            'consents': consents,
        }

    # ------------------------------------------------------------------ 注册
    def _generate_member_no(self) -> str:
        base = as_int((self._first(
            'SELECT COALESCE(MAX(id), 0) AS max_id FROM member_accounts'
        ) or {}).get('max_id')) + 1
        candidate = base
        for _ in range(1000):
            member_no = 'M%010d' % candidate
            exists = self._first(
                'SELECT 1 AS ok FROM member_accounts WHERE tenant_id = ? '
                'AND member_no = ?', [tenant_id(), member_no])
            if not exists:
                return member_no
            candidate += 1
        raise OmniError('MEMBER_NO_GENERATION_FAILED', '会员号生成失败')

    def _generate_party_code(self) -> str:
        base = as_int((self._first(
            'SELECT COALESCE(MAX(id), 0) AS max_id FROM parties'
        ) or {}).get('max_id')) + 1
        candidate = base
        for _ in range(1000):
            code = 'MP%08d' % candidate
            exists = self._first(
                'SELECT 1 AS ok FROM parties WHERE tenant_id = ? AND code = ?',
                [tenant_id(), code])
            if not exists:
                return code
            candidate += 1
        raise OmniError('MEMBER_PARTY_CODE_FAILED', '往来单位编码生成失败')

    def _raise_phone_conflict(self, value_hash: str, value_mask: str,
                              target_member_id: Any = None,
                              actor: Any = None) -> None:
        existing = self._first(
            "SELECT * FROM member_identities WHERE tenant_id = ? AND "
            "identity_type = 'phone' AND identity_value_hash = ? AND "
            "channel = 'global' AND status = 'active'",
            [tenant_id(), value_hash])
        if not existing:
            return
        candidate = self._first(
            'SELECT id, member_no, status FROM member_accounts '
            'WHERE id = ? AND tenant_id = ?',
            [existing.get('member_id'), tenant_id()])
        details = {
            'existing_member_id': existing.get('member_id'),
            'existing_member_no': (candidate or {}).get('member_no'),
            'identity_type': 'phone',
            'channel': 'global',
            'identity_value_mask': value_mask,
            'suggested_merge': {
                'source_member_id': existing.get('member_id'),
                'target_member_id': target_member_id,
                'requires_merge': True,
            },
        }
        self.identity._emit(
            existing.get('member_id'), 'omni.member.identity_conflict',
            {'member_id': target_member_id, 'identity_type': 'phone',
             'channel': 'global', 'mask': value_mask}, actor=actor)
        raise OmniError(
            'MEMBER_IDENTITY_CONFLICT',
            '该手机号已绑定其他会员账户，禁止静默覆盖',
            details=details, http_status=409)

    def _create_person_party(self, name: str, phone: str,
                             actor: Any = None) -> int:
        code = self._generate_party_code()
        party_id = self._insert('parties', {
            'code': code, 'name': name, 'party_type': 'person',
            'source': 'member_register', 'status': 'active',
            'tenant_id': tenant_id(),
        })
        if self._has_table('person_profiles'):
            self._insert('person_profiles', {
                'party_id': party_id, 'mobile': phone,
                'tenant_id': tenant_id(), 'created_at': now(),
                'created_by': str(actor or ''), 'updated_by': str(actor or ''),
            })
        return party_id

    def _resolve_party(self, payload: Dict[str, Any], name: str, phone: str,
                       actor: Any = None) -> int:
        party_id = as_int(payload.get('party_id')) or None
        if party_id:
            party = self._first(
                'SELECT * FROM parties WHERE id = ? AND tenant_id = ?',
                [party_id, tenant_id()])
            if not party:
                raise OmniError('MEMBER_PARTY_NOT_FOUND', '往来单位不存在',
                                details={'party_id': party_id},
                                http_status=404)
            if str(party.get('party_type')) != 'person':
                raise OmniError(
                    'MEMBER_PARTY_NOT_PERSON', '会员必须绑定 person 类型往来单位',
                    details={'party_id': party_id,
                             'party_type': party.get('party_type')},
                    http_status=400)
            existing = self._first(
                'SELECT id FROM member_accounts WHERE tenant_id = ? AND '
                'party_id = ?', [tenant_id(), party_id])
            if existing:
                raise OmniError(
                    'MEMBER_PARTY_ALREADY_REGISTERED', '该往来单位已注册会员账户',
                    details={'party_id': party_id,
                             'member_id': existing.get('id')},
                    http_status=409)
            return party_id
        return self._create_person_party(name, phone, actor=actor)

    def register(self, payload: Dict[str, Any], actor: Any = None
                 ) -> Dict[str, Any]:
        data = dict(payload or {})
        phone = normalize_phone(data.get('phone'))
        phone_hash = hash_identity(phone)
        phone_mask = mask_identity('phone', phone)
        name = str(data.get('name') or '').strip() or mask_phone(phone)
        register_channel = str(
            data.get('register_channel') or 'global').strip()
        if register_channel not in CHANNELS:
            raise OmniError('MEMBER_CHANNEL_INVALID',
                            '渠道非法: %s' % register_channel)
        register_shop_id = as_int(data.get('register_shop_id')) or None
        home_location_id = as_int(data.get('home_location_id')) or None
        register_at = str(data.get('register_at') or '').strip() or now()
        remark = data.get('remark')

        # 绑定真源在 member_identities：先判重（事务外，冲突审计可留存）
        self._raise_phone_conflict(phone_hash, phone_mask, actor=actor)

        with transaction_scope(self.ds):
            party_id = self._resolve_party(data, name, phone, actor=actor)
            tier_id = self._resolve_tier_id(data.get('tier_code'))
            member_no = self._generate_member_no()
            row = {
                'member_no': member_no, 'party_id': party_id,
                'status': 'active', 'merged_into_member_id': None,
                'tier_id': tier_id, 'tier_valid_until': None,
                'growth_total': 0, 'points_balance': 0,
                'primary_phone': None, 'primary_phone_hash': None,
                'register_channel': register_channel,
                'register_shop_id': register_shop_id,
                'home_location_id': home_location_id,
                'register_at': register_at, 'last_active_at': None,
                'remark': remark, 'created_at': now(), 'updated_at': now(),
                'created_by': str(actor or ''), 'updated_by': str(actor or ''),
                'tenant_id': tenant_id(),
            }
            try:
                member_id = self._insert('member_accounts', row)
            except sqlite3.IntegrityError as exc:
                raise OmniError(
                    'MEMBER_ACCOUNT_CONFLICT', '会员账户唯一约束冲突: %s' % exc,
                    http_status=409)
            bind_payload = {
                'member_id': member_id, 'identity_type': 'phone',
                'identity_value': phone, 'channel': 'global',
                'is_primary': True,
            }
            if register_channel == 'pos' and register_shop_id:
                bind_payload['shop_id'] = register_shop_id
            self.identity.bind_identity(bind_payload, actor=actor)
            self._emit(member_id, 'omni.member.registered', {
                'member_id': member_id, 'member_no': member_no,
                'party_id': party_id, 'register_channel': register_channel,
                'register_shop_id': register_shop_id,
                'home_location_id': home_location_id,
                'primary_phone_mask': phone_mask,
            }, actor=actor)
            # 首身份绑定同步 primary_phone/hash 后重读
            member = self._member(member_id)
        self._sync_identity_events()
        if register_channel == 'pos' and register_shop_id:
            MemberAttributionService(self.ds).bind_auto(
                member_id=member_id, shop_id=register_shop_id,
                channel='pos', source_doc_type='member_register',
                source_doc_id=str(member_id), member_no=member_no,
                staff_ref=str(actor) if actor else None, actor=actor)
        result = self.serialize_account(member)
        result['success'] = True
        return result

    # ------------------------------------------------------------------ 查询
    def get_account(self, member_id: Any) -> Dict[str, Any]:
        return self.serialize_account(self._member(member_id))

    # ------------------------------------------------------------------ 状态机
    def change_status(self, member_id: Any, target_status: Any,
                      reason: Any = None, actor: Any = None
                      ) -> Dict[str, Any]:
        member = self._member(member_id)
        current = str(member.get('status') or '')
        target = str(target_status or '').strip()
        if target not in ACCOUNT_STATUSES:
            raise OmniError('MEMBER_STATUS_INVALID',
                            '非法目标状态: %s' % target,
                            details={'target_status': target})
        if (current, target) not in ALLOWED_TRANSITIONS:
            raise OmniError(
                'MEMBER_STATUS_TRANSITION_INVALID',
                '非法状态转换 %s -> %s' % (current, target),
                details={'member_id': as_int(member_id), 'from': current,
                         'to': target}, http_status=409)
        reason_text = str(reason or '').strip() or (
            'status: %s -> %s' % (current, target))
        with transaction_scope(self.ds):
            if target == 'closed':
                balance = as_float(member.get('points_balance'))
                if balance > 0:
                    raise OmniError(
                        'MEMBER_CLOSE_BALANCE_NOT_ZERO',
                        '注销前积分余额必须为 0',
                        details={'member_id': as_int(member_id),
                                 'points_balance': balance}, http_status=409)
                if self._has_table('member_consents'):
                    granted = rows(
                        self.ds,
                        "SELECT consent_type FROM member_consents WHERE "
                        "member_id = ? AND tenant_id = ? AND status = 'granted' "
                        "AND consent_type IN ('marketing_sms', "
                        "'marketing_push', 'marketing_email')",
                        [as_int(member_id), tenant_id()])
                    if granted:
                        raise OmniError(
                            'MEMBER_CONSENT_ACTIVE_ON_CLOSE',
                            '注销前须撤回全部营销类授权',
                            details={
                                'member_id': as_int(member_id),
                                'consent_types': [
                                    item.get('consent_type')
                                    for item in granted]},
                            http_status=409)
                active = rows(
                    self.ds,
                    "SELECT id FROM member_identities WHERE member_id = ? AND "
                    "tenant_id = ? AND status = 'active' ORDER BY id ASC",
                    [as_int(member_id), tenant_id()])
                for item in active:
                    self._update('member_identities', item.get('id'), {
                        'status': 'unbound',
                        'unbind_reason': 'account_closed: %s' % reason_text,
                        'is_primary': 0, 'updated_at': now(),
                        'updated_by': str(actor or ''),
                    })
                if active and self._has_table('member_merge_logs'):
                    self.identity._append_merge_log(
                        'unbind', as_int(member_id), None,
                        [as_int(item.get('id')) for item in active],
                        'account_closed: %s' % reason_text,
                        {'action': 'close', 'reason': reason_text},
                        actor=actor)
            self._update('member_accounts', member_id, {
                'status': target, 'updated_at': now(),
                'updated_by': str(actor or ''),
            })
            self._emit(as_int(member_id), 'omni.member.status_changed', {
                'member_id': as_int(member_id), 'from_status': current,
                'to_status': target, 'reason': reason_text,
            }, actor=actor)
            updated = self._member(member_id)
        result = self.serialize_account(updated)
        result['success'] = True
        return result

    # ------------------------------------------------------------------ 账本/日志
    def _merge_log(self, survivor_id: Any, merged_id: Any, action: str
                   ) -> Optional[Dict[str, Any]]:
        if not self._has_table('member_merge_logs'):
            return None
        return self._first(
            'SELECT * FROM member_merge_logs WHERE tenant_id = ? AND '
            'survivor_member_id = ? AND merged_member_id = ? AND action = ? '
            'ORDER BY id DESC LIMIT 1',
            [tenant_id(), as_int(survivor_id), as_int(merged_id), action])

    def _append_ledger(self, member_id: Any, change_type: str,
                       points_delta: float, growth_delta: float,
                       biz_key: str, source_doc_type: str = 'manual',
                       source_doc_id: Any = None, calc_basis: Any = None,
                       remark: Any = None, occurred_at: Any = None,
                       expires_at: Any = None, status: str = 'posted',
                       actor: Any = None) -> Optional[Dict[str, Any]]:
        if not self._has_table('member_growth_ledgers'):
            raise OmniError('MEMBER_LEDGER_UNAVAILABLE', '积分账本表不存在',
                            http_status=500)
        existing = self._first(
            'SELECT * FROM member_growth_ledgers WHERE tenant_id = ? AND '
            'biz_key = ?', [tenant_id(), biz_key])
        if existing:
            return existing
        ledger_id = self._insert('member_growth_ledgers', {
            'member_id': as_int(member_id), 'change_type': change_type,
            'points_delta': as_float(points_delta),
            'growth_delta': as_float(growth_delta),
            'biz_key': biz_key, 'source_doc_type': source_doc_type,
            'source_doc_id': as_int(source_doc_id) or None,
            'calc_basis': dumps_json(calc_basis) if calc_basis is not None
            else None,
            'occurred_at': occurred_at or now(), 'expires_at': expires_at,
            'status': status, 'remark': remark, 'created_at': now(),
            'created_by': str(actor or ''), 'updated_by': str(actor or ''),
            'tenant_id': tenant_id(),
        })
        return self._first(
            'SELECT * FROM member_growth_ledgers WHERE id = ?', [ledger_id])

    # ------------------------------------------------------------------ 合并
    def merge_accounts(self, source_id: Any, target_id: Any, reason: Any,
                       actor: Any = None) -> Dict[str, Any]:
        source_id = as_int(source_id)
        target_id = as_int(target_id)
        if not source_id or not target_id:
            raise OmniError('MEMBER_MEMBER_ID_REQUIRED', '来源与目标会员必填')
        if source_id == target_id:
            raise OmniError('MEMBER_MERGE_SELF', '不允许合并到自身',
                            details={'member_id': source_id})
        reason_text = str(reason or '').strip()
        if not reason_text:
            raise OmniError('MEMBER_MERGE_REASON_REQUIRED', '合并原因必填')
        biz_key = 'merge:%s:%s' % (source_id, target_id)

        with transaction_scope(self.ds):
            source = self._member(source_id)
            target = self._member(target_id)
            if str(source.get('status')) == 'merged':
                if as_int(source.get('merged_into_member_id')) == target_id:
                    log = self._merge_log(target_id, source_id, 'merge')
                    result = self.serialize_account(source)
                    result.update({
                        'success': True, 'idempotent': True,
                        'merge_log_id': (log or {}).get('id'),
                        'snapshot': loads_json((log or {}).get('snapshot'), {})
                        if log else {},
                    })
                    return result
                raise OmniError(
                    'MEMBER_ALREADY_MERGED', '来源账户已合并到其他账户',
                    details={'member_id': source_id,
                             'merged_into_member_id':
                                 source.get('merged_into_member_id')},
                    http_status=409)
            if str(source.get('status')) != 'active':
                raise OmniError(
                    'MEMBER_ACCOUNT_NOT_ACTIVE', '来源账户非 active，不可合并',
                    details={'member_id': source_id,
                             'status': source.get('status')}, http_status=409)
            if str(target.get('status')) != 'active':
                raise OmniError(
                    'MEMBER_ACCOUNT_NOT_ACTIVE', '目标账户非 active，不可作为保留账户',
                    details={'member_id': target_id,
                             'status': target.get('status')}, http_status=409)
            # 环检测（目标链路上不允许回到来源）
            seen = {target_id}
            cursor = target
            while cursor and as_int(cursor.get('merged_into_member_id')):
                nxt = as_int(cursor.get('merged_into_member_id'))
                if nxt == source_id or nxt in seen:
                    raise OmniError('MEMBER_MERGE_CYCLE', '合并将形成环',
                                    details={'source_member_id': source_id,
                                             'target_member_id': target_id})
                seen.add(nxt)
                cursor = self._first(
                    'SELECT * FROM member_accounts WHERE id = ? AND '
                    'tenant_id = ?', [nxt, tenant_id()])

            source_phone = source.get('primary_phone')
            source_phone_hash = source.get('primary_phone_hash')
            target_phone = target.get('primary_phone')
            target_phone_hash = target.get('primary_phone_hash')
            source_phone_at = self._phone_verified_at(source_id)
            target_phone_at = self._phone_verified_at(target_id)
            points = as_float(source.get('points_balance'))
            growth = as_float(source.get('growth_total'))
            target_points_before = as_float(target.get('points_balance'))
            target_growth_before = as_float(target.get('growth_total'))

            # 1) 身份迁移（冲突身份置 replaced 留痕，不静默覆盖）
            moved_ids: List[int] = []
            replaced_ids: List[int] = []
            if self._has_table('member_identities'):
                source_identities = rows(
                    self.ds,
                    'SELECT * FROM member_identities WHERE member_id = ? AND '
                    'tenant_id = ? AND status = ? ORDER BY id ASC',
                    [source_id, tenant_id(), 'active'])
                for ident in source_identities:
                    dup = self._first(
                        "SELECT id FROM member_identities WHERE tenant_id = ? "
                        "AND identity_type = ? AND identity_value_hash = ? "
                        "AND channel = ? AND status = 'active' AND id <> ?",
                        [tenant_id(), ident.get('identity_type'),
                         ident.get('identity_value_hash'),
                         ident.get('channel'), ident.get('id')])
                    if dup:
                        self._update('member_identities', ident.get('id'), {
                            'status': 'replaced', 'is_primary': 0,
                            'unbind_reason': 'merge duplicate with member %s'
                                             % target_id,
                            'updated_at': now(),
                            'updated_by': str(actor or ''),
                        })
                        replaced_ids.append(as_int(ident.get('id')))
                    else:
                        self._update('member_identities', ident.get('id'), {
                            'member_id': target_id,
                            'updated_at': now(),
                            'updated_by': str(actor or ''),
                        })
                        moved_ids.append(as_int(ident.get('id')))
                # 主身份唯一：同一 member+type+channel 仅保留一条 primary
                for ident_id in moved_ids:
                    ident = self._first(
                        'SELECT * FROM member_identities WHERE id = ?',
                        [ident_id])
                    if not ident or not as_int(ident.get('is_primary')):
                        continue
                    other_primary = self._first(
                        "SELECT id FROM member_identities WHERE member_id = ? "
                        "AND tenant_id = ? AND identity_type = ? AND "
                        "channel = ? AND status = 'active' AND is_primary = 1 "
                        "AND id <> ?",
                        [target_id, tenant_id(), ident.get('identity_type'),
                         ident.get('channel'), ident_id])
                    if other_primary:
                        self._update('member_identities', ident_id, {
                            'is_primary': 0,
                        })
            affected_ids = moved_ids + replaced_ids

            # 2) 等级取 rank 高者
            source_tier = self._tier_row(source.get('tier_id'))
            target_tier = self._tier_row(target.get('tier_id'))
            tier_changed = False
            survivor_tier_id = target.get('tier_id')
            survivor_tier_valid_until = target.get('tier_valid_until')
            if source_tier and (
                    not target_tier or as_int(source_tier.get('rank'))
                    > as_int(target_tier.get('rank'))):
                survivor_tier_id = source.get('tier_id')
                survivor_tier_valid_until = source.get('tier_valid_until')
                tier_changed = True

            # 3) 余额/成长迁移（只追加台账）
            if points or growth:
                self._append_ledger(
                    target_id, 'adjust', points, growth,
                    biz_key + ':transfer', source_doc_type='manual',
                    source_doc_id=source_id,
                    calc_basis={'merge': True, 'biz_key': biz_key,
                                'source_member_id': source_id,
                                'target_member_id': target_id,
                                'points': points, 'growth': growth},
                    remark='合并转入 from %s' % source.get('member_no'),
                    actor=actor)

            # 4) 主手机号：取验证更晚/更可信者（保留账户原号优先平手）
            adopted_phone = False
            final_phone = target_phone
            final_phone_hash = target_phone_hash
            if source_phone and (
                    not target_phone or source_phone_at > target_phone_at):
                final_phone = source_phone
                final_phone_hash = source_phone_hash
                adopted_phone = True
            if final_phone_hash and self._has_table('member_identities'):
                self.ds.execute(
                    "UPDATE member_identities SET is_primary = "
                    "CASE WHEN identity_value_hash = ? THEN 1 ELSE 0 END "
                    "WHERE member_id = ? AND tenant_id = ? AND "
                    "identity_type = 'phone' AND channel = 'global' AND "
                    "status = 'active'",
                    [final_phone_hash, target_id, tenant_id()])

            # 5) 快照（不存手机号明文）
            snapshot = {
                'idempotency_key': biz_key,
                'merged_at': now(),
                'source': {
                    'id': source_id, 'member_no': source.get('member_no'),
                    'tier_id': source.get('tier_id'),
                    'tier_valid_until': source.get('tier_valid_until'),
                    'points_balance': points, 'growth_total': growth,
                    'primary_phone_hash': source_phone_hash,
                    'register_channel': source.get('register_channel'),
                    'register_shop_id': source.get('register_shop_id'),
                    'home_location_id': source.get('home_location_id'),
                },
                'target_before': {
                    'id': target_id, 'member_no': target.get('member_no'),
                    'tier_id': target.get('tier_id'),
                    'tier_valid_until': target.get('tier_valid_until'),
                    'points_balance': target_points_before,
                    'growth_total': target_growth_before,
                    'primary_phone_hash': target_phone_hash,
                },
                'identity_ids': affected_ids,
                'moved_identity_ids': moved_ids,
                'replaced_identity_ids': replaced_ids,
                'target_adopted_phone': adopted_phone,
                'tier_changed': tier_changed,
            }

            # 6) 更新账户
            self._update('member_accounts', target_id, {
                'points_balance': target_points_before + points,
                'growth_total': target_growth_before + growth,
                'tier_id': survivor_tier_id,
                'tier_valid_until': survivor_tier_valid_until,
                'primary_phone': final_phone,
                'primary_phone_hash': final_phone_hash,
                'updated_at': now(),
                'updated_by': str(actor or ''),
            })
            self._update('member_accounts', source_id, {
                'status': 'merged',
                'merged_into_member_id': target_id,
                'points_balance': 0,
                'growth_total': 0,
                'updated_at': now(),
                'updated_by': str(actor or ''),
            })
            merge_log_id = self.identity._append_merge_log(
                'merge', target_id, source_id, affected_ids, reason_text,
                snapshot, actor=actor)
            self._emit(target_id, 'omni.member.merged', {
                'member_id': target_id, 'merged_member_id': source_id,
                'biz_key': biz_key,
                'moved_identity_ids': moved_ids,
                'replaced_identity_ids': replaced_ids,
                'points_transferred': points,
                'growth_transferred': growth,
                'tier_changed': tier_changed,
                'primary_phone_adopted': adopted_phone,
            }, actor=actor)
            updated = self._member(target_id)

        result = self.serialize_account(updated)
        result.update({
            'success': True, 'idempotent': False,
            'merge_log_id': merge_log_id, 'snapshot': snapshot,
            'moved_identity_ids': moved_ids,
            'replaced_identity_ids': replaced_ids,
        })
        return result

    # ------------------------------------------------------------------ 拆分
    def unmerge_account(self, member_id: Any, reason: Any = None,
                        actor: Any = None) -> Dict[str, Any]:
        member_id = as_int(member_id)
        account = self._member(member_id)
        if str(account.get('status')) != 'merged' or not as_int(
                account.get('merged_into_member_id')):
            raise OmniError(
                'MEMBER_NOT_MERGED', '账户未处于合并状态，不可拆分',
                details={'member_id': member_id,
                         'status': account.get('status')}, http_status=409)
        survivor_id = as_int(account.get('merged_into_member_id'))
        log = self._merge_log(survivor_id, member_id, 'merge')
        if not log:
            raise OmniError(
                'MEMBER_MERGE_LOG_NOT_FOUND', '找不到合并快照，无法拆分',
                details={'member_id': member_id,
                         'survivor_member_id': survivor_id}, http_status=409)
        snapshot = loads_json(log.get('snapshot'), {}) or {}
        log_id = log.get('id')
        reason_text = str(reason or '').strip() or 'unmerge'

        with transaction_scope(self.ds):
            survivor = self._member(survivor_id)
            if str(survivor.get('status')) != 'active':
                raise OmniError(
                    'MEMBER_ACCOUNT_NOT_ACTIVE', '保留账户非 active，不可拆分',
                    details={'member_id': survivor_id,
                             'status': survivor.get('status')},
                    http_status=409)

            moved_ids = [as_int(item) for item in
                         (snapshot.get('moved_identity_ids') or [])
                         if as_int(item)]
            replaced_ids = [as_int(item) for item in
                            (snapshot.get('replaced_identity_ids') or [])
                            if as_int(item)]
            restored_ids: List[int] = []
            skipped_ids: List[int] = []
            for ident_id in moved_ids + replaced_ids:
                ident = self._first(
                    'SELECT * FROM member_identities WHERE id = ? AND '
                    'tenant_id = ?', [ident_id, tenant_id()])
                if not ident or str(ident.get('status')) != 'active':
                    skipped_ids.append(ident_id)
                    continue
                dup = self._first(
                    "SELECT id FROM member_identities WHERE tenant_id = ? AND "
                    "identity_type = ? AND identity_value_hash = ? AND "
                    "channel = ? AND status = 'active' AND id <> ?",
                    [tenant_id(), ident.get('identity_type'),
                     ident.get('identity_value_hash'), ident.get('channel'),
                     ident_id])
                if dup:
                    skipped_ids.append(ident_id)
                    continue
                self._update('member_identities', ident_id, {
                    'member_id': member_id, 'status': 'active',
                    'unbind_reason': None,
                    'updated_at': now(), 'updated_by': str(actor or ''),
                })
                restored_ids.append(ident_id)

            # 恢复来源账户主手机号主身份标记
            if self._has_table('member_identities'):
                phone_ident = self._first(
                    "SELECT id FROM member_identities WHERE member_id = ? AND "
                    "tenant_id = ? AND identity_type = 'phone' AND "
                    "channel = 'global' AND status = 'active' "
                    "ORDER BY verified_at DESC, id DESC LIMIT 1",
                    [member_id, tenant_id()])
                if phone_ident:
                    self.ds.execute(
                        "UPDATE member_identities SET is_primary = "
                        "CASE WHEN id = ? THEN 1 ELSE 0 END "
                        "WHERE member_id = ? AND tenant_id = ? AND "
                        "identity_type = 'phone' AND channel = 'global' AND "
                        "status = 'active'",
                        [phone_ident.get('id'), member_id, tenant_id()])

            # 按快照守恒迁回余额（不足则差额调整，不出现负余额）
            source_snapshot = snapshot.get('source') or {}
            target_before = snapshot.get('target_before') or {}
            want_points = as_float(source_snapshot.get('points_balance'))
            want_growth = as_float(source_snapshot.get('growth_total'))
            survivor_points = as_float(survivor.get('points_balance'))
            survivor_growth = as_float(survivor.get('growth_total'))
            move_points = min(max(want_points, 0.0),
                              max(survivor_points, 0.0))
            move_growth = min(max(want_growth, 0.0),
                              max(survivor_growth, 0.0))
            adjusted = ((move_points + EPS < want_points)
                        or (move_growth + EPS < want_growth))
            if move_points or move_growth:
                self._append_ledger(
                    survivor_id, 'adjust', -move_points, -move_growth,
                    'unmerge:%s:%s:out' % (member_id, log_id),
                    source_doc_type='manual', source_doc_id=member_id,
                    calc_basis={'unmerge': True, 'merge_log_id': log_id,
                                'direction': 'out', 'points': move_points,
                                'growth': move_growth,
                                'want_points': want_points,
                                'want_growth': want_growth,
                                'adjusted': adjusted},
                    remark='拆分迁出 to %s' % account.get('member_no'),
                    actor=actor)
                self._append_ledger(
                    member_id, 'adjust', move_points, move_growth,
                    'unmerge:%s:%s:in' % (member_id, log_id),
                    source_doc_type='manual', source_doc_id=survivor_id,
                    calc_basis={'unmerge': True, 'merge_log_id': log_id,
                                'direction': 'in', 'points': move_points,
                                'growth': move_growth,
                                'want_points': want_points,
                                'want_growth': want_growth,
                                'adjusted': adjusted},
                    remark='拆分迁入 from %s' % survivor.get('member_no'),
                    actor=actor)
            self._update('member_accounts', member_id, {
                'status': 'active', 'merged_into_member_id': None,
                'points_balance': move_points,
                'growth_total': move_growth,
                'tier_id': source_snapshot.get('tier_id')
                or account.get('tier_id'),
                'tier_valid_until': source_snapshot.get('tier_valid_until'),
                'updated_at': now(), 'updated_by': str(actor or ''),
            })
            survivor_updates: Dict[str, Any] = {
                'points_balance': max(0.0, survivor_points - move_points),
                'growth_total': max(0.0, survivor_growth - move_growth),
                'updated_at': now(), 'updated_by': str(actor or ''),
            }
            if snapshot.get('tier_changed'):
                survivor_updates['tier_id'] = target_before.get('tier_id')
                survivor_updates['tier_valid_until'] = target_before.get(
                    'tier_valid_until')
            # 保留账户主手机号若已随身份迁回来源（哈希不再对应在营身份），
            # 清空明文派生列并重选剩余手机号身份为主身份（不回填明文）。
            survivor_phone_hash = str(survivor.get('primary_phone_hash') or '')
            if survivor_phone_hash and self._has_table('member_identities'):
                still_owned = self._first(
                    "SELECT id FROM member_identities WHERE member_id = ? AND "
                    "tenant_id = ? AND identity_type = 'phone' AND "
                    "channel = 'global' AND status = 'active' AND "
                    "identity_value_hash = ?",
                    [survivor_id, tenant_id(), survivor_phone_hash])
                if not still_owned:
                    survivor_updates['primary_phone'] = None
                    survivor_updates['primary_phone_hash'] = None
                    other_phone = self._first(
                        "SELECT id FROM member_identities WHERE member_id = ? "
                        "AND tenant_id = ? AND identity_type = 'phone' AND "
                        "channel = 'global' AND status = 'active' "
                        "ORDER BY verified_at DESC, id DESC LIMIT 1",
                        [survivor_id, tenant_id()])
                    if other_phone:
                        self.ds.execute(
                            "UPDATE member_identities SET is_primary = "
                            "CASE WHEN id = ? THEN 1 ELSE 0 END "
                            "WHERE member_id = ? AND tenant_id = ? AND "
                            "identity_type = 'phone' AND "
                            "channel = 'global' AND status = 'active'",
                            [other_phone.get('id'), survivor_id, tenant_id()])
            self._update('member_accounts', survivor_id, survivor_updates)

            unmerge_snapshot = {
                'merge_log_id': log_id,
                'idempotency_key': snapshot.get('idempotency_key'),
                'restored_identity_ids': restored_ids,
                'skipped_identity_ids': skipped_ids,
                'points_moved_back': move_points,
                'growth_moved_back': move_growth,
                'want_points': want_points, 'want_growth': want_growth,
                'adjusted': adjusted,
            }
            unmerge_log_id = self.identity._append_merge_log(
                'unmerge', survivor_id, member_id, restored_ids, reason_text,
                unmerge_snapshot, actor=actor)
            self._emit(member_id, 'omni.member.unmerged', {
                'member_id': member_id, 'survivor_member_id': survivor_id,
                'merge_log_id': log_id,
                'unmerge_log_id': unmerge_log_id,
                'restored_identity_ids': restored_ids,
                'skipped_identity_ids': skipped_ids,
                'points_moved_back': move_points,
                'growth_moved_back': move_growth,
                'adjusted': adjusted,
            }, actor=actor)
            updated = self._member(member_id)

        result = self.serialize_account(updated)
        result.update({
            'success': True, 'merge_log_id': log_id,
            'unmerge_log_id': unmerge_log_id,
            'restored_identity_ids': restored_ids,
            'skipped_identity_ids': skipped_ids,
            'points_moved_back': move_points,
            'growth_moved_back': move_growth,
            'adjusted': adjusted,
        })
        return result

