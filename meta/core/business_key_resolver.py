# -*- coding: utf-8 -*-
"""身份语义单一解析器（Spec: docs/specs/spec-business-key-identity-2026-11-20；
SSOT 修订：docs/specs/spec-tenant-bo-generalization-2026-12-24.md §9 / §10）。

[identity-contract W3 2026-12-24] 方案 S（单一事实）落地：

1. ``alternative_keys``                    —— 命名/查询键（primary 优先）
2. canonical 顶层 ``semantics.business_key`` —— 唯一业务身份声明（直接进入身份组）
3. ``field.semantics.business_key``        —— **legacy**：仅当对象无 canonical 顶层声明时兜底
4. ``import_export.conflict_key``          —— **退出身份组**（仅导入策略，走显式 API
   :func:`import_conflict_key`）

解析产出 ``BusinessKeyGroup``；唯一性校验、按键反查都只能消费本模块结果（R9 / R10）。
组来源/顺序/兜底/支配规则由 ``meta/config/identity_policy.yaml`` 驱动，
统一由 ``identity_contract`` 编译（本模块不另写一套解析）。

支配消解（domination）：若某组字段集合是另一组的**真子集**，丢弃该组。
典型例子 ``version``：canonical 为 ``(product_id, name)``，legacy 字段 ``name``
被 canonical 包含 —— 只按组合键的唯一性裁决，单列 ``name`` 不单独建约束。

DDL 唯一索引兼容：``resolve_index_keys`` 仍按历史口径（alternative_key + field 级
business_key + conflict_key）产出，保证 ``sync_schema --check`` 零 diff；
该口径在 I3 ``UniqueIndexPlanner`` 落地后由 canonical 组统一替代。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional, Sequence, Tuple

from meta.core.identity_contract import (
    SOURCE_ALTERNATIVE,
    SOURCE_BUSINESS,
    SOURCE_CONFLICT,
    declared_identity_groups,
    legacy_field_business_key,
    resolve_identity_groups,
)

#: 参与「建唯一索引」的来源（历史兼容口径；见模块 docstring）
INDEX_SOURCES = (SOURCE_ALTERNATIVE, SOURCE_CONFLICT)

__all__ = [
    'BusinessKeyGroup',
    'SOURCE_ALTERNATIVE',
    'SOURCE_BUSINESS',
    'SOURCE_CONFLICT',
    'INDEX_SOURCES',
    'split_conflict_key',
    'resolve_business_keys',
    'resolve_unique_keys',
    'resolve_index_keys',
    'resolve_primary_key',
    'resolve_lookup_keys',
    'import_conflict_key',
    'group_db_columns',
    'unique_index_name',
]


@dataclass(frozen=True)
class BusinessKeyGroup:
    """一组身份键声明（字段 id 元组，保持声明顺序）。"""

    source: str
    key_id: str
    field_ids: Tuple[str, ...]
    unique: bool = True
    lookup: bool = True


def _is_virtual(field: Any) -> bool:
    storage = getattr(field, "storage", None)
    storage_value = getattr(storage, "value", storage)
    if storage_value == "virtual":
        return True
    semantics = getattr(field, "semantics", None)
    return bool(getattr(semantics, "virtual", False))


def _field_map(meta_object: Any) -> dict:
    return {f.id: f for f in (getattr(meta_object, "fields", None) or [])}


def _normalize(meta_object: Any, field_ids: Sequence[str]) -> Optional[Tuple[str, ...]]:
    """字段全部存在且非 virtual 才返回规范化元组，否则 None（整组跳过）。"""
    fields = _field_map(meta_object)
    normalized: List[str] = []
    for field_id in field_ids:
        if not isinstance(field_id, str) or not field_id.strip():
            return None
        field_id = field_id.strip()
        field = fields.get(field_id)
        if field is None or _is_virtual(field):
            return None
        normalized.append(field_id)
    return tuple(normalized) if normalized else None


def split_conflict_key(raw: Any) -> Tuple[str, ...]:
    """拆分 ``conflict_key``：兼容英文/中文逗号，去空去空白（仅导入策略使用）。"""
    if not raw or not isinstance(raw, str):
        return ()
    normalized = raw.replace("，", ",")
    return tuple(part.strip() for part in normalized.split(",") if part.strip())


def _to_group(spec: dict) -> BusinessKeyGroup:
    return BusinessKeyGroup(
        source=spec["source"],
        key_id=spec["key_id"],
        field_ids=tuple(spec["fields"]),
        unique=bool(spec.get("unique", True)),
        lookup=bool(spec.get("lookup", False)),
    )


def resolve_business_keys(meta_object: Any) -> List[BusinessKeyGroup]:
    """按策略返回身份组声明（alt + canonical；legacy 字段仅无 canonical 时兜底）。

    ``import_export.conflict_key`` 不进入身份组（见 :func:`import_conflict_key`）。
    """
    return [_to_group(spec) for spec in declared_identity_groups(meta_object)]


def resolve_unique_keys(meta_object: Any) -> List[BusinessKeyGroup]:
    """唯一性裁决口径：unique 组 + 支配消解（被更宽组包含的组丢弃）。"""
    specs = resolve_identity_groups(meta_object, unique_only=True)
    return [_to_group(spec) for spec in specs]


def _dedupe_groups(groups: List[BusinessKeyGroup]) -> List[BusinessKeyGroup]:
    deduped: List[BusinessKeyGroup] = []
    positions = {}
    for group in groups:
        position = positions.get(group.field_ids)
        if position is None:
            positions[group.field_ids] = len(deduped)
            deduped.append(group)
            continue
        existing = deduped[position]
        if (group.unique and not existing.unique) or (group.lookup and not existing.lookup):
            alternative = next(
                (g for g in (existing, group) if g.source == SOURCE_ALTERNATIVE), None)
            if alternative is not None and alternative.lookup:
                source, key_id = alternative.source, alternative.key_id
            elif group.unique and not existing.unique:
                source, key_id = group.source, group.key_id
            else:
                source, key_id = existing.source, existing.key_id
            deduped[position] = BusinessKeyGroup(
                source=source,
                key_id=key_id,
                field_ids=existing.field_ids,
                unique=existing.unique or group.unique,
                lookup=existing.lookup or group.lookup,
            )
    return deduped


def _legacy_index_groups(meta_object: Any) -> List[BusinessKeyGroup]:
    """DDL 索引兼容口径（I3 UniqueIndexPlanner 前的过渡实现）。

    与历史实现保持一致：来源 = alternative_keys + field 级 business_key +
    import_export.conflict_key（仅用于 schema_generator / v318 迁移），
    不随 canonical 进入而新增/减少索引，保证 ``sync_schema --check`` 零 diff。
    运行期身份裁决不得使用本函数。
    """
    groups: List[BusinessKeyGroup] = []

    alternative_keys = list(getattr(meta_object, "alternative_keys", None) or [])
    alternative_keys.sort(key=lambda key: 0 if getattr(key, "primary", False) else 1)
    for key in alternative_keys:
        field_ids = _normalize(meta_object, getattr(key, "fields", None) or [])
        if field_ids is None:
            continue
        groups.append(BusinessKeyGroup(
            source=SOURCE_ALTERNATIVE,
            key_id=str(getattr(key, "id", "") or ""),
            field_ids=field_ids,
            unique=bool(getattr(key, "unique", True)),
            lookup=bool(getattr(key, "lookup", False)),
        ))

    legacy = _normalize(meta_object, legacy_field_business_key(meta_object))
    if legacy:
        groups.append(BusinessKeyGroup(
            source=SOURCE_BUSINESS,
            key_id=SOURCE_BUSINESS,
            field_ids=legacy,
            unique=True,
            lookup=False,
        ))

    import_export = getattr(meta_object, "import_export", None)
    conflict_key = _normalize(
        meta_object, split_conflict_key(getattr(import_export, "conflict_key", "")))
    if conflict_key:
        groups.append(BusinessKeyGroup(
            source=SOURCE_CONFLICT,
            key_id=SOURCE_CONFLICT,
            field_ids=conflict_key,
            unique=True,
            lookup=False,
        ))
    return _dedupe_groups(groups)


def resolve_index_keys(meta_object: Any) -> List[BusinessKeyGroup]:
    """建唯一索引口径：历史兼容来源（alternative_key / conflict_key），含支配消解。"""
    unique_groups = [g for g in _legacy_index_groups(meta_object) if g.unique]
    result: List[BusinessKeyGroup] = []
    for group in unique_groups:
        own = set(group.field_ids)
        dominated = any(
            own < set(other.field_ids) for other in unique_groups if other is not group
        )
        if not dominated:
            result.append(group)
    return [g for g in result if g.source in INDEX_SOURCES]


def resolve_primary_key(meta_object: Any) -> Optional[BusinessKeyGroup]:
    """主身份键：显式 primary 替代键 → 第一个 unique 组 → None。"""
    for key in (getattr(meta_object, "alternative_keys", None) or []):
        if not getattr(key, "primary", False):
            continue
        field_ids = _normalize(meta_object, getattr(key, "fields", None) or [])
        if field_ids is None:
            continue
        return BusinessKeyGroup(
            source=SOURCE_ALTERNATIVE,
            key_id=str(getattr(key, "id", "") or ""),
            field_ids=field_ids,
            unique=bool(getattr(key, "unique", True)),
            lookup=bool(getattr(key, "lookup", False)),
        )
    unique_groups = resolve_unique_keys(meta_object)
    return unique_groups[0] if unique_groups else None


def resolve_lookup_keys(meta_object: Any) -> List[BusinessKeyGroup]:
    """按键反查口径：仅显式 ``lookup: true`` 的替代键（canonical / legacy 不开放）。"""
    return [
        g for g in resolve_business_keys(meta_object)
        if g.source == SOURCE_ALTERNATIVE and g.lookup
    ]


def import_conflict_key(meta_object: Any) -> Optional[BusinessKeyGroup]:
    """导入冲突策略键（显式 API；不再参与身份组 / 唯一性预校验 / 反查）。"""
    import_export = getattr(meta_object, "import_export", None)
    conflict_key = _normalize(
        meta_object, split_conflict_key(getattr(import_export, "conflict_key", "")))
    if not conflict_key:
        return None
    return BusinessKeyGroup(
        source=SOURCE_CONFLICT,
        key_id=SOURCE_CONFLICT,
        field_ids=conflict_key,
        unique=True,
        lookup=False,
    )


def group_db_columns(meta_object: Any,
                     group: BusinessKeyGroup) -> Optional[Tuple[str, ...]]:
    """把字段 id 组转成 db 列元组；缺列/非持久化返回 None。"""
    fields = _field_map(meta_object)
    columns: List[str] = []
    for field_id in group.field_ids:
        field = fields.get(field_id)
        column = getattr(field, "db_column", "") if field is not None else ""
        if not column:
            return None
        columns.append(column)
    return tuple(columns)


def unique_index_name(table_name: str, db_columns: Sequence[str]) -> str:
    """唯一索引命名唯一实现（生成器与迁移共用，禁止各自拼接）。"""
    return "uidx_{0}_{1}".format(table_name, "_".join(str(c) for c in db_columns))
