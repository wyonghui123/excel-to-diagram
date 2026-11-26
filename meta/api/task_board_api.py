"""作业层任务看板 REST 蓝图 — 只读聚合视图（`task_kind` 非空）。

对应方案:
  docs/specs/spec-wms-task-board-ui-2026-11-26.md

纪律（单一事实审视 §8）:
- 纯读时投影：0 落列、0 新事实；进度/实际量读时聚合（SOT-E13/E17）。
- 物理事实列 = `warehouse_task` 选择快照（W-06），标注「计划」、不参与对账。
- 行级可见性复用 `task_inbox._visible`（fail-closed），管理员不是可见性后门。
- 边界：`task_kind` 为空的任务不进本视图（通用任务走 TaskCenter）。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from flask import Blueprint, request

from meta.api._response_contract import json_response
from meta.core.datasource import get_data_source
from meta.core.db_path import get_meta_db_path
from meta.core.query_spec import parse_query_spec
from meta.core.task_inbox import _visible
from meta.services.auth_middleware import (
    get_current_user, is_admin, login_required,
)

logger = logging.getLogger(__name__)

task_board_bp = Blueprint('task_board', __name__)

# 全量取行上限（防爆；作业任务量级受 idx_tasks_kind_status 约束，正常远小于此）
_MAX_SCAN = 2000


def _platform_ds():
    """平台库数据源（每请求调用，缓存安全）。"""
    return get_data_source("sqlite", database=get_meta_db_path())


def _actor(user) -> Optional[str]:
    from meta.core.actor_directory import canonical_actor_id
    return canonical_actor_id(user) or None


def _load_json(text: Any, fallback: Any) -> Any:
    if text is None or text == "":
        return fallback
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return fallback


# SELECT 列顺序（0-based 索引见 _row；新增列必须追加到尾部，不得插队）
_BASE_SELECT = """
SELECT
  t.id, t.code, t.title, t.type, t.status, t.priority, t.app_id,
  t.executor_type, t.executor_assignee, t.executor_candidates,
  t.assign_policy, t.due_at, t.created_by, t.updated_at,
  t.doc_ref_type, t.task_kind, t.group_id,
  wt.from_location_id, wt.to_location_id, wt.item_id, wt.uom_id,
  wt.qty, wt.base_qty, wt.batch_id, wt.stock_status, wt.hu_id,
  wt.reservation_id, wt.wave_id, wt.wave_line_id, wt.work_area_id,
  fl.code AS from_location_code, tl.code AS to_location_code,
  i.code AS item_code, i.name AS item_name,
  hu.hu_no, b.batch_no, w.wave_no, tg.group_no
FROM tasks t
LEFT JOIN warehouse_tasks wt ON wt.task_id = t.id
LEFT JOIN locations fl ON fl.id = wt.from_location_id
LEFT JOIN locations tl ON tl.id = wt.to_location_id
LEFT JOIN items i ON i.id = wt.item_id
LEFT JOIN handling_units hu ON hu.id = wt.hu_id
LEFT JOIN batches b ON b.id = wt.batch_id
LEFT JOIN waves w ON w.id = wt.wave_id
LEFT JOIN task_groups tg ON tg.id = t.group_id
"""


def _visibility_task(r) -> Dict[str, Any]:
    """把 SELECT 行投影成 `_visible` 所需的 task dict（字段与 _row_to_task 同语义）。"""
    return {
        "id": r[0],
        "type": r[3],
        "status": r[4],
        "app_id": r[6] or "",
        "executor_type": r[7] or "human",
        "executor_assignee": r[8] or "",
        "executor_candidates": _load_json(r[9], []),
        "assign_policy": r[10] or "direct",
        "created_by": r[12] or "",
        "doc_ref_type": r[14] or "",
    }


def _row(r) -> Dict[str, Any]:
    """SELECT 行 → 看板条目（物理事实列标注「计划」语义，见 §8 单一事实审视）。"""
    return {
        "task_id": r[0],
        "code": r[1] or r[0],
        "title": r[2],
        "type": r[3],
        "status": r[4],
        "task_kind": r[15],
        "group_id": r[16] or None,
        # 物理事实 = warehouse_task 选择快照（W-06），计划值、只读、不参与对账
        "from_location_code": r[30] or None,
        "to_location_code": r[31] or None,
        "item_code": r[32] or None,
        "item_name": r[33] or None,
        "qty_planned": r[21],
        "base_qty": r[22],
        "batch_no": r[35] or None,
        "stock_status": r[24] or None,
        "hu_no": r[34] or None,
        "reservation_id": r[26] or None,
        "wave_id": r[27] or None,
        "wave_no": r[36] or None,
        "work_area_id": r[29] or None,
        # 溯源（只读投影，权威在 task_group / task 自身）
        "group_no": r[37] or None,
        "executor_assignee": r[8] or None,
        "due_at": r[11] or None,
        "updated_at": r[13] or None,
    }


def _build_where(task_kind, status, work_area_id, wave_id, group_id, item_id):
    where = ["t.task_kind IS NOT NULL", "t.task_kind != ''"]
    params: List[Any] = []
    if task_kind:
        where.append("t.task_kind = ?"); params.append(task_kind)
    if status:
        where.append("t.status = ?"); params.append(status)
    if work_area_id:
        where.append("wt.work_area_id = ?"); params.append(int(work_area_id))
    if wave_id:
        where.append("wt.wave_id = ?"); params.append(int(wave_id))
    if group_id:
        where.append("t.group_id = ?"); params.append(int(group_id))
    if item_id:
        where.append("wt.item_id = ?"); params.append(int(item_id))
    return "WHERE " + " AND ".join(where), params


def task_board_list(*, user, data_source=None, task_kind=None, status=None,
                    work_area_id=None, wave_id=None, group_id=None, item_id=None,
                    page=1, page_size=50):
    """作业层任务看板（只读聚合 + 行级可见性）。Returns: (payload, http_status)

    data_source: 测试注入内存库；缺省走平台库（每请求）。
    """
    ds = data_source or _platform_ds()
    where, params = _build_where(
        task_kind, status, work_area_id, wave_id, group_id, item_id)
    try:
        page = int(page)
        page_size = int(page_size)
    except (TypeError, ValueError):
        return {'success': False, 'message': 'page / page_size 必须为整数'}, 400
    if page <= 0 or page_size <= 0:
        return {'success': False, 'message': 'page / page_size 必须为正'}, 400
    page_size = min(page_size, 200)

    admin = is_admin(user)
    actor = _actor(user)

    # 管理员全量；非管理员按可见性内存过滤（口径同 task_query.list_tasks 的 actor 分支）。
    scan_limit = "" if admin else f" LIMIT {_MAX_SCAN}"
    sql = (_BASE_SELECT + where
           + " ORDER BY t.updated_at DESC, t.created_at DESC" + scan_limit)
    try:
        rows = ds.execute(sql, tuple(params)).fetchall()
    except Exception as e:  # noqa: BLE001 - 联查表缺列/缺表时不 500
        logger.error("[task-board] 查询失败: %s", e)
        return {'success': False, 'message': '看板查询失败'}, 500

    items: List[Dict[str, Any]] = []
    for r in rows:
        if not admin:
            vtask = _visibility_task(r)
            if not _visible(vtask, actor=actor, role_apps=None, actor_roles=None,
                            data_source=ds):
                continue
        items.append(_row(r))

    total = len(items)
    start = (page - 1) * page_size
    paged = items[start:start + page_size]
    return {'success': True, 'data': {'items': paged, 'total': total,
                                      'page': page, 'page_size': page_size}}, 200


@task_board_bp.route('/api/v1/task-board', methods=['GET'])
@login_required
def task_board_route():
    spec = parse_query_spec(request.args, default_page_size=50)
    args = request.args
    payload, code = task_board_list(
        user=get_current_user(),
        task_kind=args.get('task_kind') or None,
        status=args.get('status') or None,
        work_area_id=args.get('work_area_id') or None,
        wave_id=args.get('wave_id') or None,
        group_id=args.get('group_id') or None,
        item_id=args.get('item_id') or None,
        page=spec.page,
        page_size=spec.page_size,
    )
    return json_response(payload, code)
