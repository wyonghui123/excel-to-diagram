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
from typing import Any, Dict, Mapping, Optional, Set, Tuple

from meta.core.change_event_types import normalize
from meta.core.collaboration_port import (
    BUSINESS_ACCEPTED,
    BUSINESS_DISPUTED,
    BUSINESS_REJECTED,
    TRANSPORT_RECEIVED,
    InboundContext,
    OutboundDocument,
    SendResult,
)
from meta.core.tenant_context import tenant_scope
from meta.core.uid import UidError, parse_uid, type_code_for_table
from meta.services.change_notification_service import (
    reset_inbound_origin,
    set_inbound_origin,
)
from meta.services.manage_service import CreateRequest, ManageService, UpdateRequest

logger = logging.getLogger(__name__)

__all__ = ['InboundContext', 'ServiceInboundReceiver']

#: 由框架维护的列：入站不覆盖、不视为未知字段
SYSTEM_COLUMNS = frozenset({
    'id', 'uid', 'tenant_id',
    'created_at', 'created_by', 'updated_at', 'updated_by',
})

#: 更新时即使出现在白名单也要跳过的语义标记（发送方全量快照必然携带）
UPDATE_READONLY_SEMANTICS = ('immutable', 'parent_key', 'readonly_always')

#: 可落库的动作（canonical 过去式）；其余显式拒绝
SUPPORTED_ACTIONS = frozenset({'created', 'updated'})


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
        self._service = ManageService(data_source)

    # ------------------------------------------------------------------
    # ExchangeReceiver
    # ------------------------------------------------------------------
    def receive(self, document: OutboundDocument,
                context: Optional[InboundContext] = None) -> SendResult:
        context = context or InboundContext()
        try:
            return self._receive(document, context)
        except UidError as exc:
            return self._rejected('uid_type_mismatch', str(exc))
        except Exception as exc:  # noqa: BLE001 - 接收端异常必须转成业务结论
            logger.error('入站落库失败: uid=%s err=%s', document.uid, exc,
                         exc_info=True)
            return self._rejected('write_failed', str(exc))

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _receive(self, document: OutboundDocument,
                 context: InboundContext) -> SendResult:
        from meta import get_meta_object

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
        data, problem = self._filter_payload(payload, allowed, update_skip)
        if problem:
            return self._rejected(problem[0], problem[1])

        sender = context.sender_instance or instance_code
        token = set_inbound_origin(sender)
        try:
            with tenant_scope(tenant_id):
                return self._upsert(meta_object, document, data, action, sender)
        finally:
            reset_inbound_origin(token)

    def _upsert(self, meta_object, document: OutboundDocument,
                data: Dict[str, Any], action: str, sender: str) -> SendResult:
        table = meta_object.table_name
        existing = self._ds.find(table, filters={'uid': document.uid}, limit=1)
        self._service.set_audit_user(user_name='instance:%s' % sender)

        if not existing:
            create_data = dict(data)
            create_data['uid'] = document.uid
            result = self._service.create(
                CreateRequest(object_type=meta_object.id, data=create_data)
            )
            return self._from_action_result(
                result, document.uid, 'created',
                '按 uid 新建失败',
            )

        row = existing[0]
        changed = {
            key: value for key, value in data.items()
            if key in row and not _same(row.get(key), value)
        }
        if not changed:
            return SendResult(
                TRANSPORT_RECEIVED, BUSINESS_ACCEPTED, document.uid,
                'idempotent: 白名单字段值等价',
            )

        result = self._service.update(
            UpdateRequest(
                object_type=meta_object.id,
                id=row.get('id'),
                data=changed,
            )
        )
        return self._from_action_result(
            result, document.uid, 'updated',
            '按 uid 更新失败',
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
