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
from meta.core.task_assignment import is_candidate
from meta.core.tenant_context import current_tenant_id
from meta.core.task_inbox import _visible
from meta.services.auth_middleware import (
    get_current_user, is_admin, login_required,
)
from meta.services.work_execution_service import EXEC_DOC_TYPE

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
        # RF / 移动端列表所需（只追加，不调整既有下标）
        "priority": r[5] or None,
        "assign_policy": r[10] or "direct",
        # 由 _fill_item_facts 回填（辅助字段不可用时为 None，不影响主查询）
        "uom_code": None,
        "item_barcode": None,
    }


def _build_where(task_kind, status, work_area_id, wave_id, group_id, item_id,
                 task_kinds=None):
    where = ["t.task_kind IS NOT NULL", "t.task_kind != ''"]
    params: List[Any] = []
    if task_kind:
        where.append("t.task_kind = ?"); params.append(task_kind)
    if task_kinds is not None:
        if not task_kinds:
            # 显式空集（如 mobile=1 但无准入 kind）→ 直接无结果
            where.append('1 = 0')
        else:
            placeholders = ','.join('?' * len(task_kinds))
            where.append(f"t.task_kind IN ({placeholders})")
            params.extend(task_kinds)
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


_PRIORITY_RANK = {'P0': 0, 'P1': 1, 'P2': 2, 'P3': 3}
_SORT_KEYS = ('priority', 'due', 'location')


def _pending_exception_task_ids(ds, task_ids):
    """存在未处置异常（open / 待审核 / 已升级）的 task_id 集合。

    口径说明：`manual_review` 自 v387 起写 status='pending_review'，
    待处理状态是异常自身的独立事实，不再依赖任务是否 blocked。
    """
    ids = [t for t in task_ids if t]
    if not ids:
        return set()
    placeholders = ','.join('?' * len(ids))
    try:
        rows = ds.query(
            "SELECT DISTINCT task_id FROM task_exceptions "
            "WHERE status IN ('open', 'pending_review', 'escalated') "
            f"AND task_id IN ({placeholders})", ids)
    except Exception as e:  # noqa: BLE001 - 缺表时视为无待处理异常
        logger.warning("[task-board] 异常表查询失败: %s", e)
        return set()
    return {r['task_id'] for r in rows}


def _apply_scope(rows, scope, actor, ds):
    """按 scope 过滤**原始 SELECT 行**（必须在 _row 之前：pool 需要 is_candidate）。"""
    if not scope:
        return rows
    if scope == 'pool':
        return [r for r in rows
                if (r[4] or '') == 'ready'
                and (r[10] or 'direct') == 'claim'
                and is_candidate(_visibility_task(r), actor)]
    if scope == 'mine':
        # 「我的」= 已领取/进行中 + 直接指派给我且待执行（direct 不进候选池）
        return [r for r in rows
                if ((r[4] or '') in ('claimed', 'in_progress')
                    or ((r[4] or '') == 'ready'
                        and (r[10] or 'direct') == 'direct'))
                and (r[8] or '') == actor]
    if scope == 'exceptions':
        hit = _pending_exception_task_ids(ds, [r[0] for r in rows])
        return [r for r in rows if r[0] in hit]
    return rows


def _sort_items(items, sort):
    """排序口径：priority(P0→P3) → due_at(空值最后) → 库位码 → task_id（稳定）。"""
    if sort == 'due':
        return sorted(items, key=lambda x: (x.get('due_at') or '9999-12-31',
                                            x.get('task_id') or ''))
    if sort == 'location':
        return sorted(items, key=lambda x: (
            x.get('from_location_code') or x.get('to_location_code') or '~',
            x.get('task_id') or ''))
    return sorted(items, key=lambda x: (
        _PRIORITY_RANK.get(x.get('priority'), 9),
        x.get('due_at') or '9999-12-31',
        x.get('from_location_code') or x.get('to_location_code') or '~',
        x.get('task_id') or ''))


def _fill_confirmed(items, ds):
    """当页一次性批量回填已确认量（禁逐行 _confirmed_qty → N+1）。

    WHERE 与 `WorkExecutionService._confirmed_qty` 逐字同口径（SOT-E13）：
    只统计未被冲销的出账腿；口径变化必须两处同步。
    """
    if not items:
        return items
    ids = [it['task_id'] for it in items if it.get('task_id')]
    confirmed: Dict[Any, float] = {}
    if ids:
        placeholders = ','.join('?' * len(ids))
        try:
            rows = ds.query(
                "SELECT source_doc_id AS task_id, COALESCE(SUM(qty), 0) AS qty "
                "FROM inventory_transactions "
                f"WHERE source_doc_type = '{EXEC_DOC_TYPE}' AND direction = 'out' "
                "AND reversal_of_transaction_id IS NULL "
                "AND id NOT IN (SELECT reversal_of_transaction_id "
                "FROM inventory_transactions "
                "WHERE reversal_of_transaction_id IS NOT NULL) "
                f"AND source_doc_id IN ({placeholders}) "
                "GROUP BY source_doc_id", ids)
            confirmed = {r['task_id']: float(r['qty'] or 0) for r in rows}
        except Exception as e:  # noqa: BLE001 - 缺表时按 0 处理（与 _confirmed_qty 一致）
            logger.warning("[task-board] 已确认量聚合失败，按 0 处理: %s", e)
    for it in items:
        qty = round(confirmed.get(it['task_id'], 0.0), 6)
        it['qty_confirmed'] = qty
        planned = it.get('qty_planned')
        it['qty_remaining'] = (None if planned is None
                               else max(float(planned) - qty, 0.0))
    return items


def _fill_item_facts(items, facts, ds):
    """回填 `uom_code` / `item_barcode`（当页 2 条批量查询，失败降级 None）。

    facts: task_id -> (item_id, uom_id)，取自原始 SELECT 行（r[19]/r[20]）。
    独立查询而非 JOIN：老库 / 精简库缺 `items.barcode` 时只降级该字段，
    不会让整张看板 500（与 W-06「物理事实只读投影」的容错风格一致）。
    """
    if not items:
        return items
    item_ids, uom_ids = set(), set()
    for it in items:
        pair = facts.get(it['task_id']) or (None, None)
        if pair[0] is not None:
            item_ids.add(pair[0])
        if pair[1] is not None:
            uom_ids.add(pair[1])
    barcodes, uom_codes = {}, {}
    if item_ids:
        ph = ','.join('?' * len(item_ids))
        try:
            rows = ds.query(f"SELECT id, barcode FROM items WHERE id IN ({ph})",
                            sorted(item_ids))
            barcodes = {r['id']: r['barcode'] for r in rows}
        except Exception as e:  # noqa: BLE001 - 缺 barcode 列时降级
            logger.warning("[task-board] 物料条码查询失败，降级 None: %s", e)
    if uom_ids:
        ph = ','.join('?' * len(uom_ids))
        try:
            rows = ds.query(f"SELECT id, code FROM uoms WHERE id IN ({ph})",
                            sorted(uom_ids))
            uom_codes = {r['id']: r['code'] for r in rows}
        except Exception as e:  # noqa: BLE001 - 缺 uoms 表时降级
            logger.warning("[task-board] 单位查询失败，降级 None: %s", e)
    for it in items:
        item_id, uom_id = facts.get(it['task_id']) or (None, None)
        it['item_barcode'] = barcodes.get(item_id)
        it['uom_code'] = uom_codes.get(uom_id)
    return items


def _mobile_admitted_kinds(ds) -> set:
    """手持终端准入 kind（唯一事实 = task_kind_profiles.mobile_enabled）。

    缺表 / 查询失败一律返回空集（fail-closed），不退回前端白名单。
    """
    try:
        rows = ds.query(
            'SELECT kind FROM task_kind_profiles '
            'WHERE tenant_id = ? AND is_mobile_enabled = 1 AND is_enabled = 1',
            [current_tenant_id()])
    except Exception as e:  # noqa: BLE001 - 老库缺列/缺表时 fail-closed
        logger.warning('[task-board] 手持准入配置读取失败: %s', e)
        return set()
    return {r['kind'] for r in rows if r['kind']}


def task_board_list(*, user, data_source=None, task_kind=None, status=None,
                    work_area_id=None, wave_id=None, group_id=None, item_id=None,
                    scope=None, sort='priority', page=1, page_size=50,
                    task_kinds=None, mobile=False):
    """作业层任务看板（只读聚合 + 行级可见性）。Returns: (payload, http_status)

    data_source: 测试注入内存库；缺省走平台库（每请求）。
    scope: pool(待领取) / mine(我的) / exceptions(待主管处理) / None(全量)
    task_kinds: 任务类型白名单（与 task_kind 同时存在时取交集）
    mobile: True 时只保留 profile.mobile_enabled=1 的 kind，与 task_kinds 取交集
    """
    ds = data_source or _platform_ds()
    if mobile:
        admitted = _mobile_admitted_kinds(ds)
        task_kinds = (admitted if task_kinds is None
                      else admitted & set(task_kinds))
    where, params = _build_where(
        task_kind, status, work_area_id, wave_id, group_id, item_id, task_kinds)
    try:
        page = int(page)
        page_size = int(page_size)
    except (TypeError, ValueError):
        return {'success': False, 'message': 'page / page_size 必须为整数'}, 400
    if page <= 0 or page_size <= 0:
        return {'success': False, 'message': 'page / page_size 必须为正'}, 400
    page_size = min(page_size, 200)
    if sort not in _SORT_KEYS:
        sort = 'priority'   # 非法值回落，不返回 4xx（旧前端误传不应白屏）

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

    # 顺序不可调换：可见性 → scope(原始行) → 投影 → 排序 → 分页 → 聚合回填
    if not admin:
        rows = [r for r in rows
                if _visible(_visibility_task(r), actor=actor, role_apps=None,
                            actor_roles=None, data_source=ds)]
    rows = _apply_scope(rows, scope, actor, ds)
    facts = {r[0]: (r[19], r[20]) for r in rows}
    items: List[Dict[str, Any]] = [_row(r) for r in rows]
    items = _sort_items(items, sort)

    total = len(items)
    start = (page - 1) * page_size
    paged = _fill_confirmed(items[start:start + page_size], ds)
    _fill_item_facts(paged, facts, ds)
    return {'success': True, 'data': {'items': paged, 'total': total,
                                      'page': page, 'page_size': page_size}}, 200


@task_board_bp.route('/api/v1/task-board', methods=['GET'])
@task_board_bp.route('/api/v1/tasks/board', methods=['GET'])
@login_required
def task_board_route():
    spec = parse_query_spec(request.args, default_page_size=50)
    args = request.args
    scope = args.get('scope') or None
    if not scope and args.get('mine') in ('1', 'true', 'yes'):
        scope = 'mine'   # 兼容旧参数
    raw_kinds = args.get('task_kinds') or ''
    task_kinds = [k.strip() for k in raw_kinds.split(',') if k.strip()][:20] or None
    payload, code = task_board_list(
        user=get_current_user(),
        task_kind=args.get('task_kind') or None,
        task_kinds=task_kinds,
        mobile=args.get('mobile') in ('1', 'true', 'yes'),
        status=args.get('status') or None,
        work_area_id=args.get('work_area_id') or None,
        wave_id=args.get('wave_id') or None,
        group_id=args.get('group_id') or None,
        item_id=args.get('item_id') or None,
        scope=scope,
        sort=args.get('sort') or 'priority',
        page=spec.page,
        page_size=spec.page_size,
    )
    return json_response(payload, code)
