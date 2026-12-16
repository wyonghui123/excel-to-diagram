"""会员归属留痕服务（M1 · MP-T16 / MP-T14 依赖）。

依据: docs/specs/spec-member-points-and-membership-2026-12-16.md §3.9 / §8.3

口径:
  · member_attributions 只追加（服务层禁止 UPDATE/DELETE；DB 触发器兜底）；
  · 当前归属 = 该会员最新事件（id DESC），release 后当前归属为空；
  · biz_key 租户内唯一，重复提交直接返回既有事件（idempotent=true）不重复写审计；
  · bind 已有当前归属 → 409 MEMBER_ATTRIBUTION_ALREADY_BOUND（详情带当前归属）；
  · rebind/release 无当前归属 → 404 MEMBER_ATTRIBUTION_NOT_FOUND；
  · 成功写审计 omni.member.attribution_{action}（object_type=member_account）。
"""
from __future__ import annotations

import sqlite3
import uuid
from typing import Any, Dict, List, Optional

from meta.services.member_identity_service import CHANNELS
from meta.services.omni_common import (
    OmniError, as_int, dumps_json, now, rows, tenant_id, transaction_scope,
)

ATTRIBUTION_ACTIONS = ('bind', 'rebind', 'release')
SOURCE_DOC_TYPES = ('member_register', 'pos_transaction', 'manual')
_BIZ_PREFIX = {
    'member_register': 'register',
    'pos_transaction': 'pos',
    'manual': 'manual',
}


class MemberAttributionService:
    """会员门店/员工归属事件服务（只追加）。"""

    TABLE = 'member_attributions'

    def __init__(self, data_source):
        self.ds = data_source
        self._col_cache: Dict[str, set] = {}
        self.emitted_events: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------ 基础 SQL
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

    # ------------------------------------------------------------------ 序列化/查询
    def _serialize(self, row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not row:
            return None
        return {
            'id': as_int(row.get('id')),
            'member_id': as_int(row.get('member_id')),
            'action': row.get('action'),
            'shop_id': as_int(row.get('shop_id')),
            'staff_ref': row.get('staff_ref'),
            'channel': row.get('channel'),
            'source_doc_type': row.get('source_doc_type'),
            'source_doc_id': row.get('source_doc_id'),
            'reason': row.get('reason'),
            'biz_key': row.get('biz_key'),
            'occurred_at': row.get('occurred_at'),
            'created_at': row.get('created_at'),
        }

    def _member(self, member_id: Any) -> Dict[str, Any]:
        row = self._first(
            'SELECT * FROM member_accounts WHERE id = ? AND tenant_id = ?',
            [as_int(member_id), tenant_id()]) if self._has_table(
                'member_accounts') else None
        if not row:
            raise OmniError('MEMBER_ACCOUNT_NOT_FOUND', '会员账户不存在',
                            details={'member_id': as_int(member_id)},
                            http_status=404)
        return row

    def _latest_row(self, member_id: Any) -> Optional[Dict[str, Any]]:
        return self._first(
            'SELECT * FROM %s WHERE member_id = ? AND tenant_id = ? '
            'ORDER BY id DESC LIMIT 1' % self.TABLE,
            [as_int(member_id), tenant_id()])

    def _by_biz_key(self, biz_key: str) -> Optional[Dict[str, Any]]:
        return self._first(
            'SELECT * FROM %s WHERE biz_key = ? AND tenant_id = ? LIMIT 1'
            % self.TABLE, [biz_key, tenant_id()])

    def current_attribution(self, member_id: Any) -> Optional[Dict[str, Any]]:
        """最新事件即当前归属；最新事件为 release 时当前归属为空。"""
        latest = self._latest_row(member_id)
        if not latest or latest.get('action') == 'release':
            return None
        return self._serialize(latest)

    def history(self, member_id: Any, page: int = 1,
                page_size: int = 20) -> Dict[str, Any]:
        self._member(member_id)
        page = max(1, as_int(page, 1) or 1)
        page_size = min(200, max(1, as_int(page_size, 20) or 20))
        total_row = self._first(
            'SELECT COUNT(1) AS cnt FROM %s WHERE member_id = ? AND '
            'tenant_id = ?' % self.TABLE,
            [as_int(member_id), tenant_id()]) or {}
        total = as_int(total_row.get('cnt'))
        items = rows(
            self.ds,
            'SELECT * FROM %s WHERE member_id = ? AND tenant_id = ? '
            'ORDER BY id DESC LIMIT ? OFFSET ?' % self.TABLE,
            [as_int(member_id), tenant_id(), page_size,
             (page - 1) * page_size]) or []
        return {
            'items': [self._serialize(item) for item in items],
            'total': total,
            'page': page,
            'page_size': page_size,
        }

    # ------------------------------------------------------------------ 追加事件
    def append_event(self, member_id: Any, action: str, shop_id: Any = None,
                     channel: str = 'global', staff_ref: Any = None,
                     source_doc_type: str = 'manual', source_doc_id: Any = None,
                     reason: Any = None, biz_key: Optional[str] = None,
                     occurred_at: Any = None, actor: Any = None) -> Dict[str, Any]:
        act = str(action or '').strip().lower()
        if act not in ATTRIBUTION_ACTIONS:
            raise OmniError(
                'MEMBER_ATTRIBUTION_ACTION_INVALID',
                '归属动作非法: %s' % action,
                details={'action': action, 'allowed': list(ATTRIBUTION_ACTIONS)},
                http_status=400)
        ch = str(channel or 'global').strip().lower()
        if ch not in CHANNELS:
            raise OmniError('MEMBER_CHANNEL_INVALID', '渠道非法: %s' % channel,
                            details={'channel': channel}, http_status=400)
        doc_type = str(source_doc_type or 'manual').strip().lower()
        if doc_type not in SOURCE_DOC_TYPES:
            raise OmniError(
                'MEMBER_ATTRIBUTION_SOURCE_DOC_TYPE_INVALID',
                '来源单据类型非法: %s' % source_doc_type,
                details={'source_doc_type': source_doc_type},
                http_status=400)
        member_id_int = as_int(member_id)
        self._member(member_id_int)

        shop_id_int = as_int(shop_id) or None
        if act in ('bind', 'rebind') and not shop_id_int:
            raise OmniError('MEMBER_ATTRIBUTION_SHOP_REQUIRED',
                            'bind/rebind 必须填写 shop_id',
                            details={'action': act}, http_status=400)
        reason_text = str(reason).strip() if reason is not None else ''
        if act in ('rebind', 'release') and not reason_text:
            raise OmniError('MEMBER_ATTRIBUTION_REASON_REQUIRED',
                            'rebind/release 必须填写 reason',
                            details={'action': act}, http_status=400)

        latest = self._latest_row(member_id_int)
        current = latest if latest and latest.get('action') != 'release' else None
        if act in ('rebind', 'release') and current is None:
            raise OmniError('MEMBER_ATTRIBUTION_NOT_FOUND', '当前无归属可操作',
                            details={'member_id': member_id_int,
                                     'action': act}, http_status=404)
        if act == 'release' and not shop_id_int:
            shop_id_int = as_int((current or {}).get('shop_id')) or None
            if not shop_id_int:
                raise OmniError('MEMBER_ATTRIBUTION_SHOP_REQUIRED',
                                'shop_id 必填',
                                details={'action': act}, http_status=400)

        if not biz_key:
            biz_key = 'attr:%s:%s:%s' % (
                act, member_id_int, uuid.uuid4().hex[:16])
        occurred = str(occurred_at) if occurred_at else now()
        event_row = {
            'member_id': member_id_int,
            'action': act,
            'shop_id': shop_id_int,
            'staff_ref': str(staff_ref) if staff_ref is not None else None,
            'channel': ch,
            'source_doc_type': doc_type,
            'source_doc_id': (str(source_doc_id)
                              if source_doc_id is not None else None),
            'reason': reason_text or None,
            'biz_key': str(biz_key),
            'occurred_at': occurred,
            'created_by': str(actor or 'system'),
            'updated_by': str(actor or 'system'),
            'created_at': occurred,
            'tenant_id': tenant_id(),
            'uid': uuid.uuid4().hex,
        }

        with transaction_scope(self.ds):
            existing = self._by_biz_key(str(biz_key))
            if existing:
                result = self._serialize(existing)
                result['idempotent'] = True
                return result
            latest = self._latest_row(member_id_int)
            current = latest if latest and latest.get(
                'action') != 'release' else None
            if act == 'bind' and current is not None:
                raise OmniError(
                    'MEMBER_ATTRIBUTION_ALREADY_BOUND', '会员已有当前归属',
                    details={'member_id': member_id_int,
                             'current_attribution': self._serialize(current)},
                    http_status=409)
            if act in ('rebind', 'release') and current is None:
                raise OmniError(
                    'MEMBER_ATTRIBUTION_NOT_FOUND', '当前无归属可操作',
                    details={'member_id': member_id_int, 'action': act},
                    http_status=404)
            try:
                new_id = self._insert(self.TABLE, event_row)
            except sqlite3.IntegrityError:
                existing = self._by_biz_key(str(biz_key))
                if existing:
                    result = self._serialize(existing)
                    result['idempotent'] = True
                    return result
                raise
            if not new_id:
                new_id = as_int((self._first(
                    'SELECT id FROM %s WHERE biz_key = ? AND tenant_id = ?'
                    % self.TABLE, [str(biz_key), tenant_id()]) or {}).get('id'))
            saved = self._first('SELECT * FROM %s WHERE id = ?' % self.TABLE,
                                [new_id])
            result = self._serialize(saved)
            result['idempotent'] = False
            payload = dict(result)
            payload.update({'success': True, 'actor': str(actor or 'system')})
            self._emit(member_id_int, 'omni.member.attribution_%s' % act,
                       payload, actor=actor)
        return result

    def bind_auto(self, member_id: Any, shop_id: Any, channel: str = 'global',
                  source_doc_type: str = 'manual', source_doc_id: Any = None,
                  member_no: Any = None, staff_ref: Any = None,
                  biz_key: Optional[str] = None,
                  occurred_at: Any = None, actor: Any = None) -> Dict[str, Any]:
        """自动绑定归属：已有归属 no-op，异常写失败审计但不抛。"""
        prefix = _BIZ_PREFIX.get(str(source_doc_type or 'manual'),
                                 str(source_doc_type or 'manual'))
        key = biz_key or 'attr:bind:%s:%s' % (
            prefix, source_doc_id if source_doc_id is not None else member_id)
        try:
            result = self.append_event(
                member_id=member_id, action='bind', shop_id=shop_id,
                channel=channel, staff_ref=staff_ref,
                source_doc_type=source_doc_type, source_doc_id=source_doc_id,
                reason=None, biz_key=key, occurred_at=occurred_at,
                actor=actor)
            result['skipped'] = False
            return result
        except OmniError as exc:
            if exc.code == 'MEMBER_ATTRIBUTION_ALREADY_BOUND':
                return {'idempotent': False, 'skipped': True,
                        'member_id': as_int(member_id),
                        'member_no': member_no}
            self._audit_auto_bind_failed(member_id, shop_id, channel,
                                         source_doc_type, source_doc_id,
                                         member_no, exc.code, str(exc), actor)
            return {'success': False, 'skipped': True,
                    'member_id': as_int(member_id), 'member_no': member_no,
                    'code': exc.code, 'message': exc.message}
        except Exception as exc:  # noqa: BLE001 - 自动归属失败不阻断主业务
            self._audit_auto_bind_failed(member_id, shop_id, channel,
                                         source_doc_type, source_doc_id,
                                         member_no, 'AUTO_BIND_FAILED',
                                         str(exc), actor)
            return {'success': False, 'skipped': True,
                    'member_id': as_int(member_id), 'member_no': member_no,
                    'code': 'AUTO_BIND_FAILED', 'message': str(exc)}

    def _audit_auto_bind_failed(self, member_id, shop_id, channel,
                                source_doc_type, source_doc_id, member_no,
                                code, message, actor) -> None:
        payload = {
            'success': False, 'member_id': as_int(member_id),
            'member_no': member_no, 'shop_id': as_int(shop_id),
            'channel': channel, 'source_doc_type': source_doc_type,
            'source_doc_id': (str(source_doc_id)
                              if source_doc_id is not None else None),
            'error_code': code, 'error': message,
        }
        self.emitted_events.append(
            {'event': 'omni.member.attribution_auto_bind_failed',
             'payload': payload})
        self._audit(member_id, 'omni.member.attribution_auto_bind_failed',
                    payload, actor=actor)
