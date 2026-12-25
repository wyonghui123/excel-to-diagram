# -*- coding: utf-8 -*-
"""字段写守卫（EX-07）：从 BO YAML 字段策略派生禁止/只读字段，不维护代码黑名单。

[DTBO-10 2026-12-25] 唯一求值链路：
  `field_policy_model.normalize_field_policies(load_declaration(...), include_field_freezes=True)`
  → `FieldPolicyEngine.matches` 计算 `effect in {readonly, forbidden}` 且 `when` 命中的字段并集，
  `freeze_all_except/except` 展开为「对象全部字段 - except 白名单」（与 `field_freeze.assert_unlocked` 同口径）。

口径:
  · `state_field_policies` / `field_policies` / `field_freezes` 中 effect=readonly/forbidden
    的字段，在匹配 `when` 时禁止出现在用户 payload；
  · `document.snapshot_fields` 为快照字段，更新时禁止覆盖；
  · 任一 payload 含禁止字段 → 抛 DomainError('expense_field_readonly', http 422)。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, Set

from meta.core.declaration_loader import load_declaration
from meta.core.domain_error import DomainError
from meta.core.field_policy_model import (
    EFFECT_READONLY,
    expand_fields,
    normalize_field_policies,
)
from meta.services.field_policy_engine import FieldPolicyEngine, PolicyContext

_WRITE_EFFECTS = (EFFECT_READONLY, 'forbidden')
_ENGINE = FieldPolicyEngine()


def readonly_fields(object_type: str, state: Any = None,
                    *, include_snapshots: bool = True) -> Set[str]:
    """返回当前状态下禁止用户写入的字段集合（全部来自 YAML 声明，经归一模型求值）。"""
    doc = load_declaration(object_type) or {}
    if not isinstance(doc, dict):
        return set()
    fields: Set[str] = set()
    context = PolicyContext(state=str(state) if state is not None else None)
    try:
        policy_set = normalize_field_policies(doc, include_field_freezes=True)
    except ValueError:
        policy_set = None
    if policy_set is not None:
        all_fields = [str(item.get('id')) for item in (doc.get('fields') or [])
                      if isinstance(item, dict) and item.get('id')]
        for entry in policy_set.entries:
            if entry.effect not in _WRITE_EFFECTS:
                continue
            if not _ENGINE.matches(entry, context):
                continue
            fields.update(expand_fields(entry, all_fields))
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
