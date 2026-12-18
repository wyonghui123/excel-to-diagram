# -*- coding: utf-8 -*-
"""[T13a 2026-11-19] 在途超期扫描（只读派生 + outbox 事件）

依据: docs/specs/spec-unified-delivery-2026-11-18.md §34.3 T13a

职责:
  · `scan_overdue`：找出「已发运、未到达、未终态」且超过类型配置
    `transit_overdue_days` 的交付单，返回分级清单（**只读，不改状态**）；
  · `enqueue_overdue`：把超期项写入 event_outbox（同事务、按
    (`delivery_id`, `level`) 幂等），供告警 / 看板消费。

边界:
  · 状态保持单调：超期只是时间事实，不推进 / 不回退 `deliveries.status`；
  · `transit_mode=none` 的单据不参与（未登记在途）；
  · 不涉及库存事务——`inventory` 段的真实过账属 T13b。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from meta.core.delivery.lifecycle import DeliveryStateError, load_type_config
from meta.core.event_outbox import (
    OUTBOX_TABLE,
    PublisherContract,
    build_dedupe_key,
    enqueue_event,
    ensure_outbox_table,
)
from meta.core.coercion import as_int
from meta.core.tenant_sql_guard import tenant_scoped_execute

logger = logging.getLogger(__name__)

TRANSIT_OVERDUE_EVENT = "delivery.transit_overdue"

#: [T13b] 日结不平（transit 段余额 ≠ 在途派生量）
TRANSIT_MISMATCH_EVENT = "delivery.transit_mismatch"

#: [T13b] 在途段残留：过账时在途库位仍有该单物料 → 拒绝推进
DLV_TRANSIT_RESIDUAL = "DLV_TRANSIT_RESIDUAL"

#: 余额表（inventory 模式物理承载）
_BALANCE_TABLE = "inventory_balances"

#: 手工事件契约（平台发布，entity=deliveries，无 app.yaml 声明期触发器）
CONTRACT = PublisherContract(
    app_id="platform",
    name=TRANSIT_OVERDUE_EVENT,
    entity="deliveries",
    trigger="manual",
    payload=("delivery_id", "delivery_no", "doc_type", "direction",
             "transit_mode", "transit_segment", "shipped_at",
             "overdue_days", "level"),
)

#: 日结不平方事件契约（按 组织+在途库位+物料 聚合）
MISMATCH_CONTRACT = PublisherContract(
    app_id="platform",
    name=TRANSIT_MISMATCH_EVENT,
    entity="inventory_balances",
    trigger="manual",
    payload=("org_id", "transit_location_id", "item_id", "derived_qty",
             "actual_qty", "delta", "delivery_count", "reconcile_date"),
)

#: 参与超期判定的模式（none 不登记在途）
_SCANNED_MODES = ("memo", "inventory")


def _as_utc(value: Optional[datetime]) -> datetime:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        return current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _parse(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return _as_utc(value)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return _as_utc(datetime.fromisoformat(text.replace("Z", "+00:00")))
    except ValueError:
        logger.warning('[delivery][transit] 无法解析时间 %r', value)
        return None


def _int(value: Any) -> int:
    return as_int(value, default=0)


def scan_overdue(ds: Any, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """扫描在途超期单，返回 `[{delivery_id, overdue_days, level, ...}]`。

    超期天数 = (now - shipped_at).days - transit_overdue_days；
    `level`：超期 1 个阈值内为 `warning`，达到/超过 1 个阈值周期为 `critical`。

    [租户边界] 本函数是平台级定时作业（`delivery_transit_reconcile_service`）
    的跨租户扫描入口，按「全库未清单据」读取，不追加租户谓词（见
    `test_tenant_paths_all.py` ALLOWLIST 的 deliveries/hu_exceptions 条目）。
    """
    current = _as_utc(now)
    try:
        rows = ds.query(
            "SELECT * FROM deliveries WHERE arrived_at IS NULL "
            "AND shipped_at IS NOT NULL "
            "AND (reversed_at IS NULL OR CAST(reversed_at AS TEXT) = '') "
            "AND (cancelled_at IS NULL OR CAST(cancelled_at AS TEXT) = '')")
    except Exception as exc:  # noqa: BLE001 - 旧库 / 夹具缺表
        logger.warning('[delivery][transit] 读取 deliveries 失败: %s', exc)
        return []

    items: List[Dict[str, Any]] = []
    for row in rows:
        mode = str(row.get("transit_mode") or "").strip().lower()
        if mode not in _SCANNED_MODES:
            continue
        try:
            cfg = load_type_config(
                ds, row.get("document_type_id"), row.get("doc_type"),
                row.get("direction"))
        except DeliveryStateError as error:
            logger.warning('[delivery][transit] 配置非法跳过 id=%s: %s',
                           row.get("id"), error)
            continue

        threshold = _int(cfg.transit_overdue_days)
        if threshold <= 0:
            continue
        shipped = _parse(row.get("shipped_at"))
        if shipped is None:
            continue

        overdue_days = (current - shipped).days - threshold
        if overdue_days < 0:
            continue

        segment = (row.get("direction") or "internal")
        items.append({
            "delivery_id": row.get("id"),
            "delivery_no": row.get("delivery_no"),
            "doc_type": row.get("doc_type"),
            "direction": row.get("direction"),
            "transit_mode": mode,
            "transit_segment": segment,
            "shipped_at": row.get("shipped_at"),
            "overdue_days": overdue_days,
            "level": "critical" if overdue_days >= threshold else "warning",
        })
    return items


def transit_balance(ds: Any, org_id: Any, location_id: Any,
                    item_id: Any = None) -> Dict[int, float]:
    """在途库位余额（按物料聚合）；表缺失时返回空字典。

    [租户边界] `org_id` / `location_id` 为全局唯一主键，调用方（过账断言
    与平台级日结对账）都以它们定位；日结对账需跨租户汇总，故不在此加
    租户谓词（`inventory_balances` 的 `%s` 表名在静态护栏盲区外，已人工确认）。
    """
    if not org_id or not location_id:
        return {}
    sql = ('SELECT item_id, COALESCE(SUM(qty_on_hand), 0) AS qty '
           'FROM %s WHERE org_id = ? AND location_id = ? '
           '/* tenant_id: 平台级日结对账跨租户按 org/location 定位 */'
           % _BALANCE_TABLE)
    params: List[Any] = [org_id, location_id]
    if item_id is not None:
        sql += ' AND item_id = ?'
        params.append(item_id)
    sql += ' GROUP BY item_id'
    try:
        rows = ds.query(sql, params)
    except Exception as exc:  # noqa: BLE001 - 旧库 / 夹具缺表
        logger.warning('[delivery][transit] 读取 %s 失败: %s', _BALANCE_TABLE, exc)
        return {}
    return {int(row.get('item_id') or 0): float(row.get('qty') or 0)
            for row in rows}


def assert_cleared(ds: Any, *, org_id: Any, location_id: Any,
                   item_ids: Optional[List[Any]] = None,
                   tolerance: float = 1e-9) -> None:
    """断言在途段已清零（§34.3 T13b「posted 前校验」）。

    Raises:
        DeliveryStateError: 存在残留（`DLV_TRANSIT_RESIDUAL`）
    """
    balances = transit_balance(ds, org_id, location_id)
    if item_ids is not None:
        allowed = {int(item) for item in item_ids if item is not None}
        balances = {key: value for key, value in balances.items() if key in allowed}
    residual = {key: value for key, value in balances.items()
                if abs(value) > tolerance}
    if residual:
        raise DeliveryStateError(
            DLV_TRANSIT_RESIDUAL,
            '在途库位仍有残留，禁止推进过账: %s' % residual)


def _deferred_ship_confirm_filter(ds: Any) -> str:
    """B6 延迟过账期间（hu_exceptions stage='ship_confirm' 未清）的单据

    发货事实已成立但库存尚未出库，此时在途余额为 0、派生量 > 0，
    对账会整片误报。本条件把这些单据排除在派生量之外。
    表/列不存在（B6 未上线或旧库）时返回空串，保持原行为。
    """
    try:
        rows = ds.query("PRAGMA table_info(hu_exceptions)", []) or []
    except Exception:  # noqa: BLE001
        return ''
    names = set()
    for row in rows:
        if isinstance(row, dict):
            name = row.get('name')
        else:
            try:
                name = row[1]
            except (TypeError, IndexError):
                name = None
        if name:
            names.add(str(name))
    if not {'stage', 'status', 'doc_type', 'doc_id'}.issubset(names):
        return ''
    return (
        " AND NOT EXISTS ("
        "SELECT 1 FROM hu_exceptions he "
        "WHERE he.doc_id = d.id "
        "AND he.doc_type IN ('shipment', 'delivery') "
        "AND he.stage = 'ship_confirm' "
        "AND he.status NOT IN ('resolved', 'closed', 'cancelled'))")


def reconcile(ds: Any, limit: int = 500,
              reconcile_date: Optional[str] = None) -> List[Dict[str, Any]]:
    """日结校验：`in_transit_qty` 派生值 vs 在途库位实际余额。

    **按 (org, transit 库位, 物料) 聚合后再比较**：同一物料可能同时有多张
    在途单，逐单比较会把其他单的数量误判成差异。
    延迟过账（B6 ship_confirm 未清）的单据不参与派生量，避免整片误报。

    只读；返回差异清单（`delta <> 0`）。告警日志由本函数写，
    事件由 `enqueue_mismatch` 入 outbox（调用方负责事务边界）。

    [租户边界] 平台级日结作业的跨租户对账入口，按全库聚合，不加租户谓词
    （JOIN 的 deliveries / delivery_lines 见 ALLOWLIST 说明）。
    """
    day = reconcile_date or datetime.now(timezone.utc).strftime('%Y-%m-%d')
    sql = (
        "SELECT d.org_id, d.transit_location_id, l.item_id AS item_id, "
        "       COUNT(DISTINCT d.id) AS delivery_count, "
        "       COALESCE(SUM(l.planned_qty), 0) AS derived_qty "
        "FROM deliveries d JOIN delivery_lines l ON l.delivery_id = d.id "
        "/* tenant_id: 平台级日结对账跨租户聚合 */ "
        "WHERE d.transit_mode = 'inventory' AND d.shipped_at IS NOT NULL "
        "AND d.arrived_at IS NULL "
        "AND (d.cancelled_at IS NULL OR CAST(d.cancelled_at AS TEXT) = '') "
        "AND (d.reversed_at IS NULL OR CAST(d.reversed_at AS TEXT) = '') "
        "AND (l.status IS NULL OR l.status <> 'cancelled')"
        + _deferred_ship_confirm_filter(ds) +
        " GROUP BY d.org_id, d.transit_location_id, l.item_id "
        "LIMIT ?")
    try:
        rows = ds.query(sql, [limit])
    except Exception as exc:  # noqa: BLE001
        logger.warning('[delivery][transit] 对账查询失败: %s', exc)
        return []

    items: List[Dict[str, Any]] = []
    for row in rows:
        org_id = row.get('org_id')
        location_id = row.get('transit_location_id')
        if not org_id or not location_id:
            continue
        item_id = int(row.get('item_id') or 0)
        derived = float(row.get('derived_qty') or 0)
        actual = transit_balance(ds, org_id, location_id, item_id).get(item_id, 0.0)
        delta = derived - actual
        if abs(delta) <= 1e-9:
            continue
        logger.warning(
            '[delivery][transit] 在途日结不平 org=%s location=%s item=%s '
            'derived=%s actual=%s delta=%s',
            org_id, location_id, item_id, derived, actual, delta)
        items.append({
            'org_id': org_id,
            'transit_location_id': location_id,
            'item_id': item_id,
            'delivery_count': int(row.get('delivery_count') or 0),
            'derived_qty': derived,
            'actual_qty': actual,
            'delta': delta,
            'reconcile_date': day,
        })
    return items


def _enqueue_unique(ds: Any, contract: PublisherContract,
                    entity_id: Any, payload: Dict[str, Any],
                    dedupe_key: str, transaction_id: str = "") -> bool:
    """dedupe_key 已存在则跳过，返回「本次是否新增」。

    `enqueue_event` 幂等命中时会返回既有 event_id（真值），不能直接用于计数；
    先查一次幂等键，保证返回值与 outbox 新增行数一致。
    """
    existing = tenant_scoped_execute(
        ds, f"SELECT 1 FROM {OUTBOX_TABLE} WHERE dedupe_key = ? LIMIT 1",
        (dedupe_key,)).fetchone()
    if existing:
        return False
    enqueue_event(ds, contract, entity_id, payload,
                  transaction_id, dedupe_key=dedupe_key)
    return True


def enqueue_mismatch(ds: Any, items: List[Dict[str, Any]]) -> int:
    """把日结不平方写入 outbox；返回实际新增条数（同日同键幂等）。

    调用方负责事务边界：本函数**不提交**。
    """
    if not items:
        return 0
    ensure_outbox_table(ds)
    queued = 0
    for item in items:
        payload = {name: item.get(name) for name in MISMATCH_CONTRACT.payload}
        payload['schema_version'] = 1
        entity_id = '%s:%s:%s' % (
            item.get('org_id'), item.get('transit_location_id'),
            item.get('item_id'))
        dedupe_key = build_dedupe_key(
            TRANSIT_MISMATCH_EVENT, MISMATCH_CONTRACT.entity, entity_id,
            item.get('reconcile_date'))
        if _enqueue_unique(ds, MISMATCH_CONTRACT, None, payload, dedupe_key):
            queued += 1
    return queued


def enqueue_overdue(ds: Any, items: List[Dict[str, Any]],
                    transaction_id: str = "") -> int:
    """把超期项写入 outbox；返回实际新增条数（重复项被幂等索引吸收）。

    调用方负责事务边界：本函数**不提交**。
    """
    if not items:
        return 0
    ensure_outbox_table(ds)
    queued = 0
    for item in items:
        payload: Dict[str, Any] = {
            name: item.get(name) for name in CONTRACT.payload}
        payload["schema_version"] = 1
        dedupe_key = build_dedupe_key(
            TRANSIT_OVERDUE_EVENT, "deliveries",
            item.get("delivery_id"), item.get("level"))
        if _enqueue_unique(ds, CONTRACT, item.get("delivery_id"), payload,
                           dedupe_key, transaction_id):
            queued += 1
    return queued
