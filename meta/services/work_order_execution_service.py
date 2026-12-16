# -*- coding: utf-8 -*-
"""工单执行入口 —— 工序 → tasks 桥接（G13 / P3-2）

依据:
  docs/specs/tasks-project-g12-g13-execution-boundary-2026-11-01.md §6.2

口径:
  · `project_task` 不直接生成 `tasks`（上游 spec §8.2 硬规则 1）；
    本模块只接受 `work_order_id`，由工单执行入口调用。
  · 仅 `source_demand_type='project_task'` 的工单可桥接，且工单与源任务必须
    同一 `project_id`（AC-09）。
  · 每条工序创建一条 task：`doc_ref=work_order:<id>`、`line_refs=[工序 id]`
    （D10 方案 A：工序只存参数，动作流转只在 tasks）。
  · 幂等：按 `doc_ref` + 工序 `line_refs` 走 `core/child_task.ensure_task` 复用，
    重复调用不新增。
  · 不自开事务（与 work_order_service 同构，事务边界由调用方控制）。
"""

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.child_task import ensure_task
from meta.core.coercion import now_str
from meta.core.tenant_sql_guard import tenant_scoped_query

WORK_ORDER_TABLE = 'work_orders'
PROJECT_TASK_TABLE = 'project_tasks'
OPERATION_TABLE = 'work_order_operations'
TASK_TABLE = 'tasks'

SOURCE_DEMAND_PROJECT_TASK = 'project_task'


class BridgeError(ValueError):
    """桥接前置条件不满足；`rule` 供调用方定位拒绝原因。"""

    def __init__(self, message: str, rule: str = '',
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.rule = rule
        self.details = details or {}


def _as_id(value: Any) -> Optional[int]:
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def create_operation_tasks(ds, work_order_id: Any, *,
                           created_by: str,
                           executor_type: str = 'human') -> List[str]:
    """按工单工序创建执行 tasks，并回填指向工序的 `line_refs`。

    返回按工序顺序排列的 task id（含幂等命中的已有 id）。
    """
    wo_id = _as_id(work_order_id)
    if wo_id is None:
        raise BridgeError('工单 ID 非法：%s' % work_order_id,
                          rule='WORK_ORDER_NOT_FOUND',
                          details={'work_order_id': work_order_id})

    wo_rows = tenant_scoped_query(
        ds,
        'SELECT id, project_id, source_demand_type, source_demand_id '
        'FROM %s WHERE id = ?' % WORK_ORDER_TABLE,
        [wo_id],
    )
    work_order = wo_rows[0] if wo_rows else None
    if work_order is None:
        raise BridgeError('工单不存在：%s' % wo_id,
                          rule='WORK_ORDER_NOT_FOUND',
                          details={'work_order_id': wo_id})

    if work_order.get('source_demand_type') != SOURCE_DEMAND_PROJECT_TASK:
        raise BridgeError(
            '仅 project_task 来源的工单可桥接任务（当前：%s）'
            % work_order.get('source_demand_type'),
            rule='BRIDGE_SOURCE_NOT_PROJECT_TASK',
            details={'work_order_id': wo_id,
                     'source_demand_type': work_order.get('source_demand_type')})

    source_task_id = _as_id(work_order.get('source_demand_id'))
    project_task = None
    if source_task_id is not None:
        task_rows = tenant_scoped_query(
            ds,
            'SELECT id, project_id FROM %s WHERE id = ?' % PROJECT_TASK_TABLE,
            [source_task_id],
        )
        project_task = task_rows[0] if task_rows else None
    if project_task is None:
        raise BridgeError(
            '工单来源项目任务不存在：%s' % work_order.get('source_demand_id'),
            rule='PROJECT_MISMATCH',
            details={'work_order_id': wo_id,
                     'source_demand_id': work_order.get('source_demand_id')})

    wo_project = _as_id(work_order.get('project_id'))
    task_project = _as_id(project_task.get('project_id'))
    if wo_project != task_project:
        raise BridgeError(
            '工单与来源项目任务不属于同一项目（%s != %s）'
            % (wo_project, task_project),
            rule='PROJECT_MISMATCH',
            details={'work_order_id': wo_id,
                     'work_order_project_id': wo_project,
                     'task_project_id': task_project})

    operations = tenant_scoped_query(
        ds,
        'SELECT id, operation_name FROM %s WHERE work_order_id = ? '
        'ORDER BY seq, id' % OPERATION_TABLE, [wo_id])
    if not operations:
        raise BridgeError('工单无工序，无法创建执行任务：%s' % wo_id,
                          rule='OPERATION_NOT_FOUND',
                          details={'work_order_id': wo_id})

    doc_ref = 'work_order:%s' % wo_id
    task_ids: List[str] = []
    stamp = now_str()

    # D-7：按 seq 升序串行，deps 物化为上一条任务（done_or_skipped，跳过不阻断）；
    # 重入时整链重建（幂等）。
    prev_id: Optional[str] = None
    for operation in operations:
        op_id = str(operation.get('id'))
        deps = ([{'task_id': prev_id, 'when': 'done_or_skipped'}]
                if prev_id else [])
        deps_json = json.dumps(deps) if deps else None

        def _new_task_row(op=operation, op_key=op_id, deps_value=deps_json):
            return {
                'title': op.get('operation_name') or ('工序 %s' % op_key),
                'type': 'story',
                'status': 'pending',
                'priority': 'P2',
                'executor_type': executor_type,
                'created_by': created_by,
                'doc_ref': doc_ref,
                'line_refs': json.dumps([op_key]),
                'deps': deps_value,
                'created_at': stamp,
                'updated_at': stamp,
            }

        # CAP-35：doc_ref + 工序 line_refs 为幂等键；桥接任务无状态语义，
        # state_filter=() 表示任意状态都视为已建（与原 _existing_refs 口径一致）。
        task_id, created = ensure_task(
            ds,
            key={'doc_ref': doc_ref, 'line_refs': [op_id]},
            factory=_new_task_row,
            state_filter=(),
            reuse='latest',
            line_key='line_refs',
        )
        if not created:
            ds.update(TASK_TABLE, task_id, {
                'deps': deps_json, 'updated_at': stamp})
        task_ids.append(task_id)
        prev_id = task_id

    # D-6：桥接与状态投影同事务，避免工序状态滞后于任务事实。
    import meta.services.status_reducers  # noqa: F401 - 触发状态投影注册
    from meta.core.status_projection import apply_projection
    apply_projection(ds, 'work_order_operation_status',
                     [str(operation.get('id')) for operation in operations])

    # D-7：无 run 的桥接链由单据级推进器提升首条（deps 为空即 ready）。
    from meta.core.workflow_engine import advance_doc
    advance_doc(ds, doc_ref, actor=created_by or 'engine')

    return task_ids
