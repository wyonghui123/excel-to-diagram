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

DDL 唯一索引规划（I3，2026-12-24）：``resolve_index_keys`` 与运行期身份解析同源
（alt + canonical；字段级 legacy 仅无 canonical 时兜底；conflict_key 退出），
由 :func:`resolve_identity_groups` 统一产出唯一组 + 支配消解。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.core.identity_contract import (
    SOURCE_ALTERNATIVE,
    SOURCE_BUSINESS,
    SOURCE_CONFLICT,
    declared_identity_groups,
    resolve_identity_groups,
)

#: 参与「建唯一索引」的来源（与运行期身份同源；conflict_key 仅导入策略）
INDEX_SOURCES = (SOURCE_ALTERNATIVE, SOURCE_BUSINESS)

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
    'group_predicate_matches',
    'group_predicate_sql',
    'unique_index_name',
]


@dataclass(frozen=True)
class BusinessKeyGroup:
    """一组身份键声明（字段 id 元组，保持声明顺序）。

    predicate 非空时表示 partial unique：唯一性仅在候选行/存量行满足谓词时生效。
    """

    source: str
    key_id: str
    field_ids: Tuple[str, ...]
    unique: bool = True
    lookup: bool = True
    predicate: Optional[Dict[str, Any]] = None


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
        predicate=spec.get("predicate"),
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


def resolve_index_keys(meta_object: Any) -> List[BusinessKeyGroup]:
    """[I3] 建唯一索引口径：与运行期身份解析同源（alt + canonical，含支配消解）。

    conflict_key 仅作导入策略，不再产出唯一索引；DDL 与运行期唯一性预校验由同一份
    解析结果推导，避免两套规则漂移。
    """
    return [
        g for g in resolve_unique_keys(meta_object)
        if g.source in INDEX_SOURCES
    ]


def resolve_primary_key(meta_object: Any) -> Optional[BusinessKeyGroup]:
    """主身份键：显式 primary 替代键 → canonical 顶层主键组 → 第一个 unique 组 → None。

    [W6] canonical 主键组优先于非 primary 替代键（如 payroll_result_batch 的
    canonical=[code] 与 source_batch 替代键并存时，展示/反查主键应为 code）。
    """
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
            predicate=getattr(key, "predicate", None),
        )
    unique_groups = resolve_unique_keys(meta_object)
    for group in unique_groups:
        if group.source == SOURCE_BUSINESS:
            return group
    return unique_groups[0] if unique_groups else None


def resolve_lookup_keys(meta_object: Any) -> List[BusinessKeyGroup]:
    """按键反查口径：仅显式 ``lookup: true`` 的替代键（canonical / legacy 不开放）。"""
    return [
        g for g in resolve_business_keys(meta_object)
        if g.source == SOURCE_ALTERNATIVE and g.lookup
    ]


def import_conflict_key(meta_object: Any) -> Optional[BusinessKeyGroup]:
    """导入冲突策略键（显式 API；不再参与身份组 / 唯一性预校验 / 反查）。

    [tenant-bo M3] 缺省按 identity_policy.conflict_key.fallback_source 回落
    canonical/primary 唯一组，不在代码里按对象硬编码回落规则。
    """
    import_export = getattr(meta_object, "import_export", None)
    conflict_key = _normalize(
        meta_object, split_conflict_key(getattr(import_export, "conflict_key", "")))
    if conflict_key:
        return BusinessKeyGroup(
            source=SOURCE_CONFLICT,
            key_id=SOURCE_CONFLICT,
            field_ids=conflict_key,
            unique=True,
            lookup=False,
        )
    fallback_source = ''
    try:
        from meta.core.identity_contract import load_policy
        fallback_source = str(
            ((load_policy().get('conflict_key') or {}).get('fallback_source')) or '')
    except Exception:  # noqa: BLE001
        fallback_source = ''
    if fallback_source != 'canonical_groups':
        return None
    groups = resolve_unique_keys(meta_object)
    if not groups:
        return None
    canonical = next((g for g in groups if g.source == SOURCE_BUSINESS), None)
    chosen = canonical or resolve_primary_key(meta_object) or groups[0]
    return BusinessKeyGroup(
        source=chosen.source,
        key_id=chosen.key_id,
        field_ids=chosen.field_ids,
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


def group_predicate_matches(group: BusinessKeyGroup,
                            data: Dict[str, Any]) -> bool:
    """候选行是否满足组谓词；无谓词恒为 True。"""
    predicate = group.predicate
    if not isinstance(predicate, dict):
        return True
    value = data.get(predicate.get("field"))
    if "is_null" in predicate:
        is_null = value is None or (
            isinstance(value, str) and not value.strip())
        return is_null if predicate.get("is_null") else not is_null
    equals = predicate.get("equals")
    if value is None:
        return False
    if isinstance(equals, bool):
        return bool(value) == equals
    return str(value).strip().lower() == str(equals).strip().lower()


def group_predicate_sql(meta_object: Any,
                        group: BusinessKeyGroup) -> Tuple[str, List[Any]]:
    """把组谓词转成 SQL 条件与参数（供唯一性预校验查询复用）。"""
    predicate = group.predicate
    if not isinstance(predicate, dict):
        return "", []
    field = _field_map(meta_object).get(predicate.get("field"))
    column = getattr(field, "db_column", "") if field is not None else ""
    column = column or str(predicate.get("field") or "")
    if "is_null" in predicate:
        return "{0} IS {1}NULL".format(
            column, "" if predicate.get("is_null") else "NOT "), []
    return "{0} = ?".format(column), [predicate.get("equals")]


def unique_index_name(table_name: str, db_columns: Sequence[str]) -> str:
    """唯一索引命名唯一实现（生成器与迁移共用，禁止各自拼接）。"""
    return "uidx_{0}_{1}".format(table_name, "_".join(str(c) for c in db_columns))
