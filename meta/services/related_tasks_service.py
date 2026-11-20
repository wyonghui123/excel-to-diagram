# -*- coding: utf-8 -*-
"""对象相关任务聚合（平台通用读模型）。

任务表的 ``doc_ref_type/doc_ref_id`` 是多态引用。本服务按元数据声明把
「抬头对象 + 其子对象」的任务聚合成一页，供详情页「任务与审批」分区复用，
不引入任何 Case 专属接口。

配置形状（写在对象 YAML 的 ``detail.tabs[].tasks_config``）::

    tasks_config:
      task_types: [approval, corrective, verification]   # 可选
      child_objects:
        - object: case_action       # 子对象类型
          parent_field: case_id     # 子对象指向抬头的 FK（缺省 <父>_id）
          label: 处置动作
      page_size: 20
"""
import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.models import registry
from meta.core.tenant_sql_guard import apply_tenant_scope

_TASKS_TABLE = 'tasks'

_TASK_COLUMNS = (
    'id', 'code', 'title', 'type', 'status', 'priority',
    'executor_type', 'executor_assignee', 'executor_config',
    'due_at', 'doc_ref', 'doc_ref_type', 'doc_ref_id', 'inputs',
)

#: 不计入「逾期」的终态
_CLOSED_TASK_STATUSES = frozenset({'completed', 'cancelled', 'failed'})


def list_related_tasks(data_source, object_type: str, record_id: Any, *,
                       config: Optional[Dict[str, Any]] = None,
                       task_type: str = '',
                       status: str = '',
                       page: int = 1,
                       page_size: int = 20) -> Dict[str, Any]:
    """读取对象（含声明的子对象）的任务列表。"""
    meta_obj = registry.get(object_type)
    if meta_obj is None:
        raise ValueError('未知对象类型：%s' % object_type)

    config = config or {}
    page = max(1, int(page or 1))
    default_size = int(config.get('page_size') or 20)
    page_size = max(1, min(int(page_size or default_size), 200))

    doc_refs: List[tuple] = [(object_type, str(record_id))]
    for child in config.get('child_objects') or []:
        if not isinstance(child, dict):
            continue
        child_type = child.get('object') or ''
        if not child_type:
            continue
        child_meta = registry.get(child_type)
        if child_meta is None:
            continue
        parent_field = (child.get('parent_field')
                        or getattr(getattr(child_meta, 'document', None),
                                   'line_parent_field', '')
                        or '%s_id' % object_type)
        doc_refs.extend((child_type, str(cid))
                        for cid in _child_ids(data_source, child_type,
                                              parent_field, record_id))

    where = []
    params: List[Any] = []
    type_refs = sorted({t for t, _ in doc_refs})
    if not type_refs:
        return {'items': [], 'total': 0, 'page': page, 'page_size': page_size,
                'groups': []}

    type_ph = ','.join('?' * len(type_refs))
    where.append('doc_ref_type IN (%s)' % type_ph)
    params.extend(type_refs)

    pair_sql = ' OR '.join(['(doc_ref_type = ? AND doc_ref_id = ?)'] * len(doc_refs))
    for ref_type, ref_id in doc_refs:
        params.extend([ref_type, ref_id])
    where.append('(%s)' % pair_sql)

    if task_type:
        where.append('type = ?')
        params.append(task_type)
    if status:
        where.append('status = ?')
        params.append(status)
    elif config.get('task_types'):
        types = list(config['task_types'])
        where.append('type IN (%s)' % ','.join('?' * len(types)))
        params.extend(types)

    where_sql = ' AND '.join(where)
    count_sql, count_params = apply_tenant_scope(
        'SELECT COUNT(1) AS cnt FROM %s WHERE %s' % (_TASKS_TABLE, where_sql),
        params, table=_TASKS_TABLE, data_source=data_source)
    rows = data_source.query(count_sql, count_params)
    total = int(rows[0].get('cnt') or 0) if rows else 0

    # 先补租户谓词再拼分页：apply_tenant_scope 会把 tenant_id 参数追加到末尾，
    # 若分页参数先入列会与 LIMIT/OFFSET 绑定错位。
    sql, sql_params = apply_tenant_scope(
        'SELECT %s FROM %s WHERE %s'
        % (', '.join(_TASK_COLUMNS), _TASKS_TABLE, where_sql),
        params, table=_TASKS_TABLE, data_source=data_source)
    sql += ' ORDER BY id DESC LIMIT ? OFFSET ?'
    sql_params = sql_params + [page_size, (page - 1) * page_size]
    items = [_task_item(row, object_type) for row in data_source.query(sql, sql_params)]

    return {
        'items': items,
        'total': total,
        'page': page,
        'page_size': page_size,
        'groups': _group_counts(object_type, doc_refs),
    }


def _child_ids(data_source, child_type: str, parent_field: str,
               record_id: Any) -> List[Any]:
    meta_obj = registry.get(child_type)
    table_name = getattr(meta_obj, 'table_name', '') if meta_obj else ''
    if not table_name or not parent_field:
        return []
    sql, params = apply_tenant_scope(
        'SELECT id FROM "%s" WHERE "%s" = ?' % (table_name, parent_field),
        [record_id], table=table_name, data_source=data_source)
    try:
        return [row.get('id') for row in data_source.query(sql, params)]
    except Exception:  # noqa: BLE001 - 子对象缺失时不阻断抬头任务分区
        return []


def _parse_inputs(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def _task_item(row: Dict[str, Any], head_object_type: str) -> Dict[str, Any]:
    inputs = _parse_inputs(row.get('inputs'))
    due_at = row.get('due_at') or ''
    status = row.get('status') or ''
    return {
        'id': row.get('id'),
        'code': row.get('code') or '',
        'title': row.get('title') or '',
        'type': row.get('type') or '',
        'status': status,
        'priority': row.get('priority') or '',
        'executor_type': row.get('executor_type') or '',
        'executor_assignee': row.get('executor_assignee') or '',
        'due_at': due_at,
        'overdue': _is_overdue(due_at, status),
        'doc_ref': row.get('doc_ref') or '',
        'doc_ref_type': row.get('doc_ref_type') or '',
        'doc_ref_id': row.get('doc_ref_id'),
        'is_head': (row.get('doc_ref_type') == head_object_type),
        'approve_permission': inputs.get('approve_permission') or '',
        'context_object': inputs.get('context_object') or {},
    }


def _is_overdue(due_at: str, status: str) -> bool:
    if not due_at or status in _CLOSED_TASK_STATUSES:
        return False
    text = str(due_at).replace('T', ' ').strip()
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text[:len(datetime.now().strftime(fmt))],
                                     fmt) < datetime.now()
        except ValueError:
            continue
    return False


def _group_counts(object_type: str, doc_refs: List[tuple]) -> List[Dict[str, Any]]:
    """按 doc_ref_type 归组，供前端显示「案例 / 处置动作」两个分组。"""
    counts: Dict[str, int] = {}
    for ref_type, _ in doc_refs:
        counts[ref_type] = counts.get(ref_type, 0) + 1
    groups = []
    for ref_type, count in counts.items():
        meta_obj = registry.get(ref_type)
        semantics = getattr(meta_obj, 'semantics', None) if meta_obj else None
        groups.append({
            'object_type': ref_type,
            'label': (getattr(semantics, 'meaning', '') or ref_type),
            'object_count': count,
        })
    return groups
