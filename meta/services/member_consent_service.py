# -*- coding: utf-8 -*-
"""全渠道 O4 会员同意 / 授权服务（当前态表 + 触达/同步门禁）。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §2.5.5 / §5.3 / §6.5 / §7.5

口径:
  · member_consents 为当前态表，唯一键 (tenant_id, member_id, consent_type, channel)；
    每次状态/版本变更写 audit_logs 保留历史（不新建流水表）；
  · 授权/撤回统一走 record_consent（status=granted/revoked）；
  · 撤回后禁止该类型营销触达与平台数据同步：require_consent /
    ensure_marketing_allowed / ensure_platform_sync_allowed 违规抛
    MEMBER_CONSENT_REQUIRED（403）并写审计告警；
  · platform_data_sharing 撤回时同步停止平台会员同步任务（写 task 留痕）；
  · 渠道匹配：优先精确渠道行，无该渠道行时回落 global 行。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.member_identity_service import CHANNELS
from meta.services.omni_common import (
    OmniError, as_int, dumps_json, now, rows, table_has_column,
    tenant_id, transaction_scope,
)

__all__ = (
    'CONSENT_TYPES', 'MARKETING_CONSENT_TYPES', 'CONSENT_STATUSES',
    'MemberConsentService',
)

CONSENT_TYPES = (
    'privacy_policy', 'membership_terms', 'marketing_sms',
    'marketing_push', 'marketing_email', 'platform_data_sharing',
)
MARKETING_CONSENT_TYPES = (
    'marketing_sms', 'marketing_push', 'marketing_email',
)
from meta.generated.state_codes import states_of as _states_of
CONSENT_STATUSES = _states_of('member_consent')


class MemberConsentService:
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

    # ------------------------------------------------------------------ 审计/事件/任务
    def _audit(self, object_id: Any, action: str, extra: Any = None,
               actor: Any = None, old: Any = None, new: Any = None,
               log_level: str = 'INFO') -> None:
        if not self._has_table('audit_logs'):
            return
        try:
            self._insert('audit_logs', {
                'created_by': str(actor or 'system'),
                'updated_by': str(actor or 'system'),
                'log_category': 'business', 'log_level': log_level,
                'object_type': 'member_consent',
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

    def _task(self, kind: str, code: str, title: str,
              inputs: Dict[str, Any]) -> Optional[str]:
        if not table_has_column(self.ds, 'tasks', 'id'):
            return None
        row = {
            'id': code, 'code': code, 'title': title[:200],
            'description': inputs.get('reason') or title,
            'type': 'exception', 'status': 'pending', 'priority': 'P1',
            'executor_type': 'human', 'task_kind': kind,
            'inputs': dumps_json(inputs or {}), 'created_at': now(),
        }
        cols = [key for key in row if table_has_column(self.ds, 'tasks', key)]
        if 'id' in cols:
            exists = self._first('SELECT id FROM tasks WHERE id = ?', [code])
            if exists:
                return str(code)
        self.ds.execute(
            'INSERT INTO tasks (%s) VALUES (%s)'
            % (', '.join(cols), ', '.join('?' for _ in cols)),
            [row[key] for key in cols])
        return code

    # ------------------------------------------------------------------ 查询/序列化
    def _member(self, member_id: Any) -> Dict[str, Any]:
        if not self._has_table('member_accounts'):
            raise OmniError('MEMBER_ACCOUNT_NOT_FOUND', '会员账户不存在',
                            details={'member_id': as_int(member_id)},
                            http_status=404)
        row = self._first(
            'SELECT * FROM member_accounts WHERE id = ? AND tenant_id = ?',
            [as_int(member_id), tenant_id()])
        if not row:
            raise OmniError('MEMBER_ACCOUNT_NOT_FOUND', '会员账户不存在',
                            details={'member_id': as_int(member_id)},
                            http_status=404)
        return row

    def _ensure_member_active(self, member: Dict[str, Any]) -> None:
        status = str(member.get('status') or '')
        if status != 'active':
            raise OmniError(
                'MEMBER_ACCOUNT_NOT_ACTIVE',
                '会员账户状态为 %s，禁止变更授权' % status,
                details={'member_id': as_int(member.get('id')),
                         'status': status}, http_status=409)

    def _find_row(self, member_id: int, consent_type: str,
                  channel: str) -> Optional[Dict[str, Any]]:
        if not self._has_table('member_consents'):
            return None
        return self._first(
            'SELECT * FROM member_consents WHERE tenant_id = ? AND member_id = ? '
            'AND consent_type = ? AND channel = ?',
            [tenant_id(), as_int(member_id), consent_type, channel])

    def serialize_consent(self, row: Dict[str, Any]) -> Dict[str, Any]:
        return {
            'id': as_int(row.get('id')),
            'member_id': as_int(row.get('member_id')),
            'consent_type': row.get('consent_type'),
            'channel': row.get('channel'),
            'status': row.get('status'),
            'policy_version': row.get('policy_version'),
            'evidence_ref': row.get('evidence_ref'),
            'granted_at': row.get('granted_at'),
            'revoked_at': row.get('revoked_at'),
            'created_at': row.get('created_at'),
            'updated_at': row.get('updated_at'),
        }

    def list_consents(self, member_id: Any) -> Dict[str, Any]:
        member = self._member(member_id)
        rows_found = rows(
            self.ds,
            'SELECT * FROM member_consents WHERE tenant_id = ? AND member_id = ? '
            'ORDER BY id ASC', [tenant_id(), as_int(member.get('id'))])
        return {
            'success': True,
            'member_id': as_int(member.get('id')),
            'consents': [self.serialize_consent(item) for item in rows_found],
        }

    # ------------------------------------------------------------------ 授权/撤回
    def _validate_type(self, consent_type: Any) -> str:
        value = str(consent_type or '').strip()
        if value not in CONSENT_TYPES:
            raise OmniError('MEMBER_CONSENT_TYPE_INVALID',
                            '非法授权类型: %s' % value,
                            details={'consent_type': value})
        return value

    def _validate_channel(self, channel: Any) -> str:
        value = str(channel or 'global').strip() or 'global'
        if value not in CHANNELS:
            raise OmniError('MEMBER_CONSENT_CHANNEL_INVALID',
                            '非法渠道: %s' % value,
                            details={'channel': value})
        return value

    def record_consent(self, payload: Dict[str, Any],
                       actor: Any = None) -> Dict[str, Any]:
        data = payload or {}
        member_id = as_int(data.get('member_id'))
        if not member_id:
            raise OmniError('MEMBER_ACCOUNT_REQUIRED', 'member_id 必填')
        consent_type = self._validate_type(data.get('consent_type'))
        channel = self._validate_channel(data.get('channel'))
        status = str(data.get('status') or 'granted').strip() or 'granted'
        if status not in CONSENT_STATUSES:
            raise OmniError('MEMBER_CONSENT_STATUS_INVALID',
                            '非法授权状态: %s' % status,
                            details={'status': status})
        policy_version = str(data.get('policy_version') or '').strip()
        if not policy_version:
            raise OmniError('MEMBER_CONSENT_POLICY_VERSION_REQUIRED',
                            'policy_version 必填')
        evidence_ref = data.get('evidence_ref')
        if evidence_ref is not None:
            evidence_ref = str(evidence_ref).strip() or None
        stamp = now()
        revoked_at = data.get('revoked_at')
        if status == 'revoked':
            revoked_at = str(revoked_at or stamp)
        else:
            revoked_at = None
        granted_at = str(data.get('granted_at') or stamp)

        member = self._member(member_id)
        self._ensure_member_active(member)
        if not self._has_table('member_consents'):
            raise OmniError('MEMBER_CONSENT_UNAVAILABLE', '会员同意表不存在',
                            http_status=500)

        with transaction_scope(self.ds):
            existing = self._find_row(member_id, consent_type, channel)
            if existing:
                if (str(existing.get('status') or '') == status
                        and str(existing.get('policy_version') or '')
                        == policy_version
                        and (existing.get('evidence_ref') or None) == evidence_ref
                        and (str(existing.get('revoked_at') or '') or None)
                        == (revoked_at or None)):
                    result = self.serialize_consent(existing)
                    result.update({'success': True, 'idempotent': True,
                                   'platform_sync_stopped': False})
                    return result
                values = {
                    'status': status, 'policy_version': policy_version,
                    'evidence_ref': evidence_ref,
                    'revoked_at': revoked_at,
                    'updated_at': stamp, 'updated_by': str(actor or ''),
                }
                if status == 'granted':
                    values['granted_at'] = granted_at
                self._update('member_consents', existing.get('id'), values)
                row_id = as_int(existing.get('id'))
                action = ('consent_revoked' if status == 'revoked'
                          else 'consent_granted')
                old_snapshot = self.serialize_consent(existing)
                new_row = self._find_row(member_id, consent_type, channel)
                new_snapshot = self.serialize_consent(new_row or {})
            else:
                row_id = self._insert('member_consents', {
                    'member_id': member_id, 'consent_type': consent_type,
                    'channel': channel, 'status': status,
                    'policy_version': policy_version,
                    'evidence_ref': evidence_ref, 'granted_at': granted_at,
                    'revoked_at': revoked_at, 'created_at': stamp,
                    'updated_at': stamp, 'created_by': str(actor or ''),
                    'updated_by': str(actor or ''), 'tenant_id': tenant_id(),
                })
                action = ('consent_revoked' if status == 'revoked'
                          else 'consent_granted')
                old_snapshot = None
                new_snapshot = self.serialize_consent(
                    self._find_row(member_id, consent_type, channel) or {})

            event_payload = {
                'member_id': member_id, 'consent_id': row_id,
                'consent_type': consent_type, 'channel': channel,
                'status': status, 'policy_version': policy_version,
            }
            self.emitted_events.append({
                'event': 'omni.member.%s' % action, 'payload': event_payload})
            self._audit(row_id, 'omni.member.%s' % action, event_payload,
                        actor=actor, old=old_snapshot, new=new_snapshot)

            platform_sync_stopped = False
            if status == 'revoked' and consent_type == 'platform_data_sharing':
                platform_sync_stopped = True
                self._emit(row_id, 'omni.member.platform_sync_stopped', {
                    'member_id': member_id, 'consent_type': consent_type,
                    'channel': channel,
                }, actor=actor)
                self._task(
                    'member_platform_sync_stop',
                    'member_platform_sync_stop:%s:%s' % (member_id, channel),
                    '停止平台会员同步（platform_data_sharing 已撤回）',
                    {'member_id': member_id, 'channel': channel,
                     'reason': 'platform_data_sharing revoked'})

        result = new_snapshot
        result.update({
            'success': True, 'idempotent': False,
            'platform_sync_stopped': platform_sync_stopped,
        })
        return result

    def revoke_consent(self, member_id: Any, consent_type: Any,
                       channel: Any = 'global', reason: Any = None,
                       actor: Any = None) -> Dict[str, Any]:
        consent_type = self._validate_type(consent_type)
        channel = self._validate_channel(channel)
        existing = self._find_row(as_int(member_id), consent_type, channel)
        if not existing:
            raise OmniError('MEMBER_CONSENT_NOT_FOUND', '授权记录不存在',
                            details={'member_id': as_int(member_id),
                                     'consent_type': consent_type,
                                     'channel': channel}, http_status=404)
        payload = {
            'member_id': as_int(member_id),
            'consent_type': consent_type,
            'channel': channel,
            'status': 'revoked',
            'policy_version': existing.get('policy_version'),
            'evidence_ref': existing.get('evidence_ref'),
            'revoked_at': now(),
        }
        if reason:
            payload['reason'] = reason
        return self.record_consent(payload, actor=actor)

    # ------------------------------------------------------------------ 门禁
    def _effective_row(self, member_id: Any, consent_type: str,
                       channel: str) -> Optional[Dict[str, Any]]:
        row = self._find_row(as_int(member_id), consent_type, channel)
        if row is None and channel != 'global':
            row = self._find_row(as_int(member_id), consent_type, 'global')
        return row

    def is_granted(self, member_id: Any, consent_type: str,
                   channel: str = 'global') -> bool:
        if consent_type not in CONSENT_TYPES:
            return False
        channel = self._validate_channel(channel)
        row = self._effective_row(member_id, consent_type, channel)
        return bool(row) and str(row.get('status') or '') == 'granted'

    def _deny(self, member_id: int, consent_type: str, channel: str,
              purpose: Any, actor: Any) -> None:
        self._audit(member_id, 'omni.member.consent_denied', {
            'member_id': member_id, 'consent_type': consent_type,
            'channel': channel, 'purpose': purpose,
            'code': 'MEMBER_CONSENT_REQUIRED',
        }, actor=actor, log_level='WARNING')

    def require_consent(self, member_id: Any, consent_type: str,
                        channel: str = 'global', purpose: Any = None,
                        actor: Any = None) -> bool:
        consent_type = self._validate_type(consent_type)
        channel = self._validate_channel(channel)
        if self.is_granted(member_id, consent_type, channel):
            return True
        self._deny(as_int(member_id), consent_type, channel, purpose, actor)
        raise OmniError(
            'MEMBER_CONSENT_REQUIRED',
            '缺少或已撤回同意: %s' % consent_type,
            details={'member_id': as_int(member_id),
                     'consent_type': consent_type, 'channel': channel,
                     'purpose': purpose}, http_status=403)

    def ensure_marketing_allowed(self, member_id: Any, consent_type: str,
                                 channel: str = 'global',
                                 actor: Any = None) -> bool:
        consent_type = self._validate_type(consent_type)
        if consent_type not in MARKETING_CONSENT_TYPES:
            raise OmniError('MEMBER_CONSENT_TYPE_INVALID',
                            '非营销类授权: %s' % consent_type,
                            details={'consent_type': consent_type})
        return self.require_consent(
            member_id, consent_type, channel=channel,
            purpose='marketing_touch', actor=actor)

    def ensure_platform_sync_allowed(self, member_id: Any,
                                     channel: str = 'global',
                                     actor: Any = None) -> bool:
        return self.require_consent(
            member_id, 'platform_data_sharing', channel=channel,
            purpose='platform_sync', actor=actor)
