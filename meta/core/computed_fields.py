# -*- coding: utf-8 -*-
"""[DP-04 2026-11-22] 声明式计算字段（明细聚合到表头）。

YAML::

    computed:
      - field: total_amount
        from: consignment_settlement_line   # 对象引用；lines = 取第一个明细候选（兼容别名）
        aggregate: sum       # sum / count / min / max / avg
        source_field: amount
        scale: 4             # 可选，四舍五入位数
        filter:              # 可选，单表 AND 谓词（§23.13）
          - field: defect_type
            op: '='          # = / != / > / >= / < / <= / like
            value: good

[spec-outsourcing-operation v1.11 §23.8 改造 1] `from` 由字面量升级为**对象引用**：
加载期经反向索引解析为 `(child_table, source_field, target_field)`，推导失败
fail-closed（`COMPUTED_SOURCE_UNRESOLVED`），禁止静默按 0 处理。

明细判定（§23.9 优先级）：
  ① 子表关系 `type: parent_child` → 认定；
  ② 子表 `parent_object == 父BO`，或子表名 `_line` 结尾且外键符合
     `<父id>_id` / `hierarchy.parent_field` → 认定并 warn「建议补 parent_child」；
  ③ 其余普通 `reference`（如 party_archive → party）→ **不认定**。

边界：含税、折扣、汇率等公式仍属领域算法，不放进 YAML。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Tuple

logger = logging.getLogger(__name__)

AGGREGATES = ('sum', 'count', 'min', 'max', 'avg')

#: [§23.13] 过滤操作符白名单（键为归一化小写）→ SQL 片段。
#: 只支持单表 AND 谓词：无子查询、无 OR 嵌套、无 CASE。
FILTER_OPS = {'=': '=', '!=': '!=', '>': '>', '>=': '>=', '<': '<',
              '<=': '<=', 'like': 'LIKE'}

#: `from` 的兼容别名：取该父 BO 的第一个明细候选。
LINES_ALIAS = 'lines'


class ComputedSourceUnresolved(ValueError):
    """[§23.10] 明细来源推导失败 —— 加载/解析期 fail-closed，禁止静默返回 0。"""

    code = 'COMPUTED_SOURCE_UNRESOLVED'

    def __init__(self, parent: str, decl: Mapping[str, Any], reason: str):
        self.parent = parent
        self.decl = dict(decl)
        self.reason = reason
        super().__init__(
            '[{0}] {1}.computed[{2}]: {3}'.format(
                self.code, parent, decl.get('field', '?'), reason))


@dataclass(frozen=True)
class ComputedSource:
    """一条已解析的明细来源（反向索引项）。"""

    object: str          # 子对象 id
    table: str           # 子表表名
    source_field: str    # 子表外键列
    target_field: str    # 父表被引用列（通常 id）
    priority: int = 1    # 1 = parent_child；2 = 约定推导（warn）


@dataclass(frozen=True)
class ComputedFilter:
    """[§23.13] 单表谓词：`<field> <op> <value>`，多个之间为 AND。"""

    field: str
    op: str      # 归一化小写，取值见 FILTER_OPS
    value: Any


@dataclass(frozen=True)
class ResolvedComputed:
    """声明项 + 解析出的明细来源。"""

    field: str
    aggregate: str
    source_field: Optional[str]
    scale: Optional[int]
    source: ComputedSource
    filters: Tuple[ComputedFilter, ...] = ()


def _number(value: Any) -> float:
    """与领域侧 `_num` 一致：None/空串按 0，无法解析按 0。"""
    if value in (None, ''):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _normalize_filters(raw: Any) -> Tuple[ComputedFilter, ...]:
    """[§23.13] 把声明中的 `filter`（映射或列表）归一化为谓词元组。

    非法声明抛 ValueError（调用方转成 ComputedSourceUnresolved 或跳过）。
    """
    if not raw:
        return ()
    items = [raw] if isinstance(raw, Mapping) else list(raw)
    filters: List[ComputedFilter] = []
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError('filter 项必须是映射')
        field = str(item.get('field') or '').strip()
        if not field:
            raise ValueError('filter 缺少 field')
        op = str(item.get('op') or '=').strip().lower()
        if op not in FILTER_OPS:
            raise ValueError('filter.op 不支持: {0}（允许 {1}）'.format(
                op, '/'.join(FILTER_OPS)))
        if 'value' not in item:
            raise ValueError('filter 缺少 value: {0}'.format(field))
        filters.append(ComputedFilter(field=field, op=op, value=item.get('value')))
    return tuple(filters)


def _sql_literal(value: Any) -> str:
    """最小 SQL 字面量渲染（仅用于 view 生成的常量，非用户输入）。"""
    if value is None:
        return 'NULL'
    if isinstance(value, bool):
        return '1' if value else '0'
    if isinstance(value, (int, float)):
        return str(value)
    return "'{0}'".format(str(value).replace("'", "''"))


def filter_sql(filters: Tuple[ComputedFilter, ...],
               literal: bool = False) -> Tuple[str, List[Any]]:
    """[§23.13] 谓词 → `(sql, params)`；`literal=True` 时内联常量（view 生成）。"""
    parts: List[str] = []
    params: List[Any] = []
    for item in filters:
        op = FILTER_OPS[item.op]
        if literal:
            parts.append('{0} {1} {2}'.format(item.field, op, _sql_literal(item.value)))
        else:
            parts.append('{0} {1} ?'.format(item.field, op))
            params.append(item.value)
    return ' AND '.join(parts), params


def _coerce_pair(left: Any, right: Any) -> Tuple[Any, Any]:
    try:
        return float(left), float(right)
    except (TypeError, ValueError):
        return (str(left if left is not None else ''),
                str(right if right is not None else ''))


def _like(pattern: Any, text: Any) -> bool:
    regex = ''.join('.*' if ch == '%' else '.' if ch == '_' else re.escape(ch)
                    for ch in str(pattern))
    return re.match('^' + regex + '$', str(text), re.IGNORECASE) is not None


def _matches(row: Mapping[str, Any], item: ComputedFilter) -> bool:
    actual = row.get(item.field)
    if item.op == 'like':
        return _like(item.value, actual if actual is not None else '')
    left, right = _coerce_pair(actual, item.value)
    if item.op == '=':
        return left == right
    if item.op == '!=':
        return left != right
    if item.op == '>':
        return left > right
    if item.op == '>=':
        return left >= right
    if item.op == '<':
        return left < right
    if item.op == '<=':
        return left <= right
    return False


def _filter_rows(rows: List[Mapping[str, Any]],
                 filters: Tuple[ComputedFilter, ...]) -> List[Mapping[str, Any]]:
    if not filters:
        return rows
    return [row for row in rows if all(_matches(row, item) for item in filters)]


def _declared(meta_obj: Any) -> List[Dict[str, Any]]:
    return [item for item in (getattr(meta_obj, 'computed', None) or ())
            if isinstance(item, Mapping) and item.get('field') and item.get('aggregate')]


def apply_computed(meta_obj: Any, lines: List[Mapping[str, Any]]) -> Dict[str, Any]:
    """按声明把明细聚合为表头字段；未声明返回空字典。"""
    result: Dict[str, Any] = {}
    rows = list(lines or ())
    for decl in _declared(meta_obj):
        aggregate = str(decl['aggregate']).lower()
        if aggregate not in AGGREGATES:
            logger.warning('[computed] 不支持的聚合: %s', aggregate)
            continue
        try:
            filters = _normalize_filters(decl.get('filter'))
        except ValueError as exc:
            logger.warning('[computed] %s 过滤条件非法，跳过: %s',
                           decl['field'], exc)
            continue
        result[str(decl['field'])] = _aggregate_value(
            aggregate, decl.get('source_field'),
            _filter_rows(rows, filters), decl.get('scale'))
    return result


def _aggregate_value(aggregate: str, source_field: Any,
                     rows: List[Mapping[str, Any]],
                     scale: Any = None) -> Any:
    """单个聚合值；行集由调用方提供（apply_computed / 读路径共用）。"""
    if aggregate == 'count':
        value: Any = len(rows)
    else:
        numbers = [_number(row.get(source_field)) for row in rows]
        if not numbers:
            value = 0.0 if aggregate == 'sum' else None
        elif aggregate == 'sum':
            value = sum(numbers)
        elif aggregate == 'min':
            value = min(numbers)
        elif aggregate == 'max':
            value = max(numbers)
        else:
            value = sum(numbers) / len(numbers)
    if scale is not None and isinstance(value, (int, float)):
        value = round(value, int(scale))
    return value


def apply_computed_with_sources(meta_obj: Any, resolved: List['ResolvedComputed'],
                                fetch_rows: Any) -> Dict[str, Any]:
    """[§23.8 改造 2] 按已解析来源分别取行并聚合。

    `fetch_rows(source, filters)` 返回该明细的行集（filters 为已解析谓词，
    调用方可下推为 SQL）；同一来源 + 同一谓词只取一次。Python 侧再过滤一次，
    保证取回超集（如只取列）时结果仍正确。
    """
    result: Dict[str, Any] = {}
    cache: Dict[Tuple[str, str, Tuple[ComputedFilter, ...]],
                List[Mapping[str, Any]]] = {}
    for item in resolved:
        if item.aggregate not in AGGREGATES:
            logger.warning('[computed] 不支持的聚合: %s', item.aggregate)
            continue
        key = (item.source.object, item.source.source_field, item.filters)
        if key not in cache:
            cache[key] = _filter_rows(
                list(fetch_rows(item.source, item.filters) or ()), item.filters)
        result[item.field] = _aggregate_value(
            item.aggregate, item.source_field, cache[key], item.scale)
    return result


# ─────────────────────────────────────────────────────────────────────
# §23.7/§23.8 改造 1：反向索引 + `from` 对象引用解析
# ─────────────────────────────────────────────────────────────────────

#: 全局 registry 的索引缓存：(对象数量, registry 版本) → {父BO: [候选]}。
_GLOBAL_INDEX: Optional[Dict[str, List[ComputedSource]]] = None
_GLOBAL_INDEX_KEY: Tuple[int, str] = (-1, '')


def clear_detail_index() -> None:
    """清空反向索引缓存（元数据 reload / 测试 setup 调用）。"""
    global _GLOBAL_INDEX, _GLOBAL_INDEX_KEY
    _GLOBAL_INDEX = None
    _GLOBAL_INDEX_KEY = (-1, '')


def _default_registry() -> Any:
    from meta.core.models import registry
    return registry


def _relation_type(rel: Any) -> str:
    value = getattr(rel, 'relation_type', '')
    return str(getattr(value, 'value', value) or '')


def _hierarchy_parent_field(obj: Any) -> str:
    hierarchy = getattr(obj, 'hierarchy', None)
    if isinstance(hierarchy, Mapping):
        return str(hierarchy.get('parent_field') or '')
    return ''


def _detail_priority(obj: Any, rel: Any, target: str) -> Optional[int]:
    """§23.9 判定：返回 1/2 表示认定明细，None 表示不认定。"""
    rel_type = _relation_type(rel)
    if rel_type == 'parent_child':
        return 1
    if rel_type != 'reference':
        return None
    # ②-a 显式 parent_object 指向父 BO
    if str(getattr(obj, 'parent_object', '') or '') == target:
        return 2
    # ②-b `_line` 子表 + 外键命名约定（<父id>_id 或 hierarchy.parent_field）
    if not str(getattr(obj, 'id', '') or '').endswith('_line'):
        return None
    source_field = str(getattr(rel, 'source_field', '') or '')
    if source_field and source_field in ('{0}_id'.format(target),
                                         _hierarchy_parent_field(obj)):
        return 2
    return None


def _build_index(objects: List[Any]) -> Dict[str, List[ComputedSource]]:
    index: Dict[str, List[ComputedSource]] = {}
    for obj in objects:
        child_id = str(getattr(obj, 'id', '') or '')
        table = str(getattr(obj, 'table_name', '') or '')
        for rel in (getattr(obj, 'relations', None) or ()):
            target = str(getattr(rel, 'target_object', '') or '')
            if not target or not table:
                continue
            priority = _detail_priority(obj, rel, target)
            if priority is None:
                continue
            source_field = str(getattr(rel, 'source_field', '') or '')
            if not source_field:
                continue
            if priority == 2:
                logger.warning(
                    '[computed] %s 经约定被认定为 %s 的明细（建议改为 type: parent_child）',
                    child_id, target)
            index.setdefault(target, []).append(ComputedSource(
                object=child_id,
                table=table,
                source_field=source_field,
                target_field=str(getattr(rel, 'target_field', '') or 'id'),
                priority=priority))
    for candidates in index.values():
        candidates.sort(key=lambda item: (item.priority, item.object,
                                          item.source_field))
    return index


def build_detail_index(registry: Any = None) -> Dict[str, List[ComputedSource]]:
    """建立 `父BO → 明细候选` 反向索引（§23.7，派生数据）。"""
    global _GLOBAL_INDEX, _GLOBAL_INDEX_KEY
    if registry is None:
        default = _default_registry()
        objects = list(default.all())
        key = (len(objects), str(default.get_version()))
        if _GLOBAL_INDEX is not None and _GLOBAL_INDEX_KEY == key:
            return _GLOBAL_INDEX
        _GLOBAL_INDEX = _build_index(objects)
        _GLOBAL_INDEX_KEY = key
        return _GLOBAL_INDEX
    return _build_index(list(registry.all()))


def _field_exists(obj: Any, field_id: str) -> bool:
    fields = getattr(obj, 'fields', None)
    if not fields:
        return True  # 精简替身/未加载字段时不误报
    return any(str(getattr(item, 'id', '') or '') == field_id for item in fields)


def resolve_computed_source(meta_obj: Any, decl: Mapping[str, Any],
                            registry: Any = None) -> ComputedSource:
    """把一条 `computed` 声明解析为明细来源；失败抛 ComputedSourceUnresolved。"""
    parent_id = str(getattr(meta_obj, 'id', '') or '')
    ref = str(decl.get('from') or LINES_ALIAS).strip()
    candidates = build_detail_index(registry).get(parent_id) or []

    if ref == LINES_ALIAS:
        if not candidates:
            raise ComputedSourceUnresolved(
                parent_id, decl,
                '未找到明细候选（需 parent_child 关系，或 *_line + 父外键约定）')
        source = candidates[0]
    else:
        matched = [item for item in candidates if item.object == ref]
        if len(matched) > 1:
            raise ComputedSourceUnresolved(
                parent_id, decl,
                'from={0} 命中多个明细关系: {1}'.format(
                    ref, ', '.join(item.source_field for item in matched)))
        if not matched:
            target = registry if registry is not None else _default_registry()
            child = target.get(ref)
            if child is None:
                raise ComputedSourceUnresolved(
                    parent_id, decl, 'from 指向的对象不存在: {0}'.format(ref))
            raise ComputedSourceUnresolved(
                parent_id, decl,
                '对象 {0} 未被认定为 {1} 的明细（禁止把任意引用当明细）'.format(
                    ref, parent_id))
        source = matched[0]

    source_field = decl.get('source_field')
    # 字段校验只针对显式对象引用；`lines` 是历史别名，可能指向多跳事实（§23.10）不自动。
    if ref != LINES_ALIAS and str(decl.get('aggregate')).lower() != 'count' \
            and source_field:
        target = registry if registry is not None else _default_registry()
        child_obj = target.get(source.object)
        if child_obj is not None and not _field_exists(child_obj, str(source_field)):
            raise ComputedSourceUnresolved(
                parent_id, decl,
                '明细 {0} 不存在字段 {1}'.format(source.object, source_field))
    return source


def resolve_computed_filters(meta_obj: Any, decl: Mapping[str, Any],
                             source: ComputedSource,
                             registry: Any = None) -> Tuple[ComputedFilter, ...]:
    """[§23.13] 解析并校验 `filter`：操作符白名单 + 字段必须落在明细上。"""
    try:
        filters = _normalize_filters(decl.get('filter'))
    except ValueError as exc:
        raise ComputedSourceUnresolved(
            str(getattr(meta_obj, 'id', '') or ''), decl, str(exc))
    if not filters:
        return ()
    target = registry if registry is not None else _default_registry()
    child = target.get(source.object)
    for item in filters:
        if child is not None and not _field_exists(child, item.field):
            raise ComputedSourceUnresolved(
                str(getattr(meta_obj, 'id', '') or ''), decl,
                'filter 字段 {0} 不在明细 {1} 上'.format(item.field, source.object))
    return filters


def resolve_computed_sources(meta_obj: Any,
                             registry: Any = None) -> List[ResolvedComputed]:
    """解析对象全部 `computed` 声明（fail-closed）；未声明返回空列表。"""
    result: List[ResolvedComputed] = []
    for decl in _declared(meta_obj):
        source = resolve_computed_source(meta_obj, decl, registry)
        result.append(ResolvedComputed(
            field=str(decl['field']),
            aggregate=str(decl['aggregate']).lower(),
            source_field=decl.get('source_field'),
            scale=decl.get('scale'),
            source=source,
            filters=resolve_computed_filters(meta_obj, decl, source, registry)))
    return result


def is_auto_eligible(item: ResolvedComputed, registry: Any = None) -> bool:
    """§23.10 可自动边界：单明细 + 单列（count 不需要列）+ 单表 AND 谓词。

    `filter` 的字段合法性已在 resolve_computed_filters 下校验；多跳/无落点列不自动。
    """
    target = registry if registry is not None else _default_registry()
    child = target.get(item.source.object)
    if child is None:
        return False
    if item.aggregate == 'count':
        return True
    return bool(item.source_field) and _field_exists(child, str(item.source_field))


def validate_all_computed(registry: Any = None) -> List[str]:
    """加载期自检：全量 `computed` 声明必须可解析；返回错误列表（空 = 通过）。"""
    target = registry if registry is not None else _default_registry()
    errors: List[str] = []
    for obj in target.all():
        try:
            resolve_computed_sources(obj, target)
        except ComputedSourceUnresolved as exc:
            errors.append(str(exc))
    return errors
