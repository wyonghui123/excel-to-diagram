# -*- coding: utf-8 -*-
"""平台单据状态流转服务（PF-01）。

唯一事实源：BO YAML 的 `states` 与顶层 `transitions`（经
`meta.core.transition_engine.build_state_graph` 构建）。禁用手写 allowed_from 白名单。

调用约定：
  · 在调用方事务内执行（本服务不提交事务）；
  · 先按当前状态 + 目标状态校验 YAML 迁移边，再做乐观锁更新；
  · 审计 / outbox 副作用可选传入；仅当调用方未自行记录时由本服务统一写入。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from meta.core.domain_error import DomainError
from meta.core.domain_repo import (
    audit as write_audit,
    emit_event,
    fetch_one,
    has_column,
    update_row,
)
from meta.core.metadata_resolver import MetadataResolver
from meta.core.transition_engine import build_state_graph


class DocumentStateError(DomainError):
    """状态迁移 / 乐观锁错误（平台统一错误码）。"""

    default_http_status = 409


def resolve_target_status(object_type: str, current_status: str,
                          action: str, state_field: str = 'status'
                          ) -> Optional[str]:
    """按 YAML transitions 声明解析某动作在当前状态下的唯一目标状态；不唯一返回 None。"""
    graph = build_state_graph(object_type, state_field)
    if graph is None:
        return None
    targets = graph.targets_for_action(current_status, action)
    return targets[0] if len(targets) == 1 else None


def assert_action_allowed(object_type: str, current_status: Any,
                          action: str, target_status: Optional[str] = None,
                          state_field: str = 'status') -> str:
    """声明驱动的前置校验：当前状态 + 动作是否允许（不写库）。

    返回目标状态；非法时抛 ``DocumentStateError('E_TRANSITION_NOT_ALLOWED')``。
    """
    graph = build_state_graph(object_type, state_field)
    if graph is None:
        raise DocumentStateError(
            'E_TRANSITION_NOT_ALLOWED',
            '对象未声明状态机: %s.%s' % (object_type, state_field))
    targets = list(graph.targets_for_action(str(current_status or ''), action))
    if target_status is not None:
        targets = [item for item in targets if item == str(target_status)]
    if not targets:
        raise DocumentStateError(
            'E_TRANSITION_NOT_ALLOWED',
            '状态非法跃迁: %s.%s %s --%s--> %s' % (
                object_type, state_field, current_status, action,
                target_status or '*'))
    return targets[0]


def assert_editable(ds, object_type: str, record_id: int, *,
                    table: Optional[str] = None,
                    state_field: str = 'status',
                    id_field: str = 'id') -> Dict[str, Any]:
    """声明驱动可编辑态校验（读取 ``document.editable_states``）。

    当前状态不在声明可编辑态内时抛 ``DocumentStateError('E_STATE_NOT_EDITABLE')``。
    """
    if table is None:
        table = MetadataResolver.table_name(object_type)
    row = fetch_one(
        ds, 'SELECT * FROM %s WHERE %s = ?' % (table, id_field),
        (int(record_id),), table)
    if not row:
        raise DocumentStateError('E_RECORD_NOT_FOUND',
                                 '%s 不存在: %s' % (object_type, record_id), 404)
    graph = build_state_graph(object_type, state_field)
    if graph is None:
        raise DocumentStateError(
            'E_TRANSITION_NOT_ALLOWED',
            '对象未声明状态机: %s.%s' % (object_type, state_field))
    current = str(row.get(state_field) or '')
    if current not in graph.editable_states:
        raise DocumentStateError(
            'E_STATE_NOT_EDITABLE',
            '%s 当前状态不可编辑: %s' % (object_type, current))
    return row


def transition(ds, object_type: str, record_id: int, to_status: Optional[str] = None,
               *, action: Optional[str] = None, table: Optional[str] = None,
               id_field: str = 'id', status_field: str = 'status',
               version_field: str = 'version',
               expected_version: Optional[int] = None,
               patch: Optional[Dict[str, Any]] = None,
               reason: Optional[str] = None, actor: Any = None,
               audit_action: Optional[str] = None,
               event_name: Optional[str] = None,
               event_payload: Optional[Dict[str, Any]] = None,
               audit: bool = False, emit: bool = False) -> Dict[str, Any]:
    """按 YAML 迁移边执行单据状态跃迁。

    参数:
      object_type: BO id（与 YAML 文件名/对象 id 一致）
      to_status: 目标状态；为空时由 action 在当前状态下解析唯一目标
      action: 动作名（`submit`/`expense_claim:submit`/rule id 均可）
      table: 表名；默认经 MetadataResolver 解析 BO 表名
      patch: 同步写入的业务字段
      audit_action / event_name: 非空时写审计 / outbox（供未自行记录调用方的通用入口）
    """
    if table is None:
        table = MetadataResolver.table_name(object_type)
    row = fetch_one(
        ds, 'SELECT * FROM %s WHERE %s = ?' % (table, id_field),
        (int(record_id),), table)
    if not row:
        raise DocumentStateError('E_RECORD_NOT_FOUND',
                                 '%s 不存在: %s' % (object_type, record_id), 404)
    current_status = str(row.get(status_field) or '')
    version_col_exists = has_column(ds, table, version_field)
    current_version = int(row.get(version_field) or 0) if version_col_exists else None
    if expected_version is not None and version_col_exists \
            and int(expected_version) != int(current_version or 0):
        raise DocumentStateError('E_VERSION_CONFLICT',
                                 '%s 已被其他操作修改，请刷新后重试' % object_type)

    graph = build_state_graph(object_type, status_field)
    if graph is None:
        raise DocumentStateError(
            'E_TRANSITION_NOT_ALLOWED',
            '对象未声明状态机: %s.%s' % (object_type, status_field))
    target = to_status
    if target is None and action:
        targets = graph.targets_for_action(current_status, action)
        target = targets[0] if len(targets) == 1 else None
    if not target:
        raise DocumentStateError(
            'E_TRANSITION_NOT_ALLOWED',
            '无法解析目标状态: %s / action=%s / 当前=%s'
            % (object_type, action, current_status))
    target = str(target)
    allowed = graph.can_transition(current_status, target)
    # 动作一致性校验：传入 action 时必须命中声明边 (from, action → target)
    if action:
        action_edges = graph.edges_from(current_status, action)
        allowed = any(edge.to_state == target for edge in action_edges)
    if not allowed:
        raise DocumentStateError(
            'E_TRANSITION_NOT_ALLOWED',
            '状态非法跃迁: %s.%s %s → %s' % (
                object_type, current_status, target,
                (' action=%s' % action) if action else ''))

    updates: Dict[str, Any] = {status_field: target}
    if patch:
        updates.update(patch)
    if version_col_exists:
        updates[version_field] = int(current_version or 0) + 1
    lock_version = (int(expected_version)
                    if expected_version is not None else current_version)
    rowcount = update_row(ds, table, int(record_id), updates,
                          expected_version=lock_version if version_col_exists else None,
                          version_field=version_field)
    if rowcount == 0:
        raise DocumentStateError('E_VERSION_CONFLICT',
                                 '%s 已被其他操作修改，请刷新后重试' % object_type)

    updated = fetch_one(
        ds, 'SELECT * FROM %s WHERE %s = ?' % (table, id_field),
        (int(record_id),), table)
    if audit and audit_action:
        write_audit(ds, object_type, record_id, audit_action, before=row,
                    after=updated, actor=actor, reason=reason)
    if emit and event_name:
        emit_event(ds, event_name, object_type, record_id,
                   event_payload or {'from': current_status, 'to': target,
                                     'action': action})
    return updated or {}


__all__ = ['DocumentStateError', 'assert_action_allowed', 'assert_editable',
           'resolve_target_status', 'transition']
