# -*- coding: utf-8 -*-
"""在途日结对账作业（P0-T3 / T-3c）。

依据: docs/specs/research-mto-fulfillment-fusion-2026-12-11.md §9 T-3 / T-3c

职责：
  1. 归集在途派生量与在途库位余额的差异（`meta.core.delivery.transit.reconcile`，
     已排除 B6 延迟过账未清单据）；
  2. 差异入 outbox（`delivery.transit_mismatch`，同日同键幂等）；
  3. 每条差异用统一派生入口 `ensure_task` 建/复用处理任务
     （复用既有 task_kind='wms_count'，origin_key 指纹 = 机构+在途库位+物料）；
  4. 同作业内顺带执行在途超期扫描（`scan_overdue`），超期项入
     `delivery.transit_overdue` outbox（同一作业、同一事务边界）。

约束：
  · 任务只经 `meta.core.child_task.ensure_task` 创建，服务层不直插 tasks（派生守卫）；
  · 本服务是作业入口，无单据 ID；`reconcile` 只读，outbox/任务在同一事务写入。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from meta.core.child_task import ensure_task
from meta.core.delivery.transit import (
    enqueue_mismatch,
    enqueue_overdue,
    reconcile,
    scan_overdue,
)

logger = logging.getLogger(__name__)

ACTION_TRANSIT_RECONCILE = 'delivery.transit_reconcile'
TASK_KIND = 'wms_count'


def _get_ds():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def build_origin_key(item: Dict[str, Any]) -> str:
    """任务幂等指纹：同一机构+在途库位+物料的未清差异只保留一条任务。"""
    return 'delivery:transit_diff:%s:%s:%s' % (
        item.get('org_id'), item.get('transit_location_id'),
        item.get('item_id'))


def _ensure_diff_task(ds: Any, item: Dict[str, Any],
                      actor: str) -> Optional[str]:
    origin_key = build_origin_key(item)

    def factory() -> Dict[str, Any]:
        return {
            'title': '在途差异处理：库位 %s / 物料 %s' % (
                item.get('transit_location_id'), item.get('item_id')),
            'description': '在途派生量与库位余额不平，需盘点核实并调整',
            'type': 'story',
            'status': 'pending',
            'priority': 'P1',
            'executor_type': 'human',
            'assign_policy': 'claim',
            'task_kind': TASK_KIND,
            'inputs': json.dumps(
                {name: item.get(name) for name in (
                    'org_id', 'transit_location_id', 'item_id',
                    'delivery_count', 'derived_qty', 'actual_qty',
                    'delta', 'reconcile_date')},
                ensure_ascii=False),
            'created_by': actor,
            'created_at': _now(),
            'tenant_id': 1,
        }

    task_id, _created = ensure_task(
        ds, key={'origin_key': origin_key}, factory=factory,
        task_kind=TASK_KIND)
    return task_id or None


def run_reconcile(ds: Any = None, *, actor: str = 'system',
                  reconcile_date: Optional[str] = None,
                  limit: int = 500) -> Dict[str, Any]:
    """执行一次在途日结对账；返回差异数、入队事件数与处理任务。"""
    ds = ds or _get_ds()
    items: List[Dict[str, Any]] = reconcile(
        ds, limit=limit, reconcile_date=reconcile_date)
    queued = 0
    tasks: List[Dict[str, Any]] = []
    if items:
        with ds.transaction():
            queued = enqueue_mismatch(ds, items)
            for item in items:
                try:
                    task_id = _ensure_diff_task(ds, item, actor)
                except Exception as exc:  # noqa: BLE001 - 单条失败不阻断整批
                    logger.warning(
                        '[delivery][transit] 差异任务创建失败 key=%s: %s',
                        build_origin_key(item), exc)
                    continue
                if task_id:
                    tasks.append({'task_id': task_id,
                                  'origin_key': build_origin_key(item)})
    overdue: List[Dict[str, Any]] = scan_overdue(ds)
    overdue_queued = 0
    if overdue:
        with ds.transaction():
            overdue_queued = enqueue_overdue(ds, overdue)
    if items or overdue:
        logger.info('[delivery][transit] 日结完成 date=%s mismatches=%s '
                    'events=%s tasks=%s overdue=%s overdue_events=%s',
                    reconcile_date or _now()[:10], len(items), queued,
                    len(tasks), len(overdue), overdue_queued)
    return {'success': True,
            'data': {'mismatches': len(items),
                     'events_queued': queued,
                     'tasks': tasks,
                     'overdue': len(overdue),
                     'overdue_events_queued': overdue_queued},
            'message': ''}


def transit_reconcile_handler(params: Optional[Dict[str, Any]] = None,
                              context: Optional[Dict[str, Any]] = None
                              ) -> Dict[str, Any]:
    """作业入口：payload 可带 reconcile_date / limit。"""
    params = params or {}
    context = context or {}
    try:
        limit = int(params.get('limit') or 500)
    except (TypeError, ValueError):
        limit = 500
    try:
        return run_reconcile(
            _get_ds(),
            actor=str(context.get('actor') or 'system'),
            reconcile_date=params.get('reconcile_date'),
            limit=limit,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception('[delivery][transit] 在途日结对账失败')
        return {'success': False, 'data': None, 'message': str(exc)}