# -*- coding: utf-8 -*-
"""平台单据状态流转服务（PF-01）。

唯一事实源：BO YAML 的 `states` 与 `rules[type=state_transition]`（经
`meta.core.state_machine_loader` 读取）。禁用手写 allowed_from 白名单。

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
from meta.core.state_machine_loader import get_state_machine


class DocumentStateError(DomainError):
    """状态迁移 / 乐观锁错误（平台统一错误码）。"""

    default_http_status = 409


def _rule_matches_action(rule: Any, action: str) -> bool:
    if not action:
        return False
    action_ref = str(getattr(rule, 'action_ref', '') or '')
    if action_ref == action:
        return True
    if action_ref.rsplit(':', 1)[-1] == action or action_ref.rsplit('.', 1)[-1] == action:
        return True
    return str(getattr(rule, 'id', '') or '') == action


def resolve_target_status(object_type: str, current_status: str,
                          action: str, state_field: str = 'status'
                          ) -> Optional[str]:
    """按 YAML 声明解析某动作在当前状态下的唯一目标状态；不唯一返回 None。"""
    machine = get_state_machine(object_type, state_field)
    if machine is None:
        return None
    targets = set()
    for rule in machine.rules:
        if not _rule_matches_action(rule, action):
            continue
        from_states = [str(s) for s in (getattr(rule, 'from_states', ()) or ())]
        if current_status not in from_states:
            continue
        target = str(getattr(rule, 'to_state', '') or '')
        if target:
            targets.add(target)
    return next(iter(targets)) if len(targets) == 1 else None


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

    machine = get_state_machine(object_type, status_field)
    target = to_status
    if target is None and action:
        target = resolve_target_status(object_type, current_status, action,
                                       state_field=status_field)
    if not target:
        raise DocumentStateError(
            'E_TRANSITION_NOT_ALLOWED',
            '无法解析目标状态: %s / action=%s / 当前=%s'
            % (object_type, action, current_status))
    target = str(target)
    if machine is None:
        raise DocumentStateError(
            'E_TRANSITION_NOT_ALLOWED',
            '对象未声明状态机: %s.%s' % (object_type, status_field))
    allowed = machine.can_transition(current_status, target)
    # 动作一致性校验：仅当 YAML 中存在该动作的声明规则时启用；
    # 内部分支（如生成付款指令驱动 approved→ready_for_payment）以迁移边为准。
    if action and any(_rule_matches_action(rule, action) for rule in machine.rules):
        action_allowed = any(
            _rule_matches_action(rule, action)
            and current_status in [str(s) for s in (getattr(rule, 'from_states', ()) or ())]
            and str(getattr(rule, 'to_state', '') or '') == target
            for rule in machine.rules)
        allowed = allowed and action_allowed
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


__all__ = ['DocumentStateError', 'resolve_target_status', 'transition']
