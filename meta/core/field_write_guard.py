# -*- coding: utf-8 -*-
"""字段写守卫（EX-07）：从 BO YAML 字段策略派生禁止/只读字段，不维护代码黑名单。

口径:
  · `field_policies` / `field_freezes` 中 effect=readonly/forbidden 的字段，
    在匹配 `when.state`（'all' 或状态列表）时禁止出现在用户 payload；
  · `document.snapshot_fields` 为快照字段，更新时禁止覆盖；
  · 任一 payload 含禁止字段 → 抛 DomainError('expense_field_readonly', http 422)。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, Set

from meta.core.declaration_loader import load_declaration
from meta.core.domain_error import DomainError


def _state_matches(when: Dict[str, Any], state: Any) -> bool:
    cond = (when or {}).get('state')
    if cond in (None, 'all'):
        return True
    if isinstance(cond, (list, tuple, set)):
        return 'all' in cond or (state is not None and str(state) in
                                 {str(item) for item in cond})
    return state is not None and str(state) == str(cond)


def readonly_fields(object_type: str, state: Any = None,
                    *, include_snapshots: bool = True) -> Set[str]:
    """返回当前状态下禁止用户写入的字段集合（全部来自 YAML 声明）。"""
    doc = load_declaration(object_type) or {}
    fields: Set[str] = set()
    policies = doc.get('field_policies') or []
    if isinstance(policies, dict):
        items = []
        for key, value in policies.items():
            if isinstance(value, dict):
                entry = dict(value)
                entry.setdefault('fields', [key])
                items.append(entry)
    else:
        items = [item for item in policies if isinstance(item, dict)]
    items += [item for item in (doc.get('field_freezes') or [])
              if isinstance(item, dict)]
    for item in items:
        effect = str(item.get('effect') or '').lower()
        if effect not in ('readonly', 'forbidden'):
            continue
        if state is not None and not _state_matches(item.get('when') or {}, state):
            continue
        if state is None and not _state_matches(item.get('when') or {}, 'all'):
            # 无状态上下文时只取 state=all 的声明
            when = item.get('when') or {}
            if when.get('state') not in (None, 'all') and 'all' not in (
                    when.get('state') if isinstance(when.get('state'), (list, tuple, set)) else []):
                continue
        fields.update(str(f) for f in (item.get('fields') or []))
    if include_snapshots:
        document = doc.get('document') or {}
        if isinstance(document, dict):
            fields.update(str(f) for f in (document.get('snapshot_fields') or []))
    return {field for field in fields if field}


def assert_payload_writable(ds, object_type: str, payload: Dict[str, Any],
                            state: Any = None, *,
                            ignore: Iterable[str] = ()) -> None:
    """用户 payload 写入前校验；含只读/派生/冻结字段抛 422 expense_field_readonly。"""
    if not isinstance(payload, dict):
        return
    blocked = sorted((readonly_fields(object_type, state) & set(payload)) - set(ignore))
    if blocked:
        raise DomainError(
            'expense_field_readonly',
            '字段只读/派生，禁止通过接口写入: %s' % ', '.join(blocked),
            422, {'fields': blocked, 'object_type': object_type})


__all__ = ['assert_payload_writable', 'readonly_fields']
