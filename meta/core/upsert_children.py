# -*- coding: utf-8 -*-
"""CAP-21 子表差异更新（upsert），替代「全删重建」。

整表 `DELETE` 再 `INSERT` 会重新分配主键，冲掉子行上已累积的执行数据
（如工单组件的 qty_issued / issue_cost_amount）。本模块按稳定业务键做差异更新：

  · 键存在 → 只更新发生变化的列（保留主键与未提及列）
  · 键不存在 → 新增
  · `stale='delete'` → 删除本次未出现的旧行；`'keep'` 则保留

不读配置、不做业务判断、不管理事务（由调用方持有）。
"""

from typing import Any, Dict, Iterable, List

_STATS_KEYS = ('inserted', 'updated', 'unchanged', 'deleted')


def _same(current: Any, incoming: Any) -> bool:
    """列值比较：None 只与 None 等价，其余按字符串口径比较。

    字符串口径可避免 SQLite REAL / Decimal / int 的表示差异造成无意义更新；
    极端情况下（1 与 '1.0'）会多写一次 UPDATE，不改变结果。
    """
    if current is None or incoming is None:
        return current is None and incoming is None
    return str(current) == str(incoming)


def upsert_children(ds: Any, table: str, *, parent_field: str, parent_id: Any,
                    key_field: str, rows: Iterable[Dict[str, Any]],
                    immutable_fields: Iterable[str] = ('created_at',),
                    stale: str = 'delete') -> Dict[str, int]:
    """按 (parent, key) 差异更新子表，返回 `{inserted, updated, unchanged, deleted}`。

    rows: 每项为列名 → 值；`key_field` 为空视为新增行（不参与键匹配与 stale 判定）。
    immutable_fields: 更新时永不改写的列（默认 created_at）。
    stale: 'delete'（默认）删除未出现的旧行；'keep' 保留。
    """
    if stale not in ('delete', 'keep'):
        raise ValueError("stale 只支持 'delete' 或 'keep'：%r" % (stale,))
    immutable = set(immutable_fields or ())

    payloads: List[Dict[str, Any]] = [dict(row) for row in rows]
    seen = {}
    for index, payload in enumerate(payloads):
        key = payload.get(key_field)
        if key is None or key == '':
            payload.pop(key_field, None)
            continue
        normalized = str(key)
        if normalized in seen:
            raise ValueError('子表 %s 键 %s=%r 在入参中重复（第 %d 行）'
                             % (table, key_field, key, index))
        seen[normalized] = index

    from meta.core.tenant_sql_guard import apply_tenant_scope
    existing_sql, existing_params = apply_tenant_scope(
        'SELECT * FROM %s WHERE %s = ?' % (table, parent_field),
        [parent_id], table, data_source=ds)
    existing = ds.query(existing_sql, existing_params)
    existing_by_key = {}
    for record in existing:
        key = record.get(key_field)
        if key is not None:
            existing_by_key[str(key)] = record

    stats = {name: 0 for name in _STATS_KEYS}
    for payload in payloads:
        key = payload.get(key_field)
        current = existing_by_key.get(str(key)) if key is not None else None
        if current is None:
            payload.setdefault(parent_field, parent_id)
            ds.insert(table, payload)
            stats['inserted'] += 1
            continue
        changes = {
            field: value for field, value in payload.items()
            if field not in (parent_field, key_field, 'id')
            and field not in immutable
            and not _same(current.get(field), value)
        }
        if not changes:
            stats['unchanged'] += 1
            continue
        if not ds.update(table, current.get('id'), changes):
            raise RuntimeError('子表 %s 行 %r 更新失败（行已不存在）'
                               % (table, current.get('id')))
        stats['updated'] += 1

    if stale == 'delete':
        for normalized, record in existing_by_key.items():
            if normalized in seen:
                continue
            ds.delete(table, record.get('id'))
            stats['deleted'] += 1
    return stats