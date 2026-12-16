# -*- coding: utf-8 -*-
"""任务依赖服务（D6，A14 并入）。

依据: docs/specs/spec-wms-work-execution-d1-d6-2026-11-26.md §2（D6）
      docs/specs/spec-wms-work-execution-impl-2026-11-23.md §13.1 A14 / §13.3

口径:
  · 执行层依赖存 `task_dependencies`；与 `project_task_dependency`（计划层）互不写入（XD-5）。
  · P2 只物化 FS 到 `tasks.deps`（唯一物化源，供 `deps_satisfied` 门控）；
    SS/FF/SF 可存不可用，P3 再启用。
  · 不新增 `warehouse_task.sequence_no`（W-03）；排序仍用 `group_seq` / kind 规则。
"""
import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.meta_repository import MetaRepository
from meta.core.metadata_resolver import MetadataResolver
from meta.core.workflow_engine import deps_satisfied
from meta.core.inventory_errors import InventoryError
from meta.core.guard_support import is_blank as _blank
from meta.core.tenant_sql_guard import tenant_scoped_query

DEP_TABLE = MetadataResolver.table_name('task_dependency', 'task_dependencies')
TASK_TABLE = MetadataResolver.table_name('task', 'tasks')
DEPENDENCY_TYPES = ('FS', 'SS', 'FF', 'SF')


class TaskDependencyService:
    """执行层依赖的增删与 FS 物化。"""

    def __init__(self, data_source):
        self.ds = data_source

    def add(self, predecessor_task_id: Any, successor_task_id: Any,
            dependency_type: str = 'FS', lag_minutes: int = 0,
            actor: Optional[str] = None) -> Dict[str, Any]:
        with self.ds.transaction():
            return self._add(predecessor_task_id, successor_task_id,
                             dependency_type, lag_minutes, actor)

    def _add(self, predecessor, successor, dependency_type, lag_minutes,
             actor) -> Dict[str, Any]:
        dependency_type = str(dependency_type or 'FS').upper()
        if dependency_type not in DEPENDENCY_TYPES:
            raise InventoryError(
                'TASK_DEPENDENCY_TYPE_INVALID', '未知的依赖类型',
                {'dependency_type': dependency_type})
        if str(predecessor) == str(successor):
            raise InventoryError('TASK_DEPENDENCY_SELF', '任务不能依赖自身',
                                 {'task_id': predecessor})
        self._require_task(predecessor)
        self._require_task(successor)
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, dependency_type FROM %s WHERE predecessor_task_id = ? '
            'AND successor_task_id = ?' % DEP_TABLE,
            [predecessor, successor])
        if rows:
            return {'id': rows[0]['id'],
                    'dependency_type': rows[0]['dependency_type'],
                    'created': False}
        if self._would_cycle(predecessor, successor):
            raise InventoryError(
                'TASK_DEPENDENCY_CYCLE', '依赖会形成环路',
                {'predecessor_task_id': predecessor,
                 'successor_task_id': successor})
        cursor = MetaRepository(self.ds, 'task_dependency').insert({
            'predecessor_task_id': predecessor,
            'successor_task_id': successor,
            'dependency_type': dependency_type,
            'lag_minutes': int(lag_minutes or 0),
            'created_at': MetaRepository.now(),
            'updated_at': MetaRepository.now(),
        })
        # 单一物化源：加边即刷新投影，避免 tasks.deps 与依赖表漂移
        if dependency_type == 'FS':
            self._materialize(successor)
        return {'id': cursor, 'dependency_type': dependency_type,
                'created': True}

    def materialize_deps(self, successor_task_id: Any) -> List[Dict[str, Any]]:
        """把 FS 边写进 `tasks.deps`（P2 唯一物化源）。"""
        with self.ds.transaction():
            return self._materialize(successor_task_id)

    def _materialize(self, successor_task_id: Any) -> List[Dict[str, Any]]:
        rows = tenant_scoped_query(
            self.ds,
            "SELECT predecessor_task_id FROM %s WHERE successor_task_id = ? "
            "AND dependency_type = 'FS' ORDER BY predecessor_task_id"
            % DEP_TABLE, [successor_task_id])
        deps = [{'task_id': str(row['predecessor_task_id']), 'when': 'done'}
                for row in rows]
        MetaRepository(self.ds, 'task').update_allowed(successor_task_id, {
            'deps': json.dumps(deps, ensure_ascii=False),
            'updated_at': MetaRepository.now(),
        })
        return deps

    def can_start(self, task_id: Any) -> bool:
        """FS 门控：所有前置任务完成才可开始（fail-closed）。"""
        rows = tenant_scoped_query(
            self.ds, 'SELECT deps FROM tasks WHERE id = ?', [task_id])
        if not rows:
            return False
        deps = self._load_deps(rows[0].get('deps'))
        if not deps:
            return True
        status_by_id: Dict[str, str] = {}
        for dep in deps:
            key = dep.get('task_id')
            if _blank(key):
                continue
            found = tenant_scoped_query(
                self.ds, 'SELECT status FROM tasks WHERE id = ?', [key])
            if found:
                status_by_id[str(key)] = str(found[0].get('status') or '')
        return deps_satisfied(deps, status_by_id)

    # ------------------------------------------------------------------
    def _require_task(self, task_id: Any) -> None:
        rows = tenant_scoped_query(
            self.ds, 'SELECT 1 FROM tasks WHERE id = ?', [task_id])
        if not rows:
            raise InventoryError('TASK_NOT_FOUND', '任务不存在',
                                 {'task_id': task_id})

    def _would_cycle(self, predecessor: Any, successor: Any) -> bool:
        """加 P→S 前检查 S 是否已能到达 P（沿着 successor 方向走）。"""
        frontier = [successor]
        visited = set()
        while frontier:
            current = frontier.pop()
            key = str(current)
            if key == str(predecessor):
                return True
            if key in visited:
                continue
            visited.add(key)
            rows = tenant_scoped_query(
                self.ds,
                'SELECT successor_task_id FROM %s WHERE predecessor_task_id = ?'
                % DEP_TABLE, [current])
            frontier.extend(row['successor_task_id'] for row in rows)
        return False

    def _load_deps(self, value: Any) -> List[Dict[str, Any]]:
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return []
        if not isinstance(value, list):
            return []
        return [item for item in value if isinstance(item, dict)]
