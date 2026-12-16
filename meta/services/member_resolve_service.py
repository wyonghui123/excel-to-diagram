"""会员识别解析服务（M1 · MP-T14）。

依据: docs/specs/spec-member-points-and-membership-2026-12-16.md §3.8 / §8.3

口径:
  · 唯一识别入口（API / POS member_ref 校验 / 归属自动 bind 复用）；
  · identifier_type ∈ member_no / phone / member_card / identity；
  · phone/member_card 只查 member_identities（status='active'），
    channel 精确优先 → global 回退；禁止回退 member_accounts.primary_phone_hash；
  · 全部查询加租户谓词；多 active 命中 409 MEMBER_IDENTITY_CONFLICT；
  · merged 沿 merged_into_member_id 归一到 survivor（≤5 跳，成环/超限 409）；
  · closed 409 MEMBER_ACCOUNT_NOT_ACTIVE；frozen 200 usable=false；
  · 成功不写审计；仅拒绝（not_found/conflict/chain_too_deep/not_active）写
    member_resolve_denied，merged 归一写 member_resolve_normalized；
    审计 extra 仅含 identifier_type / channel / shop_id / reason_code / 掩码值，
    不含 identifier 原文与 hash。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.member_attribution_service import MemberAttributionService
from meta.services.member_identity_service import (
    CHANNELS, hash_identity, mask_identity, mask_phone, normalize_phone,
)
from meta.services.omni_common import (
    OmniError, as_float, as_int, dumps_json, now, rows, tenant_id,
)

IDENTIFIER_TYPES = ('member_no', 'phone', 'member_card', 'identity')
MAX_MERGE_HOPS = 5


class MemberResolveService:
    """会员识别解析（只读；审计除外）。"""

    def __init__(self, data_source):
        self.ds = data_source
        self._col_cache: Dict[str, set] = {}

    # ------------------------------------------------------------------ SQL 基础
    def _cols(self, table: str) -> set:
        if table not in self._col_cache:
            cols: set = set()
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

    def _first(self, sql: str, params: Optional[List[Any]] = None
               ) -> Optional[Dict[str, Any]]:
        found = rows(self.ds, sql, params or [])
        return found[0] if found else None

    def _all(self, sql: str, params: Optional[List[Any]] = None
             ) -> List[Dict[str, Any]]:
        return rows(self.ds, sql, params or []) or []

    def _insert(self, table: str, row: Dict[str, Any]) -> None:
        cols = self._cols(table)
        keys = [key for key in row if key in cols]
        if not keys:
            return
        self.ds.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])

    # ------------------------------------------------------------------ 审计
    def _audit(self, object_id: Any, action: str,
               extra: Dict[str, Any], actor: Any = None) -> None:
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
                'old_value': None, 'new_value': None,
                'extra_data': dumps_json(extra),
                'created_at': now(),
            })
        except Exception:  # noqa: BLE001 - 审计失败不阻断识别主流程
            pass

    # ------------------------------------------------------------------ 输入校验
    def _validate(self, identifier_type: Any, identifier: Any,
                  channel: Any, shop_id: Any) -> Dict[str, Any]:
        itype = str(identifier_type or '').strip().lower()
        if not itype:
            raise OmniError('MEMBER_RESOLVE_IDENTIFIER_REQUIRED',
                            'identifier_type 必填',
                            details={'field': 'identifier_type'},
                            http_status=400)
        if itype not in IDENTIFIER_TYPES:
            raise OmniError(
                'MEMBER_RESOLVE_IDENTIFIER_TYPE_INVALID',
                'identifier_type 非法: %s' % identifier_type,
                details={'identifier_type': identifier_type,
                         'allowed': list(IDENTIFIER_TYPES)},
                http_status=400)
        raw = '' if identifier is None else str(identifier).strip()
        if not raw:
            raise OmniError('MEMBER_RESOLVE_IDENTIFIER_REQUIRED',
                            'identifier 必填',
                            details={'field': 'identifier', 'identifier_type': itype},
                            http_status=400)
        ch = str(channel or 'global').strip().lower()
        if ch not in CHANNELS:
            raise OmniError('MEMBER_CHANNEL_INVALID', '渠道非法: %s' % channel,
                            details={'channel': channel}, http_status=400)
        shop_int = as_int(shop_id) or None
        normalized_value = raw
        masked_value = mask_identity(itype, raw)
        if itype == 'phone':
            try:
                normalized_value = normalize_phone(raw)
            except OmniError:
                raise OmniError(
                    'MEMBER_RESOLVE_IDENTIFIER_INVALID',
                    '手机号格式非法',
                    details={'identifier_type': 'phone'}, http_status=400)
            masked_value = mask_phone(normalized_value)
        return {
            'identifier_type': itype,
            'identifier': raw,
            'normalized_value': normalized_value,
            'masked_value': masked_value,
            'channel': ch,
            'shop_id': shop_int,
        }

    # ------------------------------------------------------------------ 候选命中
    def _member_row(self, member_id: Any) -> Optional[Dict[str, Any]]:
        return self._first(
            'SELECT * FROM member_accounts WHERE id = ? AND tenant_id = ?',
            [as_int(member_id), tenant_id()])

    def _identities_by_channel(self, itype: str, value_hash: str,
                               channel: str, shop_id: Optional[int]
                               ) -> List[Dict[str, Any]]:
        def _query(ch: str) -> List[Dict[str, Any]]:
            sql = (
                'SELECT * FROM member_identities WHERE tenant_id = ? AND '
                'identity_type = ? AND status = \'active\' AND '
                'identity_value_hash = ? AND channel = ?')
            params: List[Any] = [tenant_id(), itype, value_hash, ch]
            if shop_id is not None:
                sql += ' AND shop_id = ?'
                params.append(shop_id)
            return self._all(sql + ' ORDER BY id ASC', params)

        found = _query(channel)
        if not found and channel != 'global':
            found = _query('global')
        return found

    def _match(self, ctx: Dict[str, Any]) -> List[Dict[str, Any]]:
        itype = ctx['identifier_type']
        raw = ctx['identifier']
        channel = ctx['channel']
        shop_id = ctx['shop_id']
        if itype == 'member_no':
            row = self._first(
                'SELECT * FROM member_accounts WHERE tenant_id = ? AND '
                'member_no = ? LIMIT 1', [tenant_id(), raw])
            return [{'member_id': as_int((row or {}).get('id'))}] if row else []
        if itype == 'phone':
            value_hash = hash_identity(ctx['normalized_value'])
            return self._identities_by_channel('phone', value_hash, channel,
                                               None)
        if itype == 'member_card':
            value_hash = hash_identity(raw)
            return self._identities_by_channel('member_card', value_hash,
                                               channel, None)
        # identity: 按 external_member_no + channel（可选 shop_id 精确）
        sql = (
            "SELECT * FROM member_identities WHERE tenant_id = ? AND "
            "status = 'active' AND external_member_no = ? AND channel = ?")
        params: List[Any] = [tenant_id(), raw, channel]
        if shop_id is not None:
            sql += ' AND shop_id = ?'
            params.append(shop_id)
        return self._all(sql + ' ORDER BY id ASC', params)

    # ------------------------------------------------------------------ 审计提交
    def _deny(self, ctx: Dict[str, Any], code: str, reason_code: str,
              message: str, http_status: int, details: Optional[Dict[str, Any]]
              = None, actor: Any = None, object_id: Any = 0) -> None:
        self._audit(object_id, 'member_resolve_denied', {
            'identifier_type': ctx.get('identifier_type'),
            'channel': ctx.get('channel'),
            'shop_id': ctx.get('shop_id'),
            'reason_code': reason_code,
            'value_mask': ctx.get('masked_value'),
        }, actor=actor)
        raise OmniError(code, message, details=details or {}, http_status=http_status)

    # ------------------------------------------------------------------ 序列化摘要
    def _tier(self, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        tier_id = as_int(row.get('tier_id'))
        if not tier_id or not self._has_table('member_tiers'):
            return None
        tier = self._first(
            'SELECT * FROM member_tiers WHERE id = ? AND tenant_id = ?',
            [tier_id, tenant_id()])
        if not tier:
            return None
        return {
            'tier_id': as_int(tier.get('id')),
            'tier_code': tier.get('tier_code'),
            'name': tier.get('name'),
            'rank': as_int(tier.get('rank')),
            'tier_valid_until': row.get('tier_valid_until'),
        }

    def _phone_mask(self, member_id: int, row: Dict[str, Any],
                    ctx: Dict[str, Any]) -> str:
        if self._has_table('member_identities'):
            ident = self._first(
                "SELECT identity_value_mask FROM member_identities "
                "WHERE member_id = ? AND tenant_id = ? AND "
                "identity_type = 'phone' AND status = 'active' "
                "ORDER BY CASE WHEN channel = 'global' THEN 0 ELSE 1 END, "
                "id ASC LIMIT 1", [member_id, tenant_id()])
            if ident and ident.get('identity_value_mask'):
                return ident.get('identity_value_mask')
        phone = row.get('primary_phone')
        if phone:
            return mask_phone(phone)
        if ctx.get('identifier_type') == 'phone':
            return mask_phone(ctx.get('normalized_value'))
        return ''

    def _display_name(self, row: Dict[str, Any]) -> str:
        party_id = as_int(row.get('party_id'))
        name = ''
        if party_id and self._has_table('parties'):
            try:
                party = self._first(
                    'SELECT name FROM parties WHERE id = ? AND tenant_id = ?',
                    [party_id, tenant_id()])
                name = str((party or {}).get('name') or '').strip()
            except Exception:  # noqa: BLE001
                name = ''
        if not name:
            return str(row.get('member_no') or '')
        if len(name) <= 1:
            return name + '**'
        return name[0] + '**'

    @staticmethod
    def _num(value: Any) -> Any:
        val = as_float(value)
        if val is None:
            return 0
        try:
            if float(val).is_integer():
                return int(val)
        except Exception:  # noqa: BLE001
            pass
        return val

    # ------------------------------------------------------------------ 主入口
    def resolve(self, identifier_type: Any, identifier: Any,
                channel: str = 'global', shop_id: Any = None,
                actor: Any = None) -> Dict[str, Any]:
        ctx = self._validate(identifier_type, identifier, channel, shop_id)
        matched = self._match(ctx)
        member_ids = sorted({as_int(item.get('member_id'))
                             for item in matched if item.get('member_id')})
        if not matched or not member_ids:
            self._deny(ctx, 'MEMBER_RESOLVE_NOT_FOUND', 'not_found',
                       '未找到会员', 404, actor=actor)
        if len(member_ids) > 1:
            candidates = []
            for mid in member_ids:
                m = self._member_row(mid) or {}
                candidates.append({'member_id': mid,
                                   'member_no': m.get('member_no')})
            self._deny(
                ctx, 'MEMBER_IDENTITY_CONFLICT', 'conflict',
                '同一标识命中多个会员身份', 409,
                details={'candidates': candidates,
                         'suggestion': 'merge_or_unbind'},
                actor=actor)

        original_member_id = member_ids[0]
        member = self._member_row(original_member_id)
        if not member:
            self._deny(ctx, 'MEMBER_RESOLVE_NOT_FOUND', 'not_found',
                       '未找到会员', 404, actor=actor)

        # merged 链归一（≤5 跳，防御成环）
        visited = {original_member_id}
        hops = 0
        current_id = original_member_id
        while str(member.get('status') or '') == 'merged':
            next_id = as_int(member.get('merged_into_member_id'))
            if not next_id or hops >= MAX_MERGE_HOPS or next_id in visited:
                self._deny(
                    ctx, 'MEMBER_MERGE_CHAIN_TOO_DEEP', 'chain_too_deep',
                    '会员合并链过深或成环', 409,
                    details={'member_id': original_member_id,
                             'max_hops': MAX_MERGE_HOPS},
                    actor=actor, object_id=original_member_id)
            hops += 1
            visited.add(next_id)
            current_id = next_id
            member = self._member_row(current_id)
            if not member:
                self._deny(ctx, 'MEMBER_RESOLVE_NOT_FOUND', 'not_found',
                           '未找到会员', 404, actor=actor,
                           object_id=original_member_id)

        survivor_id = as_int(member.get('id'))
        status = str(member.get('status') or '')
        if status == 'closed':
            self._deny(
                ctx, 'MEMBER_ACCOUNT_NOT_ACTIVE', 'not_active',
                '会员账户已关闭', 409,
                details={'member_id': survivor_id, 'status': status},
                actor=actor, object_id=survivor_id)

        normalized = survivor_id != original_member_id
        usable = status == 'active'
        warnings: List[str] = []
        if normalized:
            warnings.append('MEMBER_MERGED_NORMALIZED')
        if status == 'frozen':
            warnings.append('MEMBER_ACCOUNT_FROZEN')

        tier = self._tier(member)
        phone_mask = self._phone_mask(survivor_id, member, ctx)
        display_name = self._display_name(member)
        points_balance = self._num(member.get('points_balance'))
        growth_total = self._num(member.get('growth_total'))

        attribution = MemberAttributionService(
            self.ds).current_attribution(survivor_id)
        current_attribution = None
        if attribution:
            current_attribution = {
                'shop_id': attribution.get('shop_id'),
                'staff_ref': attribution.get('staff_ref'),
                'action': attribution.get('action'),
                'since': attribution.get('occurred_at'),
            }

        if normalized:
            self._audit(survivor_id, 'member_resolve_normalized', {
                'identifier_type': ctx['identifier_type'],
                'channel': ctx['channel'],
                'shop_id': ctx['shop_id'],
                'reason_code': 'normalized',
                'value_mask': ctx['masked_value'],
                'normalized_from_member_id': original_member_id,
                'member_id': survivor_id,
            }, actor=actor)

        result = {
            'found': True,
            'usable': usable,
            'member': {
                'id': survivor_id,
                'member_no': member.get('member_no'),
                'status': status,
                'tier_code': (tier or {}).get('tier_code'),
                'tier_name': (tier or {}).get('name'),
                'points_balance': points_balance,
                'growth_total': growth_total,
                'primary_phone_mask': phone_mask,
                'display_name': display_name,
            },
            'member_id': survivor_id,
            'member_no': member.get('member_no'),
            'display_name': display_name,
            'phone_mask': phone_mask,
            'status': status,
            'tier': tier,
            'points_balance': points_balance,
            'growth_total': growth_total,
            'current_attribution': current_attribution,
            'normalized': normalized,
            'normalized_from_member_id': (original_member_id
                                          if normalized else None),
            'matched_by': ctx['identifier_type'],
            'warnings': warnings,
        }
        return result
