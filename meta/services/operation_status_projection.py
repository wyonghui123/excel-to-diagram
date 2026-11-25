# -*- coding: utf-8 -*-
"""[D-6 2026-11-25] 工序状态投影 —— `work_order_operations.status` 唯一写入口。

依据: docs/specs/spec-mes-masterdata-2026-11-24.md v1.5 §26 D-6
      docs/specs/spec-wms-work-execution-impl-2026-11-23.md XD-6

口径:
  · 该列是派生投影（schema 标注 readonly_always，通用 update 被拒），
    事实源是 `tasks.line_refs` 指向该工序的任务状态集合。
  · 任何 service 不得直接 UPDATE；只能调用 ``recompute``。
  · 必须与任务状态迁移在同一事务内调用（调用方控制事务边界）。
  · 不新增状态值：pending / running / completed / cancelled。

聚合:
  | 任务集合                                   | 投影值     |
  | 无任务                                     | pending    |
  | 任一执行中类（claimed/in_progress/blocked/ |
  | waiting_approval）                         | running    |
  | 全部完成类且至少一条 done                  | completed  |
  | 全部取消类                                 | cancelled  |
  | 其他混合                                   | pending    |
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence

OPERATION_TABLE = 'work_order_operations'
TASK_TABLE = 'tasks'

STATUS_PENDING = 'pending'
STATUS_RUNNING = 'running'
STATUS_COMPLETED = 'completed'
STATUS_CANCELLED = 'cancelled'

#: 执行中类：已认领 / 进行中 / 暂停（blocked）/ 整改（waiting_approval）
ACTIVE_STATUSES = frozenset({
    'claimed', 'in_progress', 'blocked', 'waiting_approval',
})
#: 完成类：完成 / 跳过
DONE_STATUSES = frozenset({'done', 'skipped'})
#: 取消类：取消 / 作废
CANCELLED_STATUSES = frozenset({'cancelled', 'dead'})


def _as_ids(operation_ids: Optional[Iterable[Any]]) -> List[Any]:
    ids: List[Any] = []
    for value in operation_ids or ():
        if value is None:
            continue
        text = str(value).strip()
        if not text:
            continue
        key: Any = int(text) if text.isdigit() else text
        if key not in ids:
            ids.append(key)
    return ids


def _table_exists(conn, name: str) -> bool:
    """探表：直接空查询，SQLite / PG 通用（不依赖 sqlite_master）。

    表名来自模块常量，不入 SQL 参数；缺失或不可读一律视为不存在，
    由调用方退回「无投影」而非报错。
    """
    try:
        conn.query('SELECT 1 FROM %s WHERE 1 = 0' % name, [])
    except Exception:  # noqa: BLE001 - 缺表/无权限不阻断迁移
        return False
    return True


def _load_json(value: Any) -> List[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item) for item in value]


def operation_ids_for_row(row: Dict[str, Any]) -> List[Any]:
    """从一行 task 中解析 `line_refs` 里的工序 id。"""
    return _as_ids(_load_json((row or {}).get('line_refs')))


def aggregate(statuses: Sequence[str]) -> str:
    """按 D-6 口径把任务状态集合聚合成工序状态。"""
    values = [str(item or '') for item in statuses]
    if not values:
        return STATUS_PENDING
    if any(value in ACTIVE_STATUSES for value in values):
        return STATUS_RUNNING
    if all(value in DONE_STATUSES for value in values) and 'done' in values:
        return STATUS_COMPLETED
    if all(value in CANCELLED_STATUSES for value in values):
        return STATUS_CANCELLED
    return STATUS_PENDING


def task_statuses_by_operation(conn,
                               operation_ids: Sequence[Any]) -> Dict[Any, List[str]]:
    """查全部带 `line_refs` 的任务，按 `line_refs` 归集到工序。"""
    wanted = set(_as_ids(operation_ids))
    grouped: Dict[Any, List[str]] = {}
    if not wanted or not _table_exists(conn, TASK_TABLE):
        return grouped
    rows = conn.query(
        'SELECT id, status, line_refs FROM %s '
        'WHERE line_refs IS NOT NULL' % TASK_TABLE, [])
    for row in rows:
        for op_id in operation_ids_for_row(row):
            if op_id in wanted:
                grouped.setdefault(op_id, []).append(str(row.get('status') or ''))
    return grouped


def recompute(conn, operation_ids: Optional[Iterable[Any]]) -> Dict[Any, str]:
    """重算并写回工序状态；返回 {工序 id: 新状态}（无变化也返回现值）。"""
    ids = _as_ids(operation_ids)
    if not ids or not _table_exists(conn, OPERATION_TABLE):
        return {}

    grouped = task_statuses_by_operation(conn, ids)
    stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    result: Dict[Any, str] = {}
    for op_id in ids:
        status = aggregate(grouped.get(op_id, []))
        conn.execute(
            'UPDATE %s SET status = ?, updated_at = ? WHERE id = ?'
            % OPERATION_TABLE, [status, stamp, op_id])
        result[op_id] = status
    return result
