# -*- coding: utf-8 -*-
"""承运商回执动作 —— `shipment.record_carrier_advice`（P1-C / spec §6，D17 降级版）。

依据: docs/specs/spec-fulfillment-orchestration-p1-2026-12-12.md §6（D24）

口径:
  · 动作与回执时限的唯一声明源是 `meta/schemas/shipment.yaml` 的 `action_runtime:`
    （D24）；本模块只放 handler 实现，不复制动作清单。
  · 回执**只追加事实，不改单据列**：
      - `shipments` 是只读视图（`write_anchor: shipment_delivery`），shipped /
        delivered 下 `tracking_no` 被 field_policies 锁为 readonly；
      - `carrier_external_code` 属承运商主数据（`carrier_id` + `code_type` 维度），
        不是单据级运单号，写它会污染主数据。
    事实落 `change_events`（`object_type='shipment'`），编排进度按该事件派生
    `advice_received_at`（`fulfillment_orchestration_service._advice_received_at`）。
  · 幂等：同 `advice_no` 的重复回执回读既有事件并返回同一 `event_id`，不重复落库
    （不依赖 `change_events.idempotency_key` 迁移列，历史库/测试库同样成立）。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from meta.core.tenant_sql_guard import tenant_scoped_execute
from meta.services.fulfillment_action_registrations import (
    _actor,
    _err,
    _get_ds,
    _loads,
    _ok,
    _payload,
    _scoped_load_row,
    _shipment_id,
)

logger = logging.getLogger(__name__)

OBJECT_TYPE = "shipment"
#: 回执事件类型：编排进度 `advice_received_at` 的唯一来源（两侧常量须一致）
EVENT_TYPE = "shipment.carrier_advice_received"
#: 只有发运之后才有「承运商回执」语义（视图口径：shipped / delivered）
ADVICEABLE_STATUSES = ("shipped", "delivered")
#: 回执可携带的业务字段（仅写非空项）
ADVICE_FIELDS = (
    "advice_no",
    "tracking_no",
    "waybill_no",
    "carrier_name",
    "eta",
    "advised_at",
    "note",
)


def record_carrier_advice_handler(params: Dict[str, Any],
                                  context: Dict[str, Any] = None) -> Dict[str, Any]:
    """登记承运商回执（发运后事实；不改单据列，重复回执幂等）。"""
    ds = _get_ds()
    data = _payload(params or {}, context or {}, ds)
    shipment_id = _shipment_id(data, ds)
    if not shipment_id:
        return _err("承运商回执缺少 shipment_id / doc_ref")

    row = _scoped_load_row(
        ds,
        "SELECT id, status FROM shipments WHERE id = ?",
        (shipment_id,),
        table="shipments",
    )
    if row is None:
        return _err("交货单不存在: %s" % shipment_id)
    status = str(row[1] or "")
    if status not in ADVICEABLE_STATUSES:
        return _err("交货单状态 %s 不能登记承运商回执（仅 %s）"
                    % (status, "/".join(ADVICEABLE_STATUSES)))

    advice = {key: data.get(key) for key in ADVICE_FIELDS
              if data.get(key) not in (None, "")}
    if not advice:
        return _err("回执未携带任何字段（%s 至少一项）" % "/".join(ADVICE_FIELDS))
    advice["registered_by"] = _actor(context or {})

    advice_no = str(advice.get("advice_no") or "")
    if advice_no:
        existing = _existing_advice_event(ds, shipment_id, advice_no)
        if existing is not None:
            return _ok({"shipment_id": shipment_id, "status": status,
                        "event_id": existing, "idempotent": True},
                       "承运商回执已登记（幂等）")

    try:
        result = _publish_advice(ds, shipment_id, advice)
    except Exception as error:  # noqa: BLE001 —— 回执本身就是事件，失败不回滚为成功
        logger.exception("[fulfillment] shipment.record_carrier_advice 失败")
        return _err("承运商回执登记失败: %s" % error)
    if not result.success:
        return _err("承运商回执登记失败: %s"
                    % (result.message or "change_events 不可用"))
    return _ok({"shipment_id": shipment_id, "status": status,
                "event_id": result.event_id, "idempotent": False},
               result.message or "承运商回执已登记")


def _existing_advice_event(ds: Any, shipment_id: Any,
                           advice_no: str) -> Optional[int]:
    """回读同 `advice_no` 的回执事件 id（幂等判断的唯一依据）。"""
    try:
        rows = tenant_scoped_execute(
            ds,
            "SELECT id, new_values FROM change_events "
            "WHERE object_type = ? AND object_id = ? AND event_type = ? "
            "ORDER BY id DESC LIMIT 100",
            (OBJECT_TYPE, int(shipment_id), EVENT_TYPE)).fetchall()
    except Exception as error:  # noqa: BLE001 —— 表未就绪：交给发布路径报错
        logger.warning("[fulfillment] 回执幂等回读失败: %s", error)
        return None
    for row in rows:
        if str(_loads(row[1]).get("advice_no") or "") == advice_no:
            return row[0]
    return None


def _publish_advice(ds: Any, shipment_id: Any, advice: Dict[str, Any]):
    """发布回执事件（与 `ChangeEventEmitter` 同一发布入口，但失败不 fail-open）。"""
    from meta.core.hook_registry import get_hook

    notification = get_hook("change.notification_service")
    request = notification.ChangeEventRequest(
        object_type=OBJECT_TYPE,
        object_id=int(shipment_id),
        event_type=EVENT_TYPE,
        # 回执是「此前未知的事实」：old 全为 None；`publish_event` 仅在
        # old_data 与 new_data 同时存在时写 `new_values`，而幂等回读依赖该列。
        old_data={field: None for field in advice},
        new_data=dict(advice),
        changed_fields=list(advice),
        payload=dict(advice),
        force=True,
    )
    return notification.ChangeNotificationService(ds).publish_event(request)