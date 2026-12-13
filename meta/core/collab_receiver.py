# -*- coding: utf-8 -*-
"""跨实例入站接收端（S5）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §12.12 入站落库 / §12.13 防回环 / §12.14 元数据驱动字段白名单

边界（单一事实）:
- 不写 ``notification_deliveries``（它记录的是本实例发起的投递）；
- 不新建回执 / 镜像表；入站幂等 = 按 ``uid`` 找本地行 + 白名单字段逐值比对；
- 业务校验只走 :class:`ManageService`（唯一写入口），本模块不重复实现校验；
- 字段白名单只从对象 YAML（``MetaObject.fields``）读取，不硬编码对象字段表。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, Mapping, Optional, Set, Tuple

from meta.core.change_event_types import normalize
from meta.core.collaboration_port import (
    BUSINESS_ACCEPTED,
    BUSINESS_DISPUTED,
    BUSINESS_IN_PROGRESS,
    BUSINESS_REJECTED,
    TRANSPORT_RECEIVED,
    InboundContext,
    OutboundDocument,
    SendResult,
)
from meta.core.tenant_context import tenant_scope
from meta.core.uid import UidError, parse_uid, type_code_for_table
from meta.core.manage_contract import (
    CreateRequest,
    UpdateRequest,
    get_manage_service,
)

logger = logging.getLogger(__name__)

__all__ = ['InboundContext', 'ServiceInboundReceiver']

#: 由框架维护的列：入站不覆盖、不视为未知字段
SYSTEM_COLUMNS = frozenset({
    'id', 'uid', 'tenant_id',
    'created_at', 'created_by', 'updated_at', 'updated_by',
})

#: 更新时即使出现在白名单也要跳过的语义标记（发送方全量快照必然携带）
UPDATE_READONLY_SEMANTICS = ('immutable', 'parent_key', 'readonly_always')

#: 头 + 行报文中的行子表键（§12.16）
LINES_KEY = 'lines'

#: 可落库的动作（canonical 过去式）；其余显式拒绝
SUPPORTED_ACTIONS = frozenset({'created', 'updated'})

#: 受理异常事件（S7.B，spec §12.19）；事件名登记见 meta/core/event_names.py
EXCEPTION_EVENT_TYPE = 'collab.inbound_exception'

#: 异常事件同键去重窗口（天）：同一 (uid, doc_version, reason) 只写 1 条
EXCEPTION_DEDUPE_DAYS = 7

#: uid 不可解析时的来源实例码兜底：非空即触发调度器「派生事件不外发」
UNKNOWN_SENDER = 'UNKNOWN'


def exception_exists(data_source, uid: str, doc_version: int,
                     reason: str, sender: str) -> bool:
    """同一 (uid, doc_version, reason) 在去重窗口内是否已写异常事件。

    模块级纯查询：S7 入站异常与 S8 暂存过期异常共用同一去重口径。
    """
    cutoff = (datetime.now()
              - timedelta(days=EXCEPTION_DEDUPE_DAYS)).isoformat()
    try:
        rows = data_source.find(
            'change_events',
            filters={'event_type': EXCEPTION_EVENT_TYPE},
            order_by='id DESC', limit=50) or []
    except Exception as exc:  # noqa: BLE001 - 旧库无事件表
        logger.debug('[collab] 异常事件去重查询失败: %s', exc)
        return False
    for row in rows:
        created = str(row.get('created_at') or '')
        if created and created < cutoff:
            continue
        origin = str(row.get('origin_instance_code') or '')
        if sender and origin and origin != sender:
            continue
        try:
            payload = json.loads(row.get('payload') or '{}')
        except ValueError:
            continue
        if not isinstance(payload, Mapping):
            continue
        if str(payload.get('uid')) != str(uid):
            continue
        if int(payload.get('doc_version') or 0) != int(doc_version or 0):
            continue
        if payload.get('reason') != reason:
            continue
        return True
    return False


def _canonical(value: Any) -> Any:
    """JSON 值归一：dict/list 与 JSON 字符串按同一形态比较。"""
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, ensure_ascii=False)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return value
        if isinstance(parsed, (dict, list)):
            return json.dumps(parsed, sort_keys=True, ensure_ascii=False)
    return value


def _same(old: Any, new: Any) -> bool:
    return _canonical(old) == _canonical(new)


class ServiceInboundReceiver:
    """把入站报文落进本地业务表；按 uid 幂等，按元数据过滤字段。"""

    def __init__(self, data_source) -> None:
        self._ds = data_source
        self._service = get_manage_service(data_source)

    # ------------------------------------------------------------------
    # ExchangeReceiver
    # ------------------------------------------------------------------
    def receive(self, document: OutboundDocument,
                context: Optional[InboundContext] = None,
                *, allow_hold: bool = True) -> SendResult:
        context = context or InboundContext()
        try:
            result = self._receive(document, context, allow_hold=allow_hold)
        except UidError as exc:
            result = self._rejected('uid_type_mismatch', str(exc))
        except Exception as exc:  # noqa: BLE001 - 接收端异常必须转成业务结论
            logger.error('入站落库失败: uid=%s err=%s', document.uid, exc,
                         exc_info=True)
            result = self._rejected('write_failed', str(exc))
        self._record_exception(document, context, result)
        return result

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _receive(self, document: OutboundDocument,
                 context: InboundContext,
                 *, allow_hold: bool = True) -> SendResult:
        from meta import get_meta_object
        from meta.core.hook_registry import get_hook

        _notif = get_hook('change.notification_service')
        action = normalize(document.action) or document.action
        if action not in SUPPORTED_ACTIONS:
            return self._rejected('unsupported_action', str(document.action))

        meta_object = get_meta_object(document.object_type)
        if meta_object is None:
            return self._rejected('unknown_object', document.object_type)

        instance_code, type_code, _body = parse_uid(document.uid)
        if type_code != type_code_for_table(meta_object.table_name):
            return self._rejected(
                'uid_type_mismatch',
                '%s 不属于 %s' % (type_code, meta_object.table_name),
            )

        # [S7 2026-11-21] 连接级入站协议参数（spec §12.18）；
        # 未配置策略 → 完全沿用 S6 判定。
        policy = self._resolve_policy(context, meta_object.id)
        if policy is not None and policy.get('action') == 'reject':
            return self._rejected('policy_reject', meta_object.id)

        table = meta_object.table_name
        columns = self._ds.get_table_columns(table) or {}
        if 'uid' not in columns:
            return self._rejected('uid_not_supported', table)

        tenant_id = int(context.tenant_id or 0)
        if tenant_id <= 0:
            return self._rejected(
                'no_tenant_context',
                '连接行未提供 tenant_id（不回落默认租户）',
            )

        allowed, update_skip = self._field_whitelist(meta_object, action)
        payload = dict(document.payload or {})
        # §12.16 行子表：lines 不是头表字段，先剥离再按白名单校验
        raw_lines = payload.pop(LINES_KEY, None)
        profile = getattr(meta_object, 'document_profile', None)

        # §12.18 lines 闭集：require / forbid 在结构解析前判定
        if policy is not None:
            lines_mode = str(policy.get('lines') or 'optional')
            if lines_mode == 'require' and raw_lines is None:
                return self._rejected('children_missing', str(LINES_KEY))
            if lines_mode == 'forbid' and raw_lines is not None:
                return self._rejected('children_not_supported', str(LINES_KEY))

        line_plan = None
        if raw_lines is not None:
            line_plan, line_problem = self._prepare_lines(profile, raw_lines, action)
            if line_problem:
                return SendResult(
                    TRANSPORT_RECEIVED, line_problem[0], document.uid,
                    line_problem[1],
                )

        data, problem = self._filter_payload(payload, allowed, update_skip)
        if problem:
            return self._rejected(problem[0], problem[1])

        sender = context.sender_instance or instance_code
        token = _notif.set_inbound_origin(sender)
        try:
            with tenant_scope(tenant_id):
                # [S8 2026-11-22] 策略 action=hold：行规则与字段白名单已校验，
                # 此处只暂存原始报文，不写业务表、不发 change_events。
                if allow_hold and policy is not None \
                        and policy.get('action') == 'hold':
                    hold = self._hold(
                        meta_object, document, context, tenant_id)
                    if hold.get('conflict'):
                        return SendResult(
                            TRANSPORT_RECEIVED, BUSINESS_DISPUTED,
                            document.uid, 'replay_conflict: 同消息 ID 报文不同')
                    return SendResult(
                        TRANSPORT_RECEIVED, BUSINESS_IN_PROGRESS,
                        document.uid, 'held: %s' % hold.get('id'))

                result = self._upsert(
                    meta_object, document, data, action, sender, columns,
                    policy=policy)
                if line_plan is not None \
                        and result.business_state == BUSINESS_ACCEPTED:
                    header = self._ds.find(
                        meta_object.table_name,
                        filters={'uid': document.uid}, limit=1)
                    if not header:
                        return self._rejected('write_failed', '头部行不可见')
                    return self._sync_lines(
                        document, profile, line_plan, header[0])
                return result
        finally:
            _notif.reset_inbound_origin(token)

    def _resolve_policy(self, context: InboundContext,
                        object_type: str) -> Optional[Dict[str, Any]]:
        """读连接行并解析对象策略；未配置 / 读不到 → ``None``（S6 行为）。"""
        from meta.core.collab_policy import resolve

        connection_id = int(getattr(context, 'connection_id', 0) or 0)
        if connection_id <= 0:
            return None
        try:
            rows = self._ds.find(
                'integration_connection',
                filters={'id': connection_id}, limit=1)
        except Exception as exc:  # noqa: BLE001 - 旧库无连接表
            logger.debug('[collab] 读取连接行失败 id=%s: %s', connection_id, exc)
            return None
        if not rows:
            return None
        return resolve(rows[0].get('inbound_policy'), object_type)

    def _hold(self, meta_object, document: OutboundDocument,
              context: InboundContext, tenant_id: int) -> Dict[str, Any]:
        """S8：把原始报文交给暂存表（不写业务表、不发 change_events）。"""
        from meta.core import collab_hold

        return collab_hold.create(
            self._ds,
            connection_id=int(getattr(context, 'connection_id', 0) or 0),
            peer_message_id=str(context.message_id or document.message_id or ''),
            uid=document.uid,
            object_type=meta_object.id,
            doc_version=int(document.doc_version or 0),
            action=str(document.action or ''),
            payload=dict(document.payload or {}),
            tenant_id=tenant_id,
            reason=collab_hold.REASON_POLICY_HOLD,
        )

    def _upsert(self, meta_object, document: OutboundDocument,
                data: Dict[str, Any], action: str, sender: str,
                columns: Mapping[str, Any],
                policy: Optional[Mapping[str, Any]] = None) -> SendResult:
        table = meta_object.table_name
        # §12.17 版本列只从 document.version_field 读；报文侧唯一事实是 doc_version
        profile = getattr(meta_object, 'document_profile', None)
        version_field = str(getattr(profile, 'version_field', '') or 'version')
        versioned = version_field in columns
        if versioned:
            data.pop(version_field, None)
        existing = self._ds.find(table, filters={'uid': document.uid}, limit=1)
        self._service.set_audit_user(user_name='instance:%s' % sender)

        if not existing:
            create_data = dict(data)
            create_data['uid'] = document.uid
            if versioned:
                create_data[version_field] = int(document.doc_version or 0)
            result = self._service.create(
                CreateRequest(object_type=meta_object.id, data=create_data)
            )
            return self._from_action_result(
                result, document.uid, 'created',
                '按 uid 新建失败',
            )

        row = existing[0]
        local_version = int(row.get(version_field) or 0) if versioned else 0
        changed = {
            key: value for key, value in data.items()
            if key in row and not _same(row.get(key), value)
        }
        if not changed:
            return SendResult(
                TRANSPORT_RECEIVED, BUSINESS_ACCEPTED, document.uid,
                'idempotent: 白名单字段值等价',
            )
        # §12.18 overwrite=false：头已存在且报文值有差异 → 不更新
        if policy is not None and policy.get('overwrite') is False:
            return SendResult(
                TRANSPORT_RECEIVED, BUSINESS_DISPUTED, document.uid,
                'exists: 连接策略 overwrite=false，头部已存在',
            )
        if versioned and document.doc_version < local_version:
            return SendResult(
                TRANSPORT_RECEIVED, BUSINESS_DISPUTED, document.uid,
                'stale_version: %s < %s' % (document.doc_version, local_version),
            )
        if versioned and document.doc_version == local_version:
            return SendResult(
                TRANSPORT_RECEIVED, BUSINESS_DISPUTED, document.uid,
                'version_conflict: %s' % document.doc_version,
            )
        if versioned:
            # 交给 ActionExecutor 做乐观锁：expected=本地版本 → 写入本地版本 +1
            changed[version_field] = local_version

        result = self._service.update(
            UpdateRequest(
                object_type=meta_object.id,
                id=row.get('id'),
                data=changed,
            )
        )
        # §12.17：采信后本地 version 必须等于报文 doc_version（跨版本号跳号时对齐）
        if versioned and getattr(result, 'success', False) \
                and int(document.doc_version) != local_version + 1:
            self._ds.update(
                table, row.get('id'),
                {version_field: int(document.doc_version)})
        return self._from_action_result(
            result, document.uid, 'updated',
            '按 uid 更新失败',
        )

    def _prepare_lines(self, profile, raw_lines, action: str):
        """校验行子表结构（写库前完成，避免头部被半途写入）。"""
        from meta import get_meta_object

        line_object = str(getattr(profile, 'line_object', '') or '')
        seq_field = str(getattr(profile, 'line_sequence_field', '') or '')
        child = get_meta_object(line_object) if line_object else None
        if child is None or not seq_field:
            return None, (BUSINESS_REJECTED,
                          'children_not_supported: %s' % LINES_KEY)
        if not isinstance(raw_lines, list):
            return None, (BUSINESS_REJECTED, 'line_invalid: lines 必须是列表')

        allowed, update_skip = self._field_whitelist(child, action)
        seen = set()
        plan = []
        for item in raw_lines:
            if not isinstance(item, Mapping):
                return None, (BUSINESS_REJECTED, 'line_invalid: 行必须是映射')
            seq = item.get(seq_field)
            if seq in (None, ''):
                return None, (BUSINESS_REJECTED,
                              'line_key_missing: %s' % seq_field)
            key = str(seq)
            if key in seen:
                return None, (BUSINESS_DISPUTED,
                              'line_ambiguous: %s=%s' % (seq_field, seq))
            seen.add(key)
            line_data, problem = self._filter_payload(item, allowed, update_skip)
            if problem:
                return None, (BUSINESS_REJECTED,
                              '%s: %s' % (problem[0], problem[1]))
            plan.append((key, line_data))
        return plan, None

    def _sync_lines(self, document: OutboundDocument, profile,
                    plan, header_row: Mapping[str, Any]) -> SendResult:
        """按 (父 uid 对应的本地头 id, 行号) 命中行，逐行走 ManageService。"""
        from meta import get_meta_object

        child = get_meta_object(profile.line_object)
        parent_field = str(getattr(profile, 'line_parent_field', '') or '')
        seq_field = str(getattr(profile, 'line_sequence_field', '') or '')
        header_id = header_row.get('id')
        existing = self._ds.find(child.table_name,
                                 filters={parent_field: header_id})
        by_key = {str(row.get(seq_field)): row for row in existing}

        changed = 0
        for key, line_data in plan:
            data = dict(line_data)
            data[parent_field] = header_id  # 父键强制指向本地头 id
            row = by_key.get(key)
            if row is None:
                result = self._service.create(
                    CreateRequest(object_type=child.id, data=data))
                fallback = '行新建失败'
            else:
                diff = {name: value for name, value in data.items()
                        if name in row and not _same(row.get(name), value)}
                if not diff:
                    continue
                result = self._service.update(
                    UpdateRequest(object_type=child.id, id=row.get('id'),
                                  data=diff))
                fallback = '行更新失败'
            if not getattr(result, 'success', False):
                detail = getattr(result, 'message', '') \
                    or getattr(result, 'error', '') or '未知错误'
                return SendResult(
                    TRANSPORT_RECEIVED, BUSINESS_DISPUTED, document.uid,
                    '%s: %s' % (fallback, detail),
                )
            changed += 1
        return SendResult(
            TRANSPORT_RECEIVED, BUSINESS_ACCEPTED, document.uid,
            'lines_synced: %d' % changed,
        )

    @staticmethod
    def _field_whitelist(meta_object, action: str) -> Tuple[Set[str], Set[str]]:
        """从对象 YAML 推导可写列；更新时额外返回跳过列。"""
        allowed: Set[str] = set()
        skip: Set[str] = set()
        for meta_field in getattr(meta_object, 'fields', []) or []:
            column = str(getattr(meta_field, 'db_column', '') or '')
            if not column or column in SYSTEM_COLUMNS:
                continue
            if getattr(meta_field, 'computed', False):
                continue
            storage = getattr(meta_field, 'storage', None)
            if storage is not None and str(getattr(storage, 'value', storage)) != 'stored':
                continue
            allowed.add(column)
            semantics = getattr(meta_field, 'semantics', None)
            if action == 'updated' and semantics is not None and any(
                bool(getattr(semantics, name, False))
                for name in UPDATE_READONLY_SEMANTICS
            ):
                skip.add(column)
        return allowed, skip

    @staticmethod
    def _filter_payload(payload: Mapping[str, Any], allowed: Set[str],
                        update_skip: Set[str]
                        ) -> Tuple[Dict[str, Any], Optional[Tuple[str, str]]]:
        """按白名单保留；未知字段 / 行子表显式拒绝，不静默丢弃。"""
        data: Dict[str, Any] = {}
        for key, value in payload.items():
            if key in SYSTEM_COLUMNS:
                continue
            if key not in allowed:
                if isinstance(value, list) and any(
                    isinstance(item, Mapping) for item in value
                ):
                    return {}, ('children_not_supported', str(key))
                return {}, ('unknown_field', str(key))
            if key in update_skip:
                continue
            data[key] = value
        return data, None

    @staticmethod
    def _from_action_result(result, uid: str, verb: str,
                            fallback: str) -> SendResult:
        if getattr(result, 'success', False):
            return SendResult(
                TRANSPORT_RECEIVED, BUSINESS_ACCEPTED, uid, verb,
            )
        detail = getattr(result, 'message', '') or getattr(result, 'error', '')
        return SendResult(
            TRANSPORT_RECEIVED, BUSINESS_DISPUTED, uid,
            '%s: %s' % (fallback, detail or '未知错误'),
        )

    @staticmethod
    def _rejected(reason: str, detail: str) -> SendResult:
        return SendResult(
            TRANSPORT_RECEIVED, BUSINESS_REJECTED, None,
            '%s: %s' % (reason, detail) if detail else reason,
        )

    # ------------------------------------------------------------------
    # 受理异常事件（S7.B，spec §12.19）
    # ------------------------------------------------------------------
    def _record_exception(self, document: OutboundDocument,
                          context: InboundContext, result: SendResult) -> None:
        """disputed / rejected 恰好写 1 条 ``collab.inbound_exception``。

        异常记账失败不得改变业务结论（已被调用方设为最终结果）。
        """
        if result.business_state not in (BUSINESS_DISPUTED, BUSINESS_REJECTED):
            return
        try:
            self._write_exception(document, context, result)
        except Exception as exc:  # noqa: BLE001 - 审计旁路，不影响受理结论
            logger.warning('[collab] 写入受理异常事件失败 uid=%s: %s',
                           document.uid, exc)

    def _write_exception(self, document: OutboundDocument,
                         context: InboundContext, result: SendResult) -> None:
        from meta import get_meta_object
        from meta.core.hook_registry import get_hook

        _notif = get_hook('change.notification_service')
        reason = str(result.detail or '').split(':', 1)[0].strip() or 'unknown'
        sender = (context.sender_instance or context.peer_instance_code or '')
        sender = sender.strip()
        if not sender:
            try:
                sender = parse_uid(document.uid)[0]
            except Exception:  # noqa: BLE001 - uid 不可解析
                sender = ''
        sender = sender or UNKNOWN_SENDER

        meta_object = get_meta_object(document.object_type)
        object_type = getattr(meta_object, 'id', None) or document.object_type
        object_id = 0
        if meta_object is not None:
            try:
                rows = self._ds.find(
                    meta_object.table_name,
                    filters={'uid': document.uid}, limit=1)
                if rows:
                    object_id = rows[0].get('id') or 0
            except Exception:  # noqa: BLE001 - 表不存在 / 旧库
                object_id = 0

        doc_version = int(document.doc_version or 0)
        if self._exception_exists(document.uid, doc_version, reason, sender):
            return

        payload = {
            'uid': document.uid,
            'action': document.action,
            'business_state': result.business_state,
            'reason': reason,
            'doc_version': doc_version,
            'connection_id': int(getattr(context, 'connection_id', 0) or 0),
        }
        service = _notif.ChangeNotificationService(self._ds)
        tenant_id = int(context.tenant_id or 0)

        def _publish() -> None:
            token = _notif.set_inbound_origin(sender)
            try:
                service.publish_event(_notif.ChangeEventRequest(
                    object_type=object_type,
                    object_id=object_id,
                    event_type=EXCEPTION_EVENT_TYPE,
                    payload=payload,
                    channels=['in_app'],
                    force=True,
                ))
            finally:
                _notif.reset_inbound_origin(token)

        if tenant_id > 0:
            with tenant_scope(tenant_id):
                _publish()
        else:
            _publish()

    def _exception_exists(self, uid: str, doc_version: int,
                          reason: str, sender: str) -> bool:
        """同一 (uid, doc_version, reason) 在去重窗口内是否已写过。"""
        return exception_exists(self._ds, uid, doc_version, reason, sender)
