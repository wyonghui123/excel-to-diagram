# -*- coding: utf-8 -*-
"""资产作业服务（D5）。

依据: docs/specs/spec-wms-work-execution-d1-d6-2026-11-26.md §2（D5）

口径:
  · `asset_tasks` 是资产的 1:1 作业事实；位置/保管人事实以本表为准。
  · 确认只更新 `equipment.location_id` / `lifecycle_status`（位置与状态投影），
    **不写 `inventory_transactions`、不建 `warehouse_tasks`**。
  · 确认必须留结果行（`task_events`，doc_ref=client_token），幂等锚即该行。
"""
import json
import logging
from datetime import datetime
from typing import Any, Dict, Optional
from uuid import uuid4

from meta.services.equipment_warranty_service import (
    EquipmentWarrantyService,
    build_warranty_warning,
)
from meta.core.meta_repository import MetaRepository
from meta.core.metadata_resolver import MetadataResolver
from meta.core.repository_support import table_exists
from meta.core.feature_flags import is_enabled
from meta.core.inventory_errors import InventoryError
from meta.core.guard_support import is_blank as _blank
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query

ASSET_TABLE = MetadataResolver.table_name('asset_task', 'asset_tasks')
TASK_TABLE = MetadataResolver.table_name('task', 'tasks')
EVENT_TABLE = MetadataResolver.table_name('task_event', 'task_events')
EQUIPMENT_TABLE = MetadataResolver.table_name('equipment', 'equipment')
FEATURE_FLAG = 'ENABLE_WMS_WORK_EXECUTION'
CONFIRMABLE_STATUSES = ('ready', 'claimed', 'in_progress')

logger = logging.getLogger(__name__)


class AssetTaskService:
    """资产作业确认（移位 / 安装 / 拆卸 / 保管人变更 / 退役）。"""

    def __init__(self, data_source):
        self.ds = data_source

    def confirm(self, task_id: Any,
                payload: Optional[Dict[str, Any]] = None,
                actor: Optional[str] = None) -> Dict[str, Any]:
        with self.ds.transaction():
            return self._confirm(task_id, payload or {}, actor)

    def _confirm(self, task_id: Any, payload: Dict[str, Any],
                 actor: Optional[str]) -> Dict[str, Any]:
        client_token = str(payload.get('client_token') or '').strip()
        if not client_token:
            raise InventoryError('TASK_TOKEN_REQUIRED', '确认缺少 client_token',
                                 {'task_id': task_id})
        task = self._load_task(task_id)
        if not _blank(task.get('task_kind')) and not is_enabled(FEATURE_FLAG):
            raise InventoryError('TASK_FEATURE_DISABLED',
                                 '作业层未启用，不能执行作业类任务',
                                 {'task_id': task_id})
        if task.get('status') not in CONFIRMABLE_STATUSES:
            raise InventoryError(
                'TASK_STATUS_INVALID', '任务 %s 处于 %s，不可确认'
                % (task_id, task.get('status')),
                {'task_id': task_id, 'status': task.get('status')})

        asset = self._load_asset(task_id)
        if asset is None:
            raise InventoryError('ASSET_TASK_NOT_FOUND',
                                 '资产作业缺少 asset_tasks 事实行',
                                 {'task_id': task_id})
        # 资产作业无库存物理事实：存在 warehouse_task 即配置错误
        if self._table_exists('warehouse_tasks'):
            rows = tenant_scoped_query(
                self.ds,
                'SELECT 1 FROM warehouse_tasks WHERE task_id = ? LIMIT 1',
                [task_id])
            if rows:
                raise InventoryError('ASSET_WT_NOT_ALLOWED',
                                     '资产作业不得挂 warehouse_task',
                                     {'task_id': task_id})

        if self._event_posted(task_id, client_token):
            return self._with_warranty_warning(
                self._summary(task_id, asset), asset)

        # EX-12：存在未处置异常的任务不得进入 done
        open_count = self._open_exception_count(task_id)
        if open_count:
            raise InventoryError(
                'TASK_EXCEPTION_OPEN', '存在未处置异常，不能完成任务',
                {'task_id': task_id, 'open_exceptions': open_count})

        equipment = self._load_equipment(asset.get('equipment_id'))
        if equipment is None:
            raise InventoryError('ASSET_EQUIPMENT_NOT_FOUND', '设备不存在',
                                 {'task_id': task_id,
                                  'equipment_id': asset.get('equipment_id')})

        prior_status = task.get('status')
        self._apply_asset(asset, actor)
        self._set_task_done(task_id)
        self._write_event(task_id, prior_status, client_token, asset, actor)
        return self._with_warranty_warning(
            self._summary(task_id, asset), asset)

    # ------------------------------------------------------------------
    def _load_task(self, task_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(
            self.ds, 'SELECT * FROM tasks WHERE id = ?', [task_id])
        if not rows:
            raise InventoryError('TASK_NOT_FOUND', '任务不存在',
                                 {'task_id': task_id})
        return rows[0]

    def _load_asset(self, task_id: Any) -> Optional[Dict[str, Any]]:
        if not self._table_exists(ASSET_TABLE):
            return None
        rows = tenant_scoped_query(
            self.ds, 'SELECT * FROM %s WHERE task_id = ?' % ASSET_TABLE,
            [task_id])
        return rows[0] if rows else None

    def _load_equipment(self, equipment_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(equipment_id) or not self._table_exists(EQUIPMENT_TABLE):
            return None
        rows = tenant_scoped_query(
            self.ds, 'SELECT * FROM %s WHERE id = ?' % EQUIPMENT_TABLE,
            [equipment_id])
        return rows[0] if rows else None

    def _apply_asset(self, asset: Dict[str, Any],
                     actor: Optional[str]) -> None:
        """把资产作业结果投影到 equipment；不产生任何库存事务。"""
        equipment_id = asset.get('equipment_id')
        action = str(asset.get('asset_action') or '').strip()
        updates = []
        params = []
        if action != 'retire' and not _blank(asset.get('to_location_id')):
            updates.append('location_id = ?')
            params.append(asset.get('to_location_id'))
        if action == 'retire':
            updates.append("lifecycle_status = 'RETIRED'")
            if self._column_exists(EQUIPMENT_TABLE, 'retirement_date'):
                updates.append('retirement_date = ?')
                params.append(MetaRepository.now())
        if updates:
            params.append(equipment_id)
            tenant_scoped_execute(
                self.ds,
                'UPDATE %s SET %s WHERE id = ?'
                % (EQUIPMENT_TABLE, ', '.join(updates)), params)

    def _set_task_done(self, task_id: Any) -> None:
        repo = MetaRepository(self.ds, 'task')
        current = repo.fetch(task_id) or {}
        now = MetaRepository.now()
        # started_at 保持首写语义（COALESCE），故先读后写而非直接覆盖
        repo.update_allowed(task_id, {
            'status': 'done',
            'started_at': current.get('started_at') or now,
            'finished_at': now,
            'updated_at': now,
        })

    def _event_posted(self, task_id: Any, client_token: str) -> bool:
        if not self._table_exists(EVENT_TABLE):
            return False
        rows = tenant_scoped_query(
            self.ds,
            "SELECT 1 FROM task_events WHERE task_id = ? "
            "AND event_type = 'asset_confirm' AND doc_ref = ? LIMIT 1",
            [task_id, client_token])
        return bool(rows)

    def _write_event(self, task_id: Any, from_status: Any, client_token: str,
                     asset: Dict[str, Any], actor: Optional[str]) -> None:
        if not self._table_exists(EVENT_TABLE):
            return
        now = MetaRepository.now()
        snapshot = {
            'client_token': client_token,
            'asset_action': asset.get('asset_action'),
            'equipment_id': asset.get('equipment_id'),
            'to_location_id': asset.get('to_location_id'),
            'to_custodian': asset.get('to_custodian'),
        }
        tenant_scoped_execute(
            self.ds,
            'INSERT INTO %s (id, task_id, event_type, from_status, to_status, '
            'actor, payload, doc_ref, occurred_at, created_at) '
            "VALUES (?, ?, 'asset_confirm', ?, 'done', ?, ?, ?, ?, ?)" % EVENT_TABLE,
            [uuid4().hex, task_id, from_status, actor,
             json.dumps(snapshot, ensure_ascii=False, default=str),
             client_token, now, now])

    def _summary(self, task_id: Any, asset: Dict[str, Any]) -> Dict[str, Any]:
        """与 WorkExecutionService._summary 保持同一形状，资产专属字段追加在后。"""
        return {
            'task_id': task_id,
            'task_status': 'done',
            'confirmed_qty': 0,
            'remaining_qty': None,
            'transaction_ids': [],
            'exception_ids': [],
            'reversal_ids': [],
            'asset_action': asset.get('asset_action'),
            'equipment_id': asset.get('equipment_id'),
            'to_location_id': asset.get('to_location_id'),
            'inventory_transactions': 0,
        }

    def _with_warranty_warning(self, summary: Dict[str, Any],
                               asset: Dict[str, Any]) -> Dict[str, Any]:
        """retire 作业确认后追加在保提示（只读、非阻断；查询失败不改摘要）。"""
        if str(asset.get('asset_action') or '').strip() != 'retire':
            return summary
        try:
            hit = EquipmentWarrantyService(self.ds).find_active_coverage(
                asset.get('equipment_id'))
            warning = build_warranty_warning(hit)
        except Exception:  # noqa: BLE001 - 提示失败不影响确认
            logger.warning('退役确认在保提示查询失败（不影响确认）：%s',
                           asset.get('equipment_id'), exc_info=True)
            return summary
        if warning:
            summary['warnings'] = [warning]
        return summary

    def _open_exception_count(self, task_id: Any) -> int:
        if not self._table_exists('task_exceptions'):
            return 0
        rows = tenant_scoped_query(
            self.ds,
            "SELECT COUNT(*) AS n FROM task_exceptions "
            "WHERE task_id = ? "
            "AND status IN ('open', 'pending_review', 'escalated')", [task_id])
        return int(rows[0]['n'] or 0) if rows else 0

    def _table_exists(self, name: str) -> bool:
        return table_exists(self.ds, name)

    def _column_exists(self, table: str, column: str) -> bool:
        try:
            self.ds.query(
                f'SELECT {column} FROM {table} WHERE 1 = 0 '
                '/* tenant_id: schema 列探针，不读取数据行 */', [])
        except Exception:  # noqa: BLE001 - 缺列按不存在
            return False
        return True
