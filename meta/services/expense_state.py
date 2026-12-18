# -*- coding: utf-8 -*-
"""费控领域状态流转适配（PF-01）。

平台唯一状态服务 = `meta.services.document_state_service`；本模块只做：
  · 错误码映射到费控历史错误码（保持 API/测试兼容）；
  · 传入费控表名与行版本。
状态合法性完全由 BO YAML 迁移边裁决，不再读取调用方 allowed_from 白名单。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.document_state_service import (
    DocumentStateError,
    transition as _platform_transition,
)
from meta.services.expense_common import ExpenseError


def transition(ds, object_type: str, table: str, row: Dict[str, Any],
               new_status: str, *, extra: Optional[Dict[str, Any]] = None,
               allowed_from: Optional[List[str]] = None,
               label: str = '单据', action: Optional[str] = None,
               actor: Any = None) -> Dict[str, Any]:
    """按 YAML 迁移边推进单据状态；返回更新后的行。"""
    version = row.get('version')
    try:
        return _platform_transition(
            ds, object_type, int(row['id']), new_status,
            action=action, table=table,
            expected_version=int(version) if version is not None else None,
            patch=extra, actor=actor)
    except DocumentStateError as exc:
        if exc.code == 'E_RECORD_NOT_FOUND':
            raise ExpenseError('expense_validation_error',
                               exc.message, 404, exc.data)
        if exc.code == 'E_VERSION_CONFLICT':
            raise ExpenseError('expense_concurrent_modification',
                               '%s已被其他操作修改，请刷新后重试' % label,
                               409, exc.data)
        raise ExpenseError(
            'expense_invalid_status_transition',
            '状态非法跃迁: %s → %s' % (row.get('status'), new_status),
            409, exc.data)


__all__ = ['transition']
