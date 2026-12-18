# -*- coding: utf-8 -*-
"""[D3 2026-10-03] bo.status_changed 反向事件 —— 单据状态变更 → 跨应用握手通道

职责（§9.7 规范 4 / §12.1 D3）:
- 把「单据状态发生了变化（from→to）」这一语义做成**可复用的原子能力**：
  写前 old_data 与写后行比较 → 变化即经 D1 outbox **同事务**入队
  （`event_outbox.enqueue_event`），跨应用投递、消费端幂等。
- 覆盖 spec 明写的两种路径：任务驱动（B3 生效翻转）与**绕过任务的直接改单 / 导入**
  —— 因为钩子挂在 BO 写入链上，而非任务链上。

保留事件名:
- `BO_STATUS_CHANGED` 是**平台保留名**，由 `BoStatusInterceptor` 专属处理
  （`condition` 只能判写后行字段，表达不了 from→to）。`OutboxInterceptor`
  对该名让位，避免同一写双入队。

分层纪律:
- **不发明第二套通道**：复用 `event_outbox`（outbox + Dispatcher + 契约注册表）。
- **不发明状态**：本模块只**读取** status 字段做比较，不写任何表（入队由 outbox 负责）。
- 对账兜底（§9.7 规范 5）已由 B3 的 `decision_effect.reconcile_effects()` 落地，
  **不在本模块**。

对应方案:
  docs/superpowers/specs/2026-09-07-task-model-design.md §9.7 规范 4 / §12.1 D3
  先例: meta/core/interceptors/outbox_interceptor.py（写后入队）
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, Optional, Tuple

from meta.core.event_outbox import (
    PublisherContract, build_dedupe_key, enqueue_event,
)

logger = logging.getLogger(__name__)

#: 平台保留事件名（§9.7 规范 4；由 BoStatusInterceptor 专属处理）
BO_STATUS_CHANGED = "bo.status_changed"

#: 约定：BO 的状态列名为 `status`（与 meta/tests/fixtures/apps/warehouse/app.yaml 的
#: `condition: "status == 'shipped'"` 同一约定）
STATUS_FIELD = "status"

FROM_FIELD = "from_status"
TO_FIELD = "to_status"
KEY_FIELD = "event_key"
#: [Spec 2026-10-29] 载荷中说明「比较的是哪个状态字段」，供订阅方区分多状态维度
FIELD_KEY = "state_field"

_TRUTHY = frozenset({"1", "true", "yes", "y", "on", "t"})


def normalize_state_value(value: Any, boolean_field: bool = False) -> Optional[str]:
    """把状态值归一为可断言的稳定文本（fail-closed：None 原样返回 None）。

    [Spec 2026-10-29] SQLite 无 BOOLEAN 类型，同一布尔字段在不同数据源可能读成
    `True/False`、`1/0` 或 `"1"/"true"`。事件契约不允许出现两态，故按目标字段
    类型归一：布尔 → `"true"/"false"`；其余 → 原样 `str()`（枚举/码值不翻译）。
    """
    if value is None:
        return None
    if boolean_field:
        if isinstance(value, str):
            return "true" if value.strip().lower() in _TRUTHY else "false"
        return "true" if bool(value) else "false"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def detect_status_change(
    old_row: Optional[Dict[str, Any]],
    new_row: Optional[Dict[str, Any]],
    field: str = STATUS_FIELD,
    boolean_field: bool = False,
) -> Optional[Tuple[str, str]]:
    """比较写前 / 写后的 `field`；变化返回 `(from, to)`，否则 None（fail-closed）。

    任一侧缺失（None / 无该字段）都不发事件 —— 宁可漏发，不可乱发。
    `field` 由契约解析（见 spec 2026-10-29）；默认 `status` 仅为兼容缺省。
    """
    old = normalize_state_value((old_row or {}).get(field), boolean_field)
    new = normalize_state_value((new_row or {}).get(field), boolean_field)
    if old is None or new is None:
        return None
    if old == new:
        return None
    return old, new


def build_status_payload(
    row: Optional[Dict[str, Any]],
    from_status: str,
    to_status: str,
    payload_fields: Iterable[str],
    event_key: str,
    state_field: str = STATUS_FIELD,
) -> Dict[str, Any]:
    """构造事件载荷：契约声明字段（只带必要字段）+ from/to + event_key + state_field。"""
    payload = {name: (row or {}).get(name) for name in payload_fields}
    payload[FROM_FIELD] = from_status
    payload[TO_FIELD] = to_status
    payload[KEY_FIELD] = event_key
    payload[FIELD_KEY] = state_field
    return payload


def enqueue_bo_status_changed(
    data_source,
    contract: PublisherContract,
    *,
    entity_id: Any,
    row: Optional[Dict[str, Any]],
    from_status: str,
    to_status: str,
    transaction_id: str = "",
    state_field: str = STATUS_FIELD,
) -> Optional[str]:
    """把一次状态变更写入 outbox（**同事务**；不自行提交）。

    幂等键口径（D4 最小要件）: `"{entity}:{entity_id}:{from}->{to}"`，
    随载荷 `event_key` 下发，供订阅方在 `app.yaml` 的 `idempotency_key` 引用。

    Returns:
        event_id；同 (event_name, entity_id, transaction_id) 重复时为 None
    """
    event_key = f"{contract.entity}:{entity_id}:{from_status}->{to_status}"
    payload = build_status_payload(
        row, from_status, to_status, contract.payload, event_key, state_field)
    # [M2-01 2026-11-16] 业务幂等键（D-PC-11）：状态指纹 = from->to，
    # 跨事务重复投递同一状态变更时由 outbox 唯一索引幂等吸收。
    dedupe_key = build_dedupe_key(
        contract.name, contract.entity, entity_id, f"{from_status}->{to_status}")
    return enqueue_event(
        data_source, contract, entity_id, payload, transaction_id,
        dedupe_key=dedupe_key)


def _contract_registry():
    """契约注册表读取点（独立可替换，便于测试隔离全局 monkeypatch）。"""
    from meta.core.event_outbox import get_event_contract_registry

    return get_event_contract_registry()


def _app_id_for(object_type: str) -> str:
    """BO → 应用 id 的映射读取点（独立可替换，同 `_contract_registry`）。"""
    from meta.core.app_registry import get_app_id_for_bo

    return get_app_id_for_bo(object_type)


def emit_transition_event(
    data_source,
    object_type: str,
    table_name: str,
    entity_id: Any,
    from_status: Any,
    to_status: Any,
    trigger: str = "after_update",
) -> list:
    """[P3-3] 状态迁移的统一投递入口（供 TransitionService 调用）。

    与 `BoStatusInterceptor` 同一契约口径（`events.publish: bo.status_changed`），
    区别只在于领域动作不经过 Kernel 的 ActionContext，因此在迁移落库后按
    `object_type` 直接查契约、读后置行、同事务入队。

    无契约时**零查询直接返回**（legacy 行为不变）；行不可读时仍按
    `enqueue_bo_status_changed` 的既有口径入队（payload 只带 from/to）。
    """
    from meta.core.table_name_validator import validate_table_name

    registry = _contract_registry()
    if registry.is_empty:
        return []
    app_id = _app_id_for(object_type)
    if not app_id:
        return []
    contracts = list(registry.publishers_for(app_id, object_type, trigger))
    if not contracts:
        return []

    from meta.core.event_outbox import (
        build_dedupe_key, enqueue_event, evaluate_condition)

    row = _load_row(data_source, validate_table_name(table_name), entity_id)
    fingerprint = '{0}->{1}'.format(from_status, to_status)
    results = []
    for contract in contracts:
        if contract.name == BO_STATUS_CHANGED:
            results.append(enqueue_bo_status_changed(
                data_source, contract, entity_id=entity_id, row=row,
                from_status=str(from_status), to_status=str(to_status),
                state_field=contract.state_field or STATUS_FIELD))
            continue
        # 自定义事件：需要写后行求值条件 / 绑定 payload；行不可读则跳过。
        if row is None:
            continue
        if contract.condition:
            try:
                if not evaluate_condition(contract.condition, row):
                    continue
            except Exception as exc:  # noqa: BLE001 - 契约条件异常不阻断迁移
                logger.warning("[BoStatusEvent] 条件求值失败 %s: %s",
                               contract.name, exc)
                continue
        payload = {field: row.get(field) for field in contract.payload}
        results.append(enqueue_event(
            data_source, contract, entity_id, payload,
            dedupe_key=build_dedupe_key(contract.name, contract.entity,
                                        entity_id, fingerprint)))
    return results


def _load_row(data_source, table: str, entity_id: Any) -> Optional[Dict[str, Any]]:
    """读**写后**行（同一事务内可见）；失败返回 None（绑定方只带 from/to）。"""
    try:
        cursor = data_source.execute(
            "SELECT * FROM {0} WHERE id = ?".format(table), [entity_id])
        row = cursor.fetchone()
        if not row:
            return None
        if isinstance(row, dict):
            return dict(row)
        columns = [desc[0] for desc in (cursor.description or [])]
        return dict(zip(columns, row))
    except Exception as exc:  # noqa: BLE001 - 行不可读不阻断迁移
        logger.warning("[BoStatusEvent] 读后置行失败 %s id=%s: %s",
                       table, entity_id, exc)
        return None