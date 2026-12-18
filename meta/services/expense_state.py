# -*- coding: utf-8 -*-
"""费控领域状态流转适配（PF-01 / EX-01）。

平台唯一状态服务 = `meta.services.document_state_service`；本模块只做：
  · 错误码映射到费控历史错误码（保持 API/测试兼容）；
  · 传入费控表名与行版本。
状态合法性完全由 BO YAML `transitions` 派生图裁决，不接受调用方白名单。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from meta.services.document_state_service import (
    DocumentStateError,
    assert_action_allowed as _platform_assert_action,
    transition as _platform_transition,
)
from meta.services.expense_common import ExpenseError


def _map_error(exc: DocumentStateError, label: str, current: Any = None,
               target: Any = None) -> ExpenseError:
    if exc.code == 'E_RECORD_NOT_FOUND':
        return ExpenseError('expense_validation_error', exc.message, 404, exc.data)
    if exc.code == 'E_VERSION_CONFLICT':
        return ExpenseError('expense_concurrent_modification',
                            '%s已被其他操作修改，请刷新后重试' % label, 409, exc.data)
    if exc.code == 'E_STATE_NOT_EDITABLE':
        return ExpenseError('expense_claim_not_editable', exc.message, 422, exc.data)
    return ExpenseError(
        'expense_invalid_status_transition',
        '状态非法跃迁: %s → %s' % (current, target), 409, exc.data)


def assert_action(object_type: str, current_status: Any, action: str,
                  target_status: Optional[str] = None, *,
                  label: str = '单据') -> str:
    """声明驱动的动作前置校验；非法时抛费控统一错误码。"""
    try:
        return _platform_assert_action(object_type, current_status, action,
                                       target_status)
    except DocumentStateError as exc:
        raise _map_error(exc, label, current_status, target_status or action)


def transition(ds, object_type: str, table: str, row: Dict[str, Any],
               new_status: str, *, extra: Optional[Dict[str, Any]] = None,
               label: str = '单据', action: Optional[str] = None,
               actor: Any = None) -> Dict[str, Any]:
    """按 YAML transitions 派生图推进单据状态；返回更新后的行。"""
    version = row.get('version')
    try:
        return _platform_transition(
            ds, object_type, int(row['id']), new_status,
            action=action, table=table,
            expected_version=int(version) if version is not None else None,
            patch=extra, actor=actor)
    except DocumentStateError as exc:
        raise _map_error(exc, label, row.get('status'), new_status)


__all__ = ['assert_action', 'transition']
