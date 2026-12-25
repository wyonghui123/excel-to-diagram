# -*- coding: utf-8 -*-
"""CAP-35 子任务派生幂等（U-H4）。

统一「按业务键复用或新建 `tasks`」的口径，取代四处各自实现的键匹配：

  · 工单执行桥接：`doc_ref` + 工序 `line_refs`（逐工序复用/重建）
  · 审批重提：`latest` —— 任意状态取最新一条
  · 整改单：`non_terminal` —— 只复用未到终态的任务

硬约束：
  1. 键语义显式：`latest` 与 `non_terminal` 不可混用；
  2. 不提交事务、不推进任务状态（状态迁移属 CAP-05）；
  3. `state_filter` 为空 = 任意状态复用，调用方必须注释说明原因；
  4. 与 `task_events` 的事件去重（报工 `client_token`）语义不同，不合并——
     那是「同一事件不重复记账」，本模块是「同一业务事实不重复建任务」。

复用口径：
  · `reuse='latest'`：在 `state_filter` 允许的状态内按 `created_at DESC, id DESC`
    取最新一条（审批重提沿用原口径，含已终态任务）；
  · `reuse='non_terminal'`：在 `state_filter` 之外再排除 `DEAD_STATUSES`
    （`failed` / `skipped` / `dead`），即「未到终态」——默认 `state_filter`
    与之合并后恰为 `done/failed/cancelled/skipped/dead` 五态排除。
"""

import json
from typing import Any, Callable, Dict, Iterable, Optional, Tuple
from uuid import uuid4

from meta.core.task_kind_profile import (
    assert_doc_ref_allowed,
    assert_group_type_allowed,
)

TASK_TABLE = 'tasks'

#: 语义上已终结、但不在调用方 state_filter 里的失败/跳过状态（non_terminal 额外排除）
DEAD_STATUSES = ('failed', 'skipped', 'dead')

_REUSE_MODES = ('latest', 'non_terminal')


def _as_list(value: Any) -> list:
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _line_refs_of(row: Dict[str, Any]) -> list:
    refs = row.get('line_refs')
    if isinstance(refs, str):
        try:
            refs = json.loads(refs)
        except ValueError:
            refs = []
    return refs if isinstance(refs, list) else []


def _excluded_statuses(state_filter: Iterable[str], reuse: str) -> list:
    excluded = list(state_filter or ())
    if reuse == 'non_terminal':
        excluded = list(dict.fromkeys(excluded + list(DEAD_STATUSES)))
    return excluded


def _build_where(key: Dict[str, Any], line_key: Optional[str],
                 excluded: list) -> Tuple[list, list, Optional[set]]:
    filters = dict(key)
    line_values: Optional[set] = None
    if line_key is not None:
        if line_key not in filters:
            raise ValueError('line_key %r 不在 key 中' % (line_key,))
        line_values = {str(value) for value in _as_list(filters.pop(line_key))}

    where = []
    params: list = []
    for column, value in filters.items():
        if value is None:
            where.append('%s IS NULL' % column)
        elif isinstance(value, (list, tuple, set)):
            values = list(value)
            where.append('%s IN (%s)'
                         % (column, ', '.join('?' * len(values))))
            params.extend(values)
        else:
            where.append('%s = ?' % column)
            params.append(value)
    if excluded:
        where.append('status NOT IN (%s)' % ', '.join('?' * len(excluded)))
        params.extend(excluded)
    return where, params, line_values


def _find_task(ds, key: Dict[str, Any], *, line_key: Optional[str],
               excluded: list) -> Optional[Dict[str, Any]]:
    where, params, line_values = _build_where(key, line_key, excluded)
    from meta.core.tenant_sql_guard import apply_tenant_scope
    sql = 'SELECT * FROM %s' % TASK_TABLE
    if where:
        sql += ' WHERE ' + ' AND '.join(where)
    sql += ' ORDER BY created_at DESC, id DESC'
    sql, params = apply_tenant_scope(sql, params, TASK_TABLE, data_source=ds)
    for row in ds.query(sql, params):
        if line_values is not None:
            refs = {str(ref) for ref in _line_refs_of(row)}
            if not (line_values & refs):
                continue
        return row
    return None


def _group_type_for(ds, group_id: Any) -> Optional[str]:
    """T3-02：按 group_id 读取 task_groups.group_type（缺表/异常时跳过校验）。"""
    if group_id in (None, ''):
        return None
    try:
        from meta.core.tenant_sql_guard import tenant_scoped_query
        rows = tenant_scoped_query(
            ds, 'SELECT group_type FROM task_groups WHERE id = ?', [group_id])
    except Exception:  # noqa: BLE001 - 旧夹具/无 task_groups 表时跳过
        return None
    if not rows:
        return None
    row = rows[0]
    value = row.get('group_type') if hasattr(row, 'get') else None
    return str(value) if value not in (None, '') else None


def _merge_task_lineage(row: Dict[str, Any], *, template_id: Any = None,
                        template_version: Any = None,
                        workflow_node_id: Any = None) -> None:
    """OC-07：把定义→实例血缘固定键合并进 `tasks.inputs`（不覆盖已有同名键）。"""
    lineage = {
        'template_id': template_id,
        'template_version': template_version,
        'workflow_node_id': workflow_node_id,
    }
    lineage = {key: value for key, value in lineage.items()
               if value not in (None, '')}
    if not lineage:
        return
    raw_inputs = row.get('inputs')
    if isinstance(raw_inputs, str):
        try:
            inputs = json.loads(raw_inputs) if raw_inputs.strip() else {}
        except ValueError:
            inputs = {}
    elif isinstance(raw_inputs, dict):
        inputs = dict(raw_inputs)
    else:
        inputs = {}
    for key, value in lineage.items():
        inputs.setdefault(key, value)
    row['inputs'] = json.dumps(inputs, ensure_ascii=False)


def ensure_task(ds, *, key: Dict[str, Any],
                factory: Optional[Callable[[], Dict[str, Any]]] = None,
                state_filter: Iterable[str] = ('done', 'cancelled'),
                reuse: str = 'latest',
                line_key: Optional[str] = None,
                task_kind: Optional[str] = None,
                group_type: Optional[str] = None,
                template_id: Any = None,
                template_version: Any = None,
                workflow_node_id: Any = None) -> Tuple[str, bool]:
    """按业务键复用或新建一条 `tasks`，返回 `(task_id, created)`。

    Args:
        ds: 数据源（需提供 `query` / `insert`）。
        key: 列 → 值，全部作为等值条件；（`line_key` 指定的列除外）。
        factory: 未命中时返回待插入行（列 → 值）的构造器；`id` 缺省时由本函数生成，
            `key` 中的等值列缺省时由本函数补齐（`line_key` 列除外）。
            `factory=None` 表示「只复用不新建」——任务由调用方自己的创建路径负责，
            未命中返回 `('', False)`（审批路径用：创建含策略快照/候选池/SLA，
            不能在此处拼一条裸任务）。
        state_filter: 不可复用状态（终态）黑名单；空 = 任意状态复用。
        reuse: `'latest'`（任意状态取最新）| `'non_terminal'`（只复用未到终态）。
        line_key: 值为 JSON 数组的列（如 `line_refs`）；匹配方式为「集合相交」，
            不使用 SQL 等值比较。该列的待匹配值取自 `key[line_key]`。
        task_kind: 可选作业类型；传入时在插入前按 ``task_kind_profiles``
            校验待插入行的 ``doc_ref_type``（FR-004）。``None`` = 不校验，
            存量调用行为不变。
        group_type: 可选派工包类型；传入时按 ``task_kind_profiles.allowed_group_types``
            做 T3-02 hard check（存量种子 location 读时归一化）。
        template_id / template_version / workflow_node_id: OC-07 定义血缘固定键，
            非空时写入新任务的 ``inputs``（键：template_id/template_version/workflow_node_id）。

    Raises:
        ValueError: `reuse` 非法 / `key` 为空 / `line_key` 不在 `key` 中。
    """
    if reuse not in _REUSE_MODES:
        raise ValueError('reuse 只支持 %r：%r' % (_REUSE_MODES, reuse))
    if not key:
        raise ValueError('ensure_task 需要至少一个业务键')

    excluded = _excluded_statuses(state_filter, reuse)
    found = _find_task(ds, key, line_key=line_key, excluded=excluded)
    if found is not None:
        return str(found.get('id')), False
    if factory is None:
        return '', False

    row = dict(factory() or {})
    # 键即新行的事实：factory 可省略 key 中的等值列（本函数补齐），
    # line_key 列（JSON 数组）序列化口径由 factory 负责。
    for column, value in key.items():
        if column == line_key:
            continue
        row.setdefault(column, value)
    _merge_task_lineage(row, template_id=template_id,
                        template_version=template_version,
                        workflow_node_id=workflow_node_id)
    task_id = str(row.get('id') or '')
    if not task_id:
        task_id = uuid4().hex
        row['id'] = task_id
    if task_kind is not None:
        assert_doc_ref_allowed(ds, task_kind, row.get('doc_ref_type'))
        if group_type is not None:
            assert_group_type_allowed(ds, task_kind, group_type)
        elif row.get('group_id') not in (None, ''):
            resolved = _group_type_for(ds, row.get('group_id'))
            if resolved:
                assert_group_type_allowed(ds, task_kind, resolved)
    ds.insert(TASK_TABLE, row)
    return task_id, True