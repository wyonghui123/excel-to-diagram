# -*- coding: utf-8 -*-
"""身份语义单一解析器（Spec: docs/specs/spec-business-key-identity-2026-11-20）。

三类声明统一在此裁决，其他模块不得各写一套：

1. ``alternative_keys``                —— 第一优先级（primary 优先）
2. ``field.semantics.business_key``    —— 第二优先级（字段元组）
3. ``import_export.conflict_key``      —— 第三优先级（逗号分隔字段串）

解析产出 ``BusinessKeyGroup``；唯一性校验、唯一索引生成、按键反查都只能
消费本模块结果（R9 / R10）。

支配消解（domination）：若某组字段集合是另一组的**真子集**，丢弃该组。
典型例子 ``version``：business_key 只有 ``name``，conflict_key 是
``(product_id, name)`` —— 只按组合键的唯一性裁决，单列 ``name`` 不单独建约束。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional, Sequence, Tuple

SOURCE_ALTERNATIVE = "alternative_key"
SOURCE_BUSINESS = "business_key"
SOURCE_CONFLICT = "conflict_key"

# 参与「建唯一索引」的来源：business_key 的索引由 index_rule_engine 负责，
# 本解析器只补 alternative_key / conflict_key（避免与既有索引重复）。
INDEX_SOURCES = (SOURCE_ALTERNATIVE, SOURCE_CONFLICT)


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
    """拆分 ``conflict_key``：兼容英文/中文逗号，去空去空白。"""
    if not raw or not isinstance(raw, str):
        return ()
    normalized = raw.replace("，", ",")
    return tuple(part.strip() for part in normalized.split(",") if part.strip())


def _business_key_field_ids(meta_object: Any) -> Tuple[str, ...]:
    getter = getattr(meta_object, "get_business_key_fields", None)
    if callable(getter):
        return tuple(f.id for f in getter())
    return tuple(
        f.id for f in (getattr(meta_object, "fields", None) or [])
        if getattr(getattr(f, "semantics", None), "business_key", False)
        and not _is_virtual(f)
    )


def resolve_business_keys(meta_object: Any) -> List[BusinessKeyGroup]:
    """按优先级返回全部声明组（已去重，未做支配消解）。"""
    groups: List[BusinessKeyGroup] = []

    alternative_keys = list(getattr(meta_object, "alternative_keys", None) or [])
    # primary 优先，其余保持声明顺序（sort 稳定）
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

    business_key = _normalize(meta_object, _business_key_field_ids(meta_object))
    if business_key:
        groups.append(BusinessKeyGroup(
            source=SOURCE_BUSINESS,
            key_id=SOURCE_BUSINESS,
            field_ids=business_key,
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

    # 按字段元组去重：unique / lookup 取并集，来源优先保留可反查的替代键
    # （避免「alternative lookup 键 + 同字段 business_key」时 lookup 被吞掉）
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
                # 可反查的替代键优先保留来源，保证 lookup 不被 business_key 吞掉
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


def resolve_unique_keys(meta_object: Any) -> List[BusinessKeyGroup]:
    """唯一性裁决口径：unique 组 + 支配消解（被更宽组包含的组丢弃）。"""
    unique_groups = [g for g in resolve_business_keys(meta_object) if g.unique]
    result: List[BusinessKeyGroup] = []
    for group in unique_groups:
        own = set(group.field_ids)
        dominated = any(
            own < set(other.field_ids) for other in unique_groups if other is not group
        )
        if not dominated:
            result.append(group)
    return result


def resolve_index_keys(meta_object: Any) -> List[BusinessKeyGroup]:
    """建唯一索引口径：仅 alternative_key / conflict_key 来源。"""
    return [g for g in resolve_unique_keys(meta_object) if g.source in INDEX_SOURCES]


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
    """按键反查口径：仅显式 ``lookup: true`` 的替代键（business_key / conflict_key 不开放）。"""
    return [
        g for g in resolve_business_keys(meta_object)
        if g.source == SOURCE_ALTERNATIVE and g.lookup
    ]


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
