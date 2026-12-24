"""主数据治理通用服务（MDM-P0）。

单一事实约束：
- 查重键**只**从 ``business_key_resolver`` 读取（``resolve_unique_keys`` /
  ``resolve_lookup_keys``），本模块不维护任何对象/字段白名单；
- 强键命中 = ``block``，弱键（``lookup: true``）命中 = ``warn``；
- ``mastered_by`` 的合成顺序由 schema 声明，代码不提供默认顺序。

消费者：
- ``meta/api/bo_api.py`` 的新建前预览端点；
- 导入/批量路径复用同一函数，避免「页面拦得住、Excel 导得进」。
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from meta.core.business_key_resolver import (
    group_db_columns,
    resolve_lookup_keys,
    resolve_unique_keys,
)

# compose token 闭集（与 declaration_schema / lint 保持一致）
COMPOSE_SOURCE = 'source'
COMPOSE_MOST_RECENT = 'most_recent'
COMPOSE_MOST_FREQUENT = 'most_frequent'   # P2，本阶段不实现
COMPOSE_KEEP_LOCAL = 'tiebreaker_keep_local'

ON_CONFLICT_REJECT = 'reject'
ON_CONFLICT_FLAG = 'accept_with_flag'
ON_CONFLICT_MANUAL = 'manual'


@dataclass
class DuplicateHit:
    """一条命中证据。"""

    object_id: Any
    uid: Optional[str]
    key_id: str
    key_type: str          # strong | weak
    level: str = 'external'  # legal | external | weak
    overridable: bool = False
    values: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {
            'object_id': self.object_id,
            'uid': self.uid,
            'key_id': self.key_id,
            'key_type': self.key_type,
            'level': self.level,
            'overridable': self.overridable,
            'values': dict(self.values),
        }


@dataclass
class DuplicateResult:
    """查重结论：block（强键）/ warn（弱键）/ clear。

    level 分级（MDM-P0 2026-11-22 拍板）：
    - ``legal``：字段带 ``semantics.cde`` 的唯一键（税号等），硬阻断、不可覆盖；
    - ``external``：其余唯一键，阻断但允许「关联已有记录」；
    - ``weak``：仅 ``lookup: true`` 的键，只提示。
    """

    decision: str
    hits: List[DuplicateHit] = field(default_factory=list)
    level: str = ''
    overridable: bool = False


@dataclass
class FieldDecision:
    """单个主控字段的裁决结果。"""

    field: str
    action: str            # take_incoming | keep_local | manual
    token: str = ''
    value: Any = None


@dataclass
class ConflictResult:
    """整单裁决结果（不涉及字段级合并）。"""

    decision: str          # applied | rejected | manual
    fields: List[FieldDecision] = field(default_factory=list)
    conflicts: List[str] = field(default_factory=list)


class DuplicateCheckError(RuntimeError):
    """[B1-4 2026-12-23] 查重不可用（数据源缺失 / 查询异常）——fail-closed。"""


def check_duplicates(meta_obj, candidate: Dict[str, Any], *,
                     exclude_id: Any = None, data_source=None) -> DuplicateResult:
    """只读查重：强键优先，随后弱键；命中即返回。

    - 任一键字段为空 → 跳过该键组（沿用既有口径）；
    - 只读：不写业务表、不发事件；
    - 强键命中返回 ``block``，弱键命中返回 ``warn``；
    - 数据源不可用 / 查询异常 → 抛 :class:`DuplicateCheckError`（不再返回 clear）。
    """
    if not isinstance(candidate, dict) or not candidate:
        return DuplicateResult('clear', [])

    ds = data_source or _default_data_source()
    if ds is None:
        raise DuplicateCheckError('查重数据源不可用')

    try:
        for group in resolve_unique_keys(meta_obj):
            level = 'legal' if _is_legal_identity(meta_obj, group) else 'external'
            overridable = level != 'legal'
            hits = _query_by_group(meta_obj, group, candidate, exclude_id, ds,
                                   'strong', level, overridable)
            if hits:
                return DuplicateResult('block', hits, level=level,
                                       overridable=overridable)

        for group in resolve_lookup_keys(meta_obj):
            hits = _query_by_group(meta_obj, group, candidate, exclude_id, ds,
                                   'weak', 'weak', True)
            if hits:
                return DuplicateResult('warn', hits, level='weak', overridable=True)
    except DuplicateCheckError:
        raise
    except Exception as exc:
        raise DuplicateCheckError('查重查询失败: %s' % exc) from exc

    return DuplicateResult('clear', [])


def _query_by_group(meta_obj, group, candidate, exclude_id, data_source,
                    key_type: str, level: str, overridable: bool
                    ) -> List[DuplicateHit]:
    from meta.core.business_key_resolver import (
        group_predicate_matches,
        group_predicate_sql,
    )

    columns = group_db_columns(meta_obj, group)
    if not columns or len(columns) != len(group.field_ids):
        return []
    if not group_predicate_matches(group, candidate):
        return []

    values: List[Any] = []
    for field_id, _column in zip(group.field_ids, columns):
        if field_id not in candidate:
            return []
        value = candidate.get(field_id)
        if value is None or (isinstance(value, str) and not value.strip()):
            return []
        values.append(value)

    where = ' AND '.join('{0} = ?'.format(col) for col in columns)
    params: List[Any] = list(values)
    predicate_sql, predicate_params = group_predicate_sql(meta_obj, group)
    if predicate_sql:
        where += ' AND ' + predicate_sql
        params.extend(predicate_params)
    if exclude_id is not None:
        where += ' AND id <> ?'
        params.append(exclude_id)

    # [B1-4 2026-12-23] 租户隔离（fail-closed：查询异常由 check_duplicates 包装上抛）
    from meta.core.tenant_sql_guard import tenant_condition
    t_clause, t_params = tenant_condition(meta_obj.table_name, data_source)
    if t_clause:
        where += ' AND ' + t_clause
        params.extend(t_params)

    select_columns = ['id']
    uid_column = _uid_column(meta_obj)
    if uid_column and uid_column != 'id':
        select_columns.append(uid_column)

    sql = 'SELECT {cols} FROM {table} WHERE {where} LIMIT 10'.format(
        cols=', '.join(select_columns), table=meta_obj.table_name, where=where)
    rows = data_source.query(sql, params) or []

    hits: List[DuplicateHit] = []
    for row in rows:
        hits.append(DuplicateHit(
            object_id=row.get('id'),
            uid=row.get(uid_column) if uid_column else None,
            key_id=group.key_id,
            key_type=key_type,
            level=level,
            overridable=overridable,
            values=dict(zip(group.field_ids, values)),
        ))
    return hits


def resolve_field_conflicts(meta_obj, local: Dict[str, Any],
                            incoming: Dict[str, Any],
                            origin_instance: str = '') -> ConflictResult:
    """按 ``mastered_by`` 声明整单裁决（不做字段级自动合并）。

    compose 严格按声明顺序逐层回退，命中即停；全部未命中时执行 ``on_conflict``。
    ``most_frequent`` 为 P2 能力，本阶段视为未命中并继续下一 token。
    """
    declarations = getattr(meta_obj, 'mastered_by', None) or []
    result = ConflictResult(decision='applied')
    local = local or {}
    incoming = incoming or {}

    for decl in declarations:
        if not isinstance(decl, dict):
            continue
        field_id = str(decl.get('field') or '').strip()
        if not field_id:
            continue

        source = decl.get('source')
        compose = decl.get('compose') or []
        on_conflict = decl.get('on_conflict') or ON_CONFLICT_REJECT
        local_value = local.get(field_id)
        incoming_value = incoming.get(field_id)

        decision: Optional[FieldDecision] = None
        for token in compose:
            if token == COMPOSE_SOURCE:
                if source and source != '*' and origin_instance == source \
                        and incoming_value is not None:
                    decision = FieldDecision(field_id, 'take_incoming', token,
                                             incoming_value)
                    break
            elif token == COMPOSE_MOST_RECENT:
                if incoming_value is not None and _is_newer(incoming, local):
                    decision = FieldDecision(field_id, 'take_incoming', token,
                                             incoming_value)
                    break
            elif token == COMPOSE_KEEP_LOCAL:
                if local_value is not None:
                    decision = FieldDecision(field_id, 'keep_local', token,
                                             local_value)
                    break
            # COMPOSE_MOST_FREQUENT：P2，未实现，继续下一 token

        if decision is not None:
            result.fields.append(decision)
            continue

        if on_conflict == ON_CONFLICT_REJECT:
            result.decision = 'rejected'
            result.conflicts.append(field_id)
        elif on_conflict == ON_CONFLICT_MANUAL:
            result.decision = 'manual'
            result.conflicts.append(field_id)
            result.fields.append(FieldDecision(field_id, 'manual', '',
                                               incoming_value))
        else:  # accept_with_flag
            result.fields.append(FieldDecision(field_id, 'take_incoming',
                                               'on_conflict_flag',
                                               incoming_value))

    return result


def _uid_column(meta_obj) -> Optional[str]:
    getter = getattr(meta_obj, 'get_field', None)
    if not callable(getter):
        return None
    field_obj = getter('uid')
    return getattr(field_obj, 'db_column', None) if field_obj is not None else None


def _is_legal_identity(meta_obj, group) -> bool:
    """键组内任一字段标注 ``semantics.cde`` 即视为法定标识（硬阻断）。"""
    getter = getattr(meta_obj, 'get_field', None)
    if not callable(getter):
        return False
    for field_id in getattr(group, 'field_ids', ()) or ():
        field_obj = getter(field_id)
        if field_obj is None:
            continue
        semantics = getattr(field_obj, 'semantics', None)
        if semantics is not None and getattr(semantics, 'cde', False):
            return True
    return False


def _is_newer(incoming: Dict[str, Any], local: Dict[str, Any]) -> bool:
    inc = _record_timestamp(incoming)
    loc = _record_timestamp(local)
    if inc is None or loc is None:
        return False
    try:
        return inc > loc
    except TypeError:
        return str(inc) > str(loc)


def _record_timestamp(record: Dict[str, Any]) -> Any:
    for key in ('updated_at', 'modified_at', 'version'):
        if isinstance(record, dict) and record.get(key) is not None:
            return record.get(key)
    return None


def _default_data_source():
    from meta.core.data_source_access import get_data_source
    try:
        return get_data_source()
    except Exception:
        return None
