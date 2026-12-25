# -*- coding: utf-8 -*-
"""派工包服务（B2）：五个派工动作 + 执行人读时继承。

依据:
  - docs/specs/spec-wms-work-execution-impl-2026-11-23.md §2.4 / §6.2 / EX-09 /
    EX-24 / SOT-E17；tasks 册 A3 / B2
  - docs/specs/tasks-wms-work-execution-2026-11-25.md B2

口径:
  · 状态机与 yaml 一致：draft → released → assigned → in_progress → closed，
    任意非终态 → cancelled；`closed` 只表示派工关闭，不代表任务完成。
  · 执行人优先级 `task.executor_assignee > group.executor_assignee`（EX-09）；
    组值是默认值，**创建任务时不复制**（W-09），由 `resolve_executor` 读时解析。
  · `task_group.work_area_id` 仅派工队列默认，必须属于组组织且为单仓作业区
    （EX-24 / SOT-E17）；`transport_trip` 组不写车辆/司机（S1）。
  · 本服务只动 `task_groups` 行，不写任务状态、不产生库存事务。
"""
from meta.core.meta_repository import MetaRepository
from meta.core.metadata_resolver import MetadataResolver
from datetime import datetime
from typing import Any, Dict, List, Optional
from meta.core.coercion import as_int
from meta.core.task_kind_profile import assert_group_type_allowed
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query

GROUP_TABLE = MetadataResolver.table_name('task_group', 'task_groups')
EXECUTOR_TYPES = ('user', 'team', 'device')
TRANSPORT_GROUP = 'transport_trip'

#: action -> (允许的来源状态, 目标状态)
TRANSITIONS = {
    'release': (('draft',), 'released'),
    'assign': (('released', 'assigned'), 'assigned'),
    'start': (('assigned',), 'in_progress'),
    'close': (('released', 'assigned', 'in_progress'), 'closed'),
    'cancel': (('draft', 'released', 'assigned', 'in_progress'), 'cancelled'),
}

GROUP_NOT_FOUND = 'TASK_GROUP_NOT_FOUND'
GROUP_STATUS_INVALID = 'TASK_GROUP_STATUS_INVALID'
GROUP_EXECUTOR_TYPE_INVALID = 'TASK_GROUP_EXECUTOR_TYPE_INVALID'
GROUP_WORK_AREA_CROSS_ORG = 'TASK_GROUP_WORK_AREA_CROSS_ORG'
GROUP_WORK_AREA_NOT_WAREHOUSE = 'TASK_GROUP_WORK_AREA_NOT_WAREHOUSE'
GROUP_RESOURCE_NOT_ALLOWED = 'TASK_GROUP_RESOURCE_NOT_ALLOWED'


def _to_int(value: Any) -> int:
    return as_int(value, default=0)


class TaskGroupError(ValueError):
    """派工包域业务错误；`code` 为稳定错误码。"""

    def __init__(self, code: str, message: str,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {'code': self.code, 'message': self.message,
                'details': self.details, 'success': False}


class TaskGroupService:
    """派工包动作与派工归属。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # 五个动作
    # ------------------------------------------------------------------
    def release(self, group_id: Any, actor: Optional[str] = None) -> Dict[str, Any]:
        return self._apply(group_id, 'release', {}, actor)

    def assign(self, group_id: Any, payload: Optional[Dict[str, Any]] = None,
               actor: Optional[str] = None) -> Dict[str, Any]:
        data = dict(payload or {})
        group = self._load(group_id)
        self._assert_from(group, 'assign')
        updates = {}

        executor_type = data.get('executor_type')
        if executor_type not in (None, ''):
            if executor_type not in EXECUTOR_TYPES:
                raise TaskGroupError(
                    GROUP_EXECUTOR_TYPE_INVALID, '执行人类型不在枚举内',
                    {'executor_type': executor_type,
                     'allowed': list(EXECUTOR_TYPES)})
            updates['executor_type'] = executor_type

        for field in ('executor_assignee', 'executor_candidates'):
            if field in data:
                updates[field] = data.get(field)

        if 'executor_resource_id' in data:
            if group.get('group_type') == TRANSPORT_GROUP:
                # S1：趟次组的车辆/司机只从 freight_order 读，不落组
                raise TaskGroupError(
                    GROUP_RESOURCE_NOT_ALLOWED,
                    'transport_trip 组不写执行资源（车辆/司机取自运输单）',
                    {'group_id': group.get('id')})
            updates['executor_resource_id'] = \
                _to_int(data.get('executor_resource_id')) or None

        if 'work_area_id' in data:
            work_area_id = _to_int(data.get('work_area_id')) or None
            if work_area_id:
                self._assert_work_area(group, work_area_id)
            updates['work_area_id'] = work_area_id

        return self._write(group, 'assigned', updates, actor)

    def start(self, group_id: Any, actor: Optional[str] = None) -> Dict[str, Any]:
        return self._apply(group_id, 'start', {}, actor)

    def close(self, group_id: Any, actor: Optional[str] = None) -> Dict[str, Any]:
        """关闭派工；不动任务状态（任务进度仍由任务自身推进）。"""
        return self._apply(group_id, 'close', {}, actor)

    def cancel(self, group_id: Any, actor: Optional[str] = None) -> Dict[str, Any]:
        return self._apply(group_id, 'cancel', {}, actor)

    # ------------------------------------------------------------------
    # 读时继承 / 进度
    # ------------------------------------------------------------------
    def resolve_executor(self, group_id: Any,
                         task: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """EX-09：任务执行人优先；任务为空时回落到组默认值。"""
        group = self._load(group_id)
        task = dict(task or {})
        assignee = task.get('executor_assignee')
        if assignee not in (None, ''):
            return {
                'executor_type': task.get('executor_type')
                or group.get('executor_type'),
                'executor_assignee': assignee,
                'source': 'task',
            }
        return {
            'executor_type': group.get('executor_type'),
            'executor_assignee': group.get('executor_assignee'),
            'source': 'group' if group.get('executor_assignee') else None,
        }

    def assert_task_kind_allowed(self, group_id: Any, task_kind: Any) -> bool:
        """T3-02：派工包类型必须允许该 task_kind（读 group_type 后校验）。"""
        group = self._load(group_id)
        return assert_group_type_allowed(self.ds, task_kind, group.get('group_type'))

    def progress(self, group_id: Any) -> Dict[str, Any]:
        """AC-08：进度读时聚合，不落组表。"""
        group = self._load(group_id)
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT * FROM v_task_group_progress WHERE group_id = ?',
                [_to_int(group.get('id'))])
        except Exception:  # noqa: BLE001 - 旧库无视图时直接聚合
            rows = self._aggregate(group.get('id'))
        row = rows[0] if rows else self._aggregate(group.get('id'))[0]
        return {
            'group_id': _to_int(group.get('id')),
            'group_no': group.get('group_no'),
            'task_total': _to_int(row.get('task_total')),
            'task_done': _to_int(row.get('task_done')),
            'task_open': _to_int(row.get('task_open')),
            'task_failed': _to_int(row.get('task_failed')),
            'task_blocked': _to_int(row.get('task_blocked')),
            'progress_pct': float(row.get('progress_pct') or 0.0),
        }

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _apply(self, group_id: Any, action: str,
               updates: Dict[str, Any], actor: Optional[str]) -> Dict[str, Any]:
        group = self._load(group_id)
        self._assert_from(group, action)
        return self._write(group, TRANSITIONS[action][1], updates, actor)

    def _write(self, group: Dict[str, Any], to_status: str,
               updates: Dict[str, Any], actor: Optional[str]) -> Dict[str, Any]:
        columns = dict(updates)
        columns['status'] = to_status
        columns['updated_at'] = MetaRepository.now()
        if to_status == 'released' and not group.get('released_at'):
            columns['released_at'] = MetaRepository.now()
        if to_status == 'closed' and not group.get('closed_at'):
            columns['closed_at'] = MetaRepository.now()
        if actor:
            columns['updated_by'] = actor

        assignments = ', '.join('%s = ?' % name for name in columns)
        with self.ds.transaction():
            tenant_scoped_execute(
                self.ds,
                'UPDATE %s SET %s WHERE id = ?' % (GROUP_TABLE, assignments),
                list(columns.values()) + [_to_int(group.get('id'))])
        return self._load(group.get('id'))

    def _assert_from(self, group: Dict[str, Any], action: str) -> None:
        allowed, target = TRANSITIONS[action]
        current = str(group.get('status') or '')
        if current not in allowed:
            raise TaskGroupError(
                GROUP_STATUS_INVALID,
                '派工包 %s 处于 %s，不能执行 %s' % (
                    group.get('group_no'), current, action),
                {'group_id': group.get('id'), 'status': current,
                 'action': action, 'allowed': list(allowed),
                 'target': target})

    def _assert_work_area(self, group: Dict[str, Any], work_area_id: int) -> None:
        """EX-24：作业区必须属于组组织且为单仓作业区。"""
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT wa.id, wa.warehouse_id, l.org_id, l.location_type '
                'FROM work_areas wa LEFT JOIN locations l '
                'ON l.id = wa.warehouse_id WHERE wa.id = ?', [work_area_id])
        except Exception:  # noqa: BLE001 - 旧夹具无 work_areas 时跳过
            rows = []
        if not rows:
            raise TaskGroupError(
                GROUP_WORK_AREA_CROSS_ORG, '作业区不存在或不可见',
                {'work_area_id': work_area_id, 'group_id': group.get('id')})
        row = rows[0]
        if _to_int(row.get('org_id')) != _to_int(group.get('org_id')):
            raise TaskGroupError(
                GROUP_WORK_AREA_CROSS_ORG,
                '作业区所属组织与派工包不一致（作业区不得充当组织归属）',
                {'work_area_id': work_area_id,
                 'group_org_id': group.get('org_id'),
                 'work_area_org_id': row.get('org_id')})
        location_type = row.get('location_type')
        if location_type and location_type != 'warehouse':
            raise TaskGroupError(
                GROUP_WORK_AREA_NOT_WAREHOUSE,
                '作业区必须挂在仓上级库位（location_type=warehouse）',
                {'work_area_id': work_area_id,
                 'warehouse_location_type': location_type})

    def _load(self, group_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(
            self.ds, 'SELECT * FROM %s WHERE id = ?' % GROUP_TABLE,
            [_to_int(group_id)])
        if not rows:
            raise TaskGroupError(GROUP_NOT_FOUND, '派工包不存在',
                                 {'group_id': group_id})
        return rows[0]

    def _aggregate(self, group_id: Any) -> List[Dict[str, Any]]:
        rows = tenant_scoped_query(
            self.ds,
            "SELECT COUNT(*) AS task_total, "
            "SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) AS task_done, "
            "SUM(CASE WHEN status IN ('pending', 'ready', 'claimed', "
            "'in_progress', 'blocked', 'waiting_approval') "
            "THEN 1 ELSE 0 END) AS task_open, "
            "SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS task_failed, "
            "SUM(CASE WHEN status = 'blocked' THEN 1 ELSE 0 END) AS task_blocked "
            'FROM tasks WHERE group_id = ?', [_to_int(group_id)])
        row = rows[0] if rows else {}
        total = _to_int(row.get('task_total'))
        done = _to_int(row.get('task_done'))
        row['progress_pct'] = round(100.0 * done / total, 1) if total else 0.0
        return [row]
