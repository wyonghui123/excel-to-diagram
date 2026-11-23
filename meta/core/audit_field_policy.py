# -*- coding: utf-8 -*-
"""[P4-5b 2026-11-23] 审计字段跟踪策略（唯一解析点）。

语义单一来源：对象 YAML 的 `audit.<action>.{enabled,fields,exclude}`。
本模块只做三件事，不访问 DB：

  · resolve_tracking(meta_object, action) —— 读已解析的 AuditConfig；
  · resolve_field_names(tracking, all_fields) —— 「哪些字段要被记录」；
  · select_changes(tracking, old_row, new_row) —— 「哪些字段真的变了」。

`AuditInterceptor`（Kernel CRUD 路径）与 `TransitionService`（状态动作路径）
共用这里的实现，避免两条写入路径对同一份声明给出不同解释。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core.action_constants import CRUD_UPDATE

#: business_only 模式排除的系统字段（与 AuditInterceptor 既有口径一致）
SYSTEM_FIELDS = frozenset({
    'id', 'created_at', 'created_by', 'updated_at', 'updated_by',
    'version', 'is_deleted', 'tenant_id',
})

#: 支持的字段选择语义；显式字段列表单独用 'explicit' 表示
FIELD_MODES = frozenset({'all', 'changed_only', 'business_only'})


@dataclass(frozen=True)
class FieldTracking:
    """一次动作的字段跟踪配置（已归一化）。"""

    enabled: bool = False
    mode: str = 'changed_only'
    fields: Tuple[str, ...] = ()
    exclude: Tuple[str, ...] = ()


DISABLED = FieldTracking()


def resolve_tracking(meta_object: Any, action: str = CRUD_UPDATE) -> FieldTracking:
    """读取对象审计声明；任何缺失/关闭都返回 DISABLED（零写入）。

    `action` 用平台动作常量（`crud_create` / `crud_update` / `crud_delete`），
    与 `AuditConfig.get_action_config` 的键一致——不是 YAML 里的短名。
    """
    audit = getattr(meta_object, 'audit', None) if meta_object is not None else None
    if audit is None or not getattr(audit, 'enabled', False):
        return DISABLED
    config = audit.get_action_config(action)
    if config is None or not getattr(config, 'enabled', False):
        return DISABLED
    return tracking_from_config(config)


def tracking_from_config(config: Any) -> FieldTracking:
    """把 AuditActionConfig 归一化为 FieldTracking（供两条审计路径共用）。"""
    raw = getattr(config, 'fields', None)
    if isinstance(raw, (list, tuple, set)):
        mode, fields = 'explicit', tuple(str(item) for item in raw)
    else:
        mode = str(raw or 'changed_only')
        if mode not in FIELD_MODES:
            mode = 'changed_only'
        fields = ()
    exclude = tuple(str(item) for item in (getattr(config, 'exclude', None) or ()))
    return FieldTracking(True, mode, fields, exclude)


def resolve_field_names(tracking: FieldTracking,
                        all_fields: Iterable[str]) -> List[str]:
    """按模式得到候选字段（changed_only 的「是否变化」由调用方过滤）。"""
    if not tracking.enabled:
        return []
    candidates: Sequence[str]
    if tracking.mode == 'explicit':
        candidates = tracking.fields
    elif tracking.mode == 'business_only':
        candidates = [name for name in all_fields
                      if name not in SYSTEM_FIELDS]
    else:  # all / changed_only
        candidates = list(all_fields)
    return [name for name in candidates if name not in tracking.exclude]


def _same_value(left: Any, right: Any) -> bool:
    """审计比较：宽松等值（类型不同但字面相同视为未变）。"""
    if left is None and right is None:
        return True
    return str(left) == str(right)


def select_changes(tracking: FieldTracking,
                   old_row: Optional[Mapping[str, Any]],
                   new_values: Mapping[str, Any],
                   all_fields: Optional[Iterable[str]] = None
                   ) -> Dict[str, Tuple[Any, Any]]:
    """返回 {field: (old, new)}；只包含策略允许且确实变化的字段。

    `new_values` 是本事务实际写入的字段集合（状态列 / extra_fields /
    determinations 输出），不要求包含整行。
    """
    if not tracking.enabled:
        return {}
    allowed = resolve_field_names(
        tracking, all_fields if all_fields is not None else new_values.keys())
    allowed_set = set(allowed)
    changes: Dict[str, Tuple[Any, Any]] = {}
    for name, new_value in new_values.items():
        if name not in allowed_set:
            continue
        old_value = old_row.get(name) if old_row else None
        if _same_value(old_value, new_value):
            continue
        changes[name] = (old_value, new_value)
    return changes


__all__ = [
    'DISABLED', 'FIELD_MODES', 'FieldTracking', 'SYSTEM_FIELDS',
    'resolve_field_names', 'resolve_tracking', 'select_changes',
    'tracking_from_config',
]
