# -*- coding: utf-8 -*-
"""[多产品平台] 跨应用事件：Outbox + Dispatcher（roadmap §6.14.2 / §6.14.4）

为什么不用 cdc_bus（§6.14.1）:
    `meta/core/cdc_bus.py` 是**纯内存** pub/sub（deque, maxlen=1000），进程重启即丢、
    订阅者异常不重试。它只能服务"页面实时刷新"这类**可丢失**场景；跨应用的**业务写**
    必须走 outbox —— 否则会出现"WMS 已出库、TMS 无运单"的永久不一致（R15）。

四个必需件（§6.14.2）：
    1. Outbox 表 —— 与业务写**同事务**落库（本模块 + `OutboxInterceptor`）
    2. Dispatcher —— 轮询 outbox → 投递 → 标记；重试上限后进**死信**（status='dead'）
    3. 幂等消费 —— `event_consumer.py`（at-least-once 投递 + 消费端去重）
    4. 事件契约 —— `app.yaml` 的 `events.publish/subscribe`，启动期校验（app_registry）

关键约束（§6.14.4）：
    ① outbox 表位于**发布方的应用库**，与业务写同库同事务（"事务不跨库"的正向应用）
    ② 投递语义是 at-least-once —— 消费端幂等是硬要求
    ③ 不做分布式事务：失败靠重试 + 死信 + 人工介入
    ④ 订阅了不存在的事件 → **启动时失败**（不是运行期静默无响应）
"""
from __future__ import annotations

import ast
import hashlib
import json
import logging
import operator
import os
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from meta.core.app_loader import EVENT_TRIGGERS
from meta.core.event_names import EventNameError, validate_event_name
from meta.core.tenant_sql_guard import apply_tenant_scope, has_tenant_column

logger = logging.getLogger(__name__)

OUTBOX_TABLE = "event_outbox"

STATUS_PENDING = "pending"
STATUS_DELIVERED = "delivered"
STATUS_DEAD = "dead"

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_POLL_INTERVAL = 1.0

#: 平台 action 常量 → 契约 trigger（§6.14.3）
ACTION_TO_TRIGGER = {
    "crud_create": "after_create",
    "crud_update": "after_update",
    "crud_delete": "after_delete",
}

OUTBOX_DDL = f"""
CREATE TABLE IF NOT EXISTS {OUTBOX_TABLE} (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id       TEXT    NOT NULL,
    event_name     TEXT    NOT NULL,
    source_app     TEXT    NOT NULL,
    entity         TEXT    NOT NULL,
    entity_id      INTEGER,
    payload        TEXT    NOT NULL DEFAULT '{{}}',
    status         TEXT    NOT NULL DEFAULT '{STATUS_PENDING}',
    attempts       INTEGER NOT NULL DEFAULT 0,
    last_error     TEXT    NOT NULL DEFAULT '',
    transaction_id TEXT    NOT NULL DEFAULT '',
    created_at     TEXT    NOT NULL,
    delivered_at   TEXT,
    dedupe_key     TEXT,
    next_retry_at  TEXT,
    dead_at        TEXT
)
"""

OUTBOX_INDEX_DDL = (
    f"CREATE INDEX IF NOT EXISTS idx_event_outbox_status "
    f"ON {OUTBOX_TABLE} (status, id)"
)

#: [M2-01 2026-11-16] 存量库列补齐（D-PC-11 / D-PC-12）；新库由 OUTBOX_DDL 直接建出
OUTBOX_EXTRA_COLUMNS = (
    ("dedupe_key", "TEXT"),
    ("next_retry_at", "TEXT"),
    ("dead_at", "TEXT"),
)

#: 业务幂等键唯一索引（D-PC-11）：仅对显式写入 dedupe_key 的新事件生效
OUTBOX_DEDUPE_INDEX_DDL = (
    f"CREATE UNIQUE INDEX IF NOT EXISTS ux_outbox_dedupe "
    f"ON {OUTBOX_TABLE} (dedupe_key) WHERE dedupe_key IS NOT NULL"
)

#: 待投递扫描索引（含退避时间）
OUTBOX_PENDING_INDEX_DDL = (
    f"CREATE INDEX IF NOT EXISTS ix_outbox_pending "
    f"ON {OUTBOX_TABLE} (status, next_retry_at)"
)

_PENDING_SQL = (
    f"SELECT id, event_id, event_name, source_app, entity, entity_id, payload, attempts "
    f"FROM {OUTBOX_TABLE} WHERE status = ? "
    f"AND (next_retry_at IS NULL OR CAST(next_retry_at AS TEXT) = '' OR next_retry_at <= ?) "
    f"ORDER BY id LIMIT ?"
)

#: 退避上限（秒）：next_retry_at = now + min(300, 2**attempts)
MAX_BACKOFF_SECONDS = 300
#: 退避开关（测试固定 0，见 meta/tests/shared/env_flags.py / spec §8 R8）
BACKOFF_ENABLED_ENV = "OUTBOX_RETRY_BACKOFF"
_DISABLED_VALUES = ("0", "off", "false", "no", "disabled")


class EventContractError(RuntimeError):
    """事件契约非法 / 缺失（启动期快速失败，§6.14.4 ④）。"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _as_utc(value: Optional[datetime]) -> datetime:
    """统一为 aware UTC（测试可注入固定 now，避免真实等待）。"""
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        return current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return _as_utc(value).isoformat(timespec="seconds")


def _backoff_enabled() -> bool:
    return os.environ.get(BACKOFF_ENABLED_ENV, "1").strip().lower() not in _DISABLED_VALUES


def build_dedupe_key(
    event_name: str, entity: str, entity_id: Any, state_fingerprint: Any
) -> str:
    """业务幂等键（D-PC-11）：hash(event_name, entity, entity_id, state_fingerprint)。

    仅显式传入 `enqueue_event(..., dedupe_key=...)` 的新事件写入该列；
    历史事件保持 NULL（唯一索引对 NULL 不生效，见 R7）。
    """
    raw = "|".join([
        str(event_name or ""),
        str(entity or ""),
        "" if entity_id is None else str(entity_id),
        "" if state_fingerprint is None else str(state_fingerprint),
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ─────────────────────────────────────────────────────────────────────────────
# 事件契约（app.yaml 的 events.publish / events.subscribe）
# ─────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class PublisherContract:
    """发布方声明：某应用的某 BO 在某触发点产生某事件。"""

    app_id: str
    name: str
    entity: str
    trigger: str
    condition: str = ""
    payload: Tuple[str, ...] = ()
    # [Spec 2026-10-29] 保留事件 bo.status_changed 比较的状态字段（启动期由
    # app_registry 解析后写入：契约声明 > 元模型唯一推导 > 回落 status）
    state_field: str = "status"


@dataclass(frozen=True)
class SubscriptionContract:
    """订阅方声明：某应用消费某事件，并按 idempotency_key 去重。"""

    consumer_app: str
    name: str
    source_app: str
    handler: str          # 相对应用目录的 handler 路径
    idempotency_key: str
    app_dir: str = ""     # 应用目录绝对路径（注册时由 app_registry 填入）


class EventContractRegistry:
    """进程级事件契约注册表。

    **幂等**：以 `(app_id, event_name)` 为键，重复注册只保留一份 —— 避免
    同一个进程内第二次 `create_app()` 把契约累加成两份（PoC 2 的拦截器
    重复注册教训，roadmap §10.12）。
    """

    def __init__(self) -> None:
        self._publishers: Dict[Tuple[str, str], PublisherContract] = {}
        self._subscribers: Dict[Tuple[str, str], SubscriptionContract] = {}

    # ---- 注册 ----

    def register_publish(self, app_id: str, decl: Any) -> None:
        self._publishers[(app_id, decl.name)] = PublisherContract(
            app_id=app_id,
            name=decl.name,
            entity=decl.entity,
            trigger=decl.trigger,
            condition=decl.condition,
            payload=tuple(decl.payload),
            state_field=getattr(decl, "state_field", "") or "status",
        )

    def register_subscribe(self, app_id: str, decl: Any, app_dir: str = "") -> None:
        self._subscribers[(app_id, decl.name)] = SubscriptionContract(
            consumer_app=app_id,
            name=decl.name,
            source_app=decl.source_app,
            handler=decl.handler,
            idempotency_key=decl.idempotency_key,
            app_dir=app_dir or "",
        )

    def reset(self) -> None:
        """清空契约（供测试与进程内重建使用）。"""
        self._publishers.clear()
        self._subscribers.clear()

    # ---- 查询 ----

    @property
    def is_empty(self) -> bool:
        return not self._publishers and not self._subscribers

    @property
    def publisher_app_ids(self) -> List[str]:
        return sorted({c.app_id for c in self._publishers.values()})

    @property
    def publishers(self) -> List[PublisherContract]:
        return list(self._publishers.values())

    @property
    def subscribers(self) -> List[SubscriptionContract]:
        return list(self._subscribers.values())

    def publishers_for(self, app_id: str, entity: str, trigger: str) -> List[PublisherContract]:
        return [
            c for c in self._publishers.values()
            if c.app_id == app_id and c.entity == entity and c.trigger == trigger
        ]

    def subscribers_for(self, event_name: str) -> List[SubscriptionContract]:
        return [c for c in self._subscribers.values() if c.name == event_name]

    # ---- 校验 ----

    def validate(self, enabled_app_ids: List[str]) -> None:
        """启动期契约校验（§6.14.4 ④）。

        Raises:
            EventContractError: 订阅方来源应用未启用 / 发布方不存在该事件 / 缺幂等键
        """
        enabled = list(enabled_app_ids)
        published = {(p.app_id, p.name) for p in self._publishers.values()}
        for sub in self._subscribers.values():
            if sub.consumer_app not in enabled:
                continue  # 未启用的应用不参与校验
            if not sub.idempotency_key:
                raise EventContractError(
                    f"app '{sub.consumer_app}' 订阅 '{sub.name}' 缺少 idempotency_key"
                    "（投递是 at-least-once，消费端幂等是硬要求）"
                )
            if sub.source_app not in enabled:
                raise EventContractError(
                    f"app '{sub.consumer_app}' 订阅 '{sub.name}' 的来源应用 "
                    f"'{sub.source_app}' 未被启用（ENABLED_APPS）"
                )
            if (sub.source_app, sub.name) not in published:
                raise EventContractError(
                    f"app '{sub.consumer_app}' 订阅了不存在的事件 '{sub.name}'"
                    f"（来源应用 '{sub.source_app}' 未声明 events.publish）"
                )


_default_registry: Optional[EventContractRegistry] = None
_registry_lock = threading.Lock()


def get_event_contract_registry() -> EventContractRegistry:
    global _default_registry
    if _default_registry is None:
        with _registry_lock:
            if _default_registry is None:
                _default_registry = EventContractRegistry()
    return _default_registry


# ─────────────────────────────────────────────────────────────────────────────
# condition 求值（仅字面比较，无 eval / 无函数调用）
# ─────────────────────────────────────────────────────────────────────────────

_CMP_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}


def evaluate_condition(expression: str, row: Dict[str, Any]) -> bool:
    """求值 `events.publish[].condition`（如 `status == 'shipped'`）。

    刻意用 ast 白名单而非 eval —— 契约来自应用包，属于外部输入（R4 同类风险）。
    不支持函数调用 / 下标 / 属性访问，仅：比较、and/or/not、字面量、字段名。
    """
    try:
        tree = ast.parse(expression, mode="eval").body
    except SyntaxError as e:
        raise EventContractError(f"condition 语法错误: {expression!r} ({e})") from e
    return bool(_eval_node(tree, row))


def _eval_node(node: ast.AST, row: Dict[str, Any]) -> Any:
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(_eval_node(v, row) for v in node.values)
        if isinstance(node.op, ast.Or):
            return any(_eval_node(v, row) for v in node.values)
        raise EventContractError(f"condition 不支持的布尔运算: {type(node.op).__name__}")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not _eval_node(node.operand, row)
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, row)
        for op, comparator in zip(node.ops, node.comparators):
            fn = _CMP_OPS.get(type(op))
            if fn is None:
                raise EventContractError(
                    f"condition 不支持的比较运算: {type(op).__name__}"
                )
            right = _eval_node(comparator, row)
            if not fn(left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.Name):
        return row.get(node.id)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.List):
        return [_eval_node(e, row) for e in node.elts]
    raise EventContractError(
        f"condition 含不支持的表达式: {type(node).__name__}（仅允许字段比较）"
    )


# ─────────────────────────────────────────────────────────────────────────────
# Outbox 表操作
# ─────────────────────────────────────────────────────────────────────────────

def resolve_event_data_source(app_id: str):
    """事件表所在的数据源 —— **必须与业务表同库**（§6.14.4 ①）。

    `APP_DB_ROUTING=0`（默认）→ 平台库（应用表也在平台库，语义一致）
    `APP_DB_ROUTING=1`        → 该应用自己的库
    """
    from meta.core.datasource import (
        get_platform_data_source, is_app_db_routing_enabled, open_app_data_source,
    )

    if not is_app_db_routing_enabled():
        return get_platform_data_source()

    from meta.core.app_registry import get_app_database_file
    return open_app_data_source(app_id, get_app_database_file(app_id))


def ensure_outbox_table(data_source) -> None:
    """建 outbox 表（启动期调用；表与业务表同库）。

    存量库缺 M2-01 新列时在此补齐（与 migration v230 同一份 DDL，双保险）；
    全部语句幂等。
    """
    data_source.execute(OUTBOX_DDL)
    columns = {
        row[1] for row in data_source.execute(
            f"PRAGMA table_info({OUTBOX_TABLE})").fetchall()
    }
    for column, column_type in OUTBOX_EXTRA_COLUMNS:
        if column not in columns:
            data_source.execute(
                f"ALTER TABLE {OUTBOX_TABLE} ADD COLUMN {column} {column_type}")
    data_source.execute(OUTBOX_INDEX_DDL)
    data_source.execute(OUTBOX_PENDING_INDEX_DDL)
    data_source.execute(OUTBOX_DEDUPE_INDEX_DDL)


def enqueue_event(
    data_source,
    contract: PublisherContract,
    entity_id: Optional[int],
    payload: Dict[str, Any],
    transaction_id: str = "",
    dedupe_key: Optional[str] = None,
) -> Optional[str]:
    """把事件写入 outbox —— 由调用方保证处于业务写所在事务中（**不自行提交**）。

    Args:
        data_source: 发布方的数据源（= 业务写所用实例，同事务）
        contract: 命中的发布契约
        entity_id: 业务对象 id
        payload: 契约声明字段的快照
        transaction_id: 业务事务 id，用于**同事务去重**（见下）
        dedupe_key: 业务幂等键（D-PC-11）；唯一冲突时幂等返回既有 event_id

    Returns:
        event_id；同事务内已存在同一 (event_name, entity_id) 或 dedupe_key
        已存在时返回既有 id / None（跳过）

    去重说明：拦截器是进程级注册，若同一进程内多次 `create_app()` 会让同一次
    写入触发多次入队。以 (event_name, entity_id, transaction_id) 做同事务去重，
    保证"一次业务写 = 一行事件"；dedupe_key 是跨事务的业务键，二者互补。
    """
    event_name = contract.name
    # [M1-02] 事件名格式校验：拼写/大小写/空格类错误在入队前即失败，
    # 避免坏事件名落库后静默无人订阅。存在性由启动期 EventContractRegistry 保证。
    try:
        validate_event_name(event_name)
    except EventNameError as exc:
        raise EventContractError(str(exc)) from exc
    # 同事务去重先行：同一 (event_name, entity_id, transaction_id) 视为同一业务写，
    # 返回 None 表示「本次未新增」；跨事务重复由 dedupe_key 幂等返回既有 event_id。
    if transaction_id and entity_id is not None:
        existing = data_source.execute(
            f"SELECT id FROM {OUTBOX_TABLE} WHERE event_name = ? AND entity_id = ? "
            f"AND transaction_id = ? LIMIT 1",
            (event_name, entity_id, transaction_id),
        ).fetchone()
        if existing:
            logger.debug(
                "[EventOutbox] 同事务已入队, 跳过: %s entity_id=%s txn=%s",
                event_name, entity_id, transaction_id,
            )
            return None
    if dedupe_key:
        existing = data_source.execute(
            f"SELECT event_id FROM {OUTBOX_TABLE} WHERE dedupe_key = ? LIMIT 1",
            (dedupe_key,),
        ).fetchone()
        if existing:
            logger.debug(
                "[EventOutbox] dedupe_key 已存在, 幂等返回: %s key=%s",
                existing[0], dedupe_key,
            )
            return existing[0]

    event_id = f"evt-{uuid.uuid4().hex[:16]}"
    # T2-09：统一事件信封映射进 payload（不改 event_outbox 老列）
    from meta.core.event_contract import attach_envelope
    occurred_at = _now_iso()
    try:
        from meta.services.trace_service import get_trace_id
        trace_id = get_trace_id() or ""
    except Exception:  # noqa: BLE001 - 无 Flask 上下文时留空
        trace_id = ""
    actor = str(
        (payload or {}).get("actor")
        or (payload or {}).get("updated_by")
        or "system")
    outbox_payload = attach_envelope(
        payload,
        event_name=event_name,
        occurred_at=occurred_at,
        actor=actor,
        subject_type=contract.entity,
        subject_id=entity_id if entity_id is not None else "",
        trace_id=trace_id,
        idempotency_key=dedupe_key or (
            f"{event_name}:{entity_id}:{transaction_id}" if transaction_id else ""),
    )
    try:
        data_source.execute(
            f"INSERT INTO {OUTBOX_TABLE} (event_id, event_name, source_app, entity, "
            f"entity_id, payload, status, attempts, transaction_id, created_at, "
            f"dedupe_key) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)",
            (
                event_id, event_name, contract.app_id, contract.entity, entity_id,
                json.dumps(outbox_payload, ensure_ascii=False, default=str),
                STATUS_PENDING, transaction_id or "", occurred_at, dedupe_key,
            ),
        )
    except Exception as exc:  # noqa: BLE001 - 唯一冲突 = 并发下已入队
        if dedupe_key and "unique" in str(exc).lower():
            existing = data_source.execute(
                f"SELECT event_id FROM {OUTBOX_TABLE} WHERE dedupe_key = ? LIMIT 1",
                (dedupe_key,),
            ).fetchone()
            if existing:
                return existing[0]
        raise
    logger.info(
        "[EventOutbox] 入队: %s.%s entity_id=%s event_id=%s",
        contract.app_id, event_name, entity_id, event_id,
    )
    return event_id


def emit_platform_event(
    conn,
    event_name: str,
    entity: str,
    entity_id: Optional[int],
    payload: Optional[Dict[str, Any]] = None,
    dedupe_suffix: Any = None,
) -> Optional[str]:
    """业务服务内发布平台事件（HCM 考勤 / 假勤 / 加班）。

    服务层只持有 `sqlite3.Connection`（事务由调用方控制），因此：
    · 以 `app_id='platform'` 入队，不依赖 app.yaml 契约；
    · 无 `event_outbox` 表（裁剪库 / 单测 fixture）时**短路返回 None**，不阻断业务写；
    · 不调用 `validate_event_payload` —— 考勤事件不在 HCM 下游最小字段契约内，
      事件名合法性已由 `enqueue_event` 内的 `validate_event_name` 保证。

    Args:
        dedupe_suffix: 业务幂等键后缀（如 daily_result 的 calc_version）；
            为空则不写 dedupe_key（允许同一业务对象多次发布）。

    Returns:
        event_id；未入队（无表 / dedupe 命中）时返回 None。
    """
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
            (OUTBOX_TABLE,),
        ).fetchone()
    except Exception:  # noqa: BLE001 - 非 sqlite 连接或无系统表 → 视为无 outbox
        return None
    if not has_table:
        return None

    data = dict(payload or {})
    contract = PublisherContract(
        app_id="platform",
        name=event_name,
        entity=entity,
        trigger="event",
        payload=tuple(data.keys()),
    )
    dedupe_key = (
        build_dedupe_key(event_name, entity, entity_id, dedupe_suffix)
        if dedupe_suffix is not None and dedupe_suffix != ""
        else None
    )
    return enqueue_event(
        conn, contract, entity_id=entity_id, payload=data,
        transaction_id="", dedupe_key=dedupe_key,
    )


def fetch_pending(
    data_source, limit: int = 100, now: Optional[datetime] = None
) -> List[Dict[str, Any]]:
    """取待投递事件（按入队顺序）；跳过未到退避时间的行。"""
    rows = data_source.execute(
        _PENDING_SQL, (STATUS_PENDING, _iso(now or datetime.now(timezone.utc)),
                       limit)
    ).fetchall()
    keys = ("id", "event_id", "event_name", "source_app", "entity", "entity_id",
            "payload", "attempts")
    return [dict(zip(keys, row)) for row in rows]


def _mark(data_source, row_id: int, **sets) -> None:
    if not sets:
        return
    assignments = ", ".join(f"{k} = ?" for k in sets)
    data_source.execute(
        f"UPDATE {OUTBOX_TABLE} SET {assignments} WHERE id = ?",
        (*sets.values(), row_id),
    )


def mark_delivered(data_source, row_id: int, now: Optional[datetime] = None) -> None:
    _mark(data_source, row_id, status=STATUS_DELIVERED,
          delivered_at=_iso(now or datetime.now(timezone.utc)),
          attempts=_next_attempts(data_source, row_id), next_retry_at=None)


def mark_failed(
    data_source,
    row_id: int,
    error: str,
    max_attempts: int,
    now: Optional[datetime] = None,
) -> str:
    """投递失败：未超上限 → 保持 pending 并设置退避时间；超上限 → 死信。

    退避（D-PC-12）：`next_retry_at = now + min(300, 2**attempts)`；
    超过 `max_attempts` → `status='dead'` + `dead_at`（可用 `replay_dead` 重放）。
    测试通过 `OUTBOX_RETRY_BACKOFF=0` 关闭退避（固定为立即重试）。
    """
    attempts = _next_attempts(data_source, row_id)
    current = _as_utc(now)
    if attempts >= max_attempts:
        _mark(data_source, row_id, status=STATUS_DEAD, attempts=attempts,
              last_error=str(error)[:500], dead_at=_iso(current),
              next_retry_at=None)
        return STATUS_DEAD
    next_retry_at = None
    if _backoff_enabled():
        delay = min(MAX_BACKOFF_SECONDS, 2 ** attempts)
        next_retry_at = _iso(current + timedelta(seconds=delay))
    _mark(data_source, row_id, status=STATUS_PENDING, attempts=attempts,
          last_error=str(error)[:500], next_retry_at=next_retry_at)
    return STATUS_PENDING


def replay_dead(data_source, row_id: int) -> bool:
    """重放死信：status 置回 pending、attempts 归零（D-PC-12）。

    Returns:
        True = 重放成功；False = 行不存在或不是 dead（调用方据此返回 409/404）
    """
    row = data_source.execute(
        f"SELECT status FROM {OUTBOX_TABLE} WHERE id = ?", (row_id,)
    ).fetchone()
    if not row or row[0] != STATUS_DEAD:
        return False
    _mark(data_source, row_id, status=STATUS_PENDING, attempts=0, last_error="",
          next_retry_at=None, dead_at=None, delivered_at=None)
    return True


def outbox_stats(data_source, now: Optional[datetime] = None) -> Dict[str, Any]:
    """积压可观测三项指标 + 24h 投递量（D-PC-12）。"""
    current = _as_utc(now)

    def _count(sql: str, params: tuple) -> int:
        row = data_source.execute(sql, params).fetchone()
        return int(row[0] or 0) if row else 0

    pending = _count(
        f"SELECT COUNT(*) FROM {OUTBOX_TABLE} WHERE status = ?", (STATUS_PENDING,)
    )
    dead = _count(
        f"SELECT COUNT(*) FROM {OUTBOX_TABLE} WHERE status = ?", (STATUS_DEAD,)
    )
    oldest_row = data_source.execute(
        f"SELECT MIN(created_at) FROM {OUTBOX_TABLE} WHERE status = ?",
        (STATUS_PENDING,),
    ).fetchone()
    cutoff = _iso(current - timedelta(hours=24))
    delivered_24h = _count(
        f"SELECT COUNT(*) FROM {OUTBOX_TABLE} WHERE status = ? "
        f"AND delivered_at IS NOT NULL AND delivered_at >= ?",
        (STATUS_DELIVERED, cutoff),
    )
    return {
        "pending": pending,
        "oldest_age_seconds": _age_seconds(oldest_row[0] if oldest_row else None,
                                           current),
        "dead": dead,
        "delivered_24h": delivered_24h,
    }


def _age_seconds(created_at: Any, now: datetime) -> int:
    if not created_at:
        return 0
    try:
        created = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
    except ValueError:
        return 0
    return max(0, int((_as_utc(now) - _as_utc(created)).total_seconds()))


def outbox_stats_all(registry: Optional[EventContractRegistry] = None,
                     now: Optional[datetime] = None) -> Dict[str, Any]:
    """聚合全部发布方库的 outbox 指标（APP_DB_ROUTING=1 时多库求和）。"""
    registry = registry or get_event_contract_registry()
    app_ids = registry.publisher_app_ids or [None]
    totals = {"pending": 0, "oldest_age_seconds": 0, "dead": 0,
              "delivered_24h": 0}
    for app_id in app_ids:
        try:
            if app_id:
                data_source = resolve_event_data_source(app_id)
            else:
                from meta.core.datasource import get_platform_data_source
                data_source = get_platform_data_source()
            stats = outbox_stats(data_source, now=now)
        except Exception as exc:  # noqa: BLE001 - 单库不可用不拖垮整体指标
            logger.warning("[EventOutbox] 统计 %s 失败: %s", app_id or "platform", exc)
            continue
        totals["pending"] += stats["pending"]
        totals["dead"] += stats["dead"]
        totals["delivered_24h"] += stats["delivered_24h"]
        totals["oldest_age_seconds"] = max(
            totals["oldest_age_seconds"], stats["oldest_age_seconds"]
        )
    return totals


def replay_dead_any(row_id: int,
                    registry: Optional[EventContractRegistry] = None) -> Optional[str]:
    """在全部发布方库中查找并重放死信；返回命中的 app_id（platform 表示平台库）。"""
    registry = registry or get_event_contract_registry()
    for app_id in (registry.publisher_app_ids or [None]):
        try:
            if app_id:
                data_source = resolve_event_data_source(app_id)
            else:
                from meta.core.datasource import get_platform_data_source
                data_source = get_platform_data_source()
            if replay_dead(data_source, row_id):
                return app_id or "platform"
        except Exception as exc:  # noqa: BLE001
            logger.warning("[EventOutbox] 重放 %s@%s 失败: %s", row_id, app_id, exc)
            continue
    return None


def _next_attempts(data_source, row_id: int) -> int:
    row = data_source.execute(
        f"SELECT attempts FROM {OUTBOX_TABLE} WHERE id = ?", (row_id,)
    ).fetchone()
    current = row[0] if row else 0
    return int(current or 0) + 1


def _parse_time_bound(value: Any, name: str) -> datetime:
    """解析 ISO 时间边界（支持 ``date`` 形式，按 UTC 零点处理）。"""
    if isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not text:
        raise ValueError("%s 不能为空" % name)
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("%s 不是合法 ISO 时间: %s" % (name, text))


def replay_dead_range(data_source, *, from_at: Any = None, to_at: Any = None,
                      limit: int = 100) -> List[int]:
    """按死信时间区间批量重放（D-PC-12），返回本次重放的行 id。

    口径：以 ``COALESCE(dead_at, created_at)`` 为区间依据，左闭右开
    ``[from_at, to_at)``；两端至少提供一个（单边过滤允许）。
    单次最多 ``limit`` 行；批量补跑时调用方循环调用直到返回空列表。
    """
    if from_at is None and to_at is None:
        raise ValueError("from_at / to_at 至少提供一个")
    conditions = ["status = ?"]
    params: List[Any] = [STATUS_DEAD]
    if from_at is not None:
        conditions.append("COALESCE(dead_at, created_at) >= ?")
        params.append(_iso(_parse_time_bound(from_at, "from_at")))
    if to_at is not None:
        conditions.append("COALESCE(dead_at, created_at) < ?")
        params.append(_iso(_parse_time_bound(to_at, "to_at")))
    # outbox 表按发布方库隔离：无 tenant_id 列时 apply_tenant_scope 原样返回，
    # 有列时自动补谓词（统一走租户分发器，避免静态口径漏检）。
    sql = f"SELECT id FROM {OUTBOX_TABLE} WHERE {' AND '.join(conditions)}"
    scoped_params = list(params)
    if has_tenant_column(data_source, OUTBOX_TABLE):
        sql, scoped_params = apply_tenant_scope(
            sql, params, OUTBOX_TABLE, data_source=data_source)
    rows = data_source.execute(
        sql + " ORDER BY id ASC LIMIT ?",
        (*scoped_params, max(int(limit), 1)),
    ).fetchall()
    replayed: List[int] = []
    for row in rows:
        row_id = int(row[0])
        if replay_dead(data_source, row_id):
            replayed.append(row_id)
    return replayed


def replay_dead_range_any(*, from_at: Any = None, to_at: Any = None,
                          limit: int = 100,
                          registry: Optional[EventContractRegistry] = None
                          ) -> List[Dict[str, Any]]:
    """在全部发布方库中按时间区间批量重放死信。

    Returns:
        ``[{'id': 行 id, 'source_app': 'platform' | app_id}, ...]``；
        单库不可用不拖垮其它库。
    """
    if from_at is None and to_at is None:
        raise ValueError("from_at / to_at 至少提供一个")
    # 先校验时间格式，避免被单库异常吞掉后静默返回空列表
    if from_at is not None:
        _parse_time_bound(from_at, "from_at")
    if to_at is not None:
        _parse_time_bound(to_at, "to_at")

    registry = registry or get_event_contract_registry()
    replayed: List[Dict[str, Any]] = []
    for app_id in (registry.publisher_app_ids or [None]):
        try:
            if app_id:
                data_source = resolve_event_data_source(app_id)
            else:
                from meta.core.datasource import get_platform_data_source
                data_source = get_platform_data_source()
            row_ids = replay_dead_range(
                data_source, from_at=from_at, to_at=to_at, limit=limit)
        except Exception as exc:  # noqa: BLE001 - 单库不可用不拖垮整体
            logger.warning(
                "[EventOutbox] 区间重放 @%s 失败: %s", app_id, exc)
            continue
        for row_id in row_ids:
            replayed.append({"id": row_id, "source_app": app_id or "platform"})
    return replayed


# ─────────────────────────────────────────────────────────────────────────────
# Dispatcher
# ─────────────────────────────────────────────────────────────────────────────

class EventDispatcher:
    """轮询 outbox → 投递给订阅方 → 标记（§6.14.2）。

    独立线程、不阻塞业务写（Phase 2 只需把**传输层**换成 Redis Stream/Kafka，
    outbox 与幂等消费框架可完整复用，§6.14.5）。
    """

    def __init__(self, contract_registry: Optional[EventContractRegistry] = None,
                 max_attempts: int = DEFAULT_MAX_ATTEMPTS,
                 poll_interval: float = DEFAULT_POLL_INTERVAL,
                 batch_size: int = 100):
        self.registry = contract_registry or get_event_contract_registry()
        self.max_attempts = max_attempts
        self.poll_interval = poll_interval
        self.batch_size = batch_size
        # 非重入锁：同一时刻只允许一次投递（避免多线程并发搬运同一批事件）
        self._lock = threading.Lock()
        self._handler_cache: Dict[str, Any] = {}
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ---- 投递 ----

    def dispatch_once(self) -> Dict[str, int]:
        """扫描一轮并投递。返回统计（供测试与运维观测）。"""
        stats = {"scanned": 0, "delivered": 0, "deferred": 0, "dead": 0}
        if self.registry.is_empty:
            return stats

        with self._lock:
            for app_id in self.registry.publisher_app_ids:
                try:
                    data_source = resolve_event_data_source(app_id)
                    pending = fetch_pending(data_source, self.batch_size)
                except Exception as e:  # noqa: BLE001 - 单库异常不拖垮其他库
                    logger.warning(
                        "[EventDispatcher] 读取 %s 的 outbox 失败: %s", app_id, e
                    )
                    continue

                stats["scanned"] += len(pending)
                for row in pending:
                    outcome = self._deliver(data_source, row)
                    stats[outcome] = stats.get(outcome, 0) + 1
        return stats

    def _deliver(self, publisher_ds, row: Dict[str, Any]) -> str:
        """投递给该事件的全部订阅方。全部成功才算 delivered。"""
        from meta.core.event_consumer import consume_event

        event_name = row["event_name"]
        subscribers = self.registry.subscribers_for(event_name)
        if not subscribers:
            # 启动期 validate() 已拦住这种配置；运行期兜底进死信而非无限重试
            mark_failed(
                publisher_ds, row["id"],
                f"无订阅方（契约缺失）: {event_name}", self.max_attempts,
            )
            logger.error("[EventDispatcher] 事件无订阅方 → 死信: %s", event_name)
            return "dead"

        try:
            payload = json.loads(row["payload"] or "{}")
        except json.JSONDecodeError as e:
            mark_failed(publisher_ds, row["id"], f"payload 非法 JSON: {e}", self.max_attempts)
            return "dead"

        errors: List[str] = []
        for sub in subscribers:
            try:
                handler = self._load_handler(sub)
                consume_event(
                    resolve_event_data_source(sub.consumer_app),
                    consumer_app=sub.consumer_app,
                    event_name=event_name,
                    idempotency_key=str(payload.get(sub.idempotency_key, "")),
                    payload=payload,
                    event_id=row["event_id"],
                    handler=handler,
                )
            except Exception as e:  # noqa: BLE001 - 投递失败靠重试+死信, 不吞不重试在此处
                logger.warning(
                    "[EventDispatcher] 投递失败 %s → %s: %s",
                    event_name, sub.consumer_app, e,
                )
                errors.append(f"{sub.consumer_app}: {e}")

        if errors:
            status = mark_failed(publisher_ds, row["id"], "; ".join(errors),
                                 self.max_attempts)
            if status == STATUS_DEAD:
                logger.error(
                    "[EventDispatcher] 事件进入死信: %s event_id=%s 错误=%s",
                    event_name, row["event_id"], "; ".join(errors),
                )
            return "dead" if status == STATUS_DEAD else "deferred"

        mark_delivered(publisher_ds, row["id"])
        logger.info(
            "[EventDispatcher] 投递成功: %s event_id=%s → %s",
            event_name, row["event_id"], [s.consumer_app for s in subscribers],
        )
        return "delivered"

    def _load_handler(self, sub: SubscriptionContract):
        """按订阅方应用目录加载 handler，返回 `handle(data_source, payload)`。"""
        cached = self._handler_cache.get(sub.consumer_app + ":" + sub.name)
        if cached is not None:
            return cached

        from meta.core.app_registry import load_app_module

        module = load_app_module(
            Path(sub.app_dir) / sub.handler,
            f"app_event_handler_{sub.consumer_app}_{sub.name}",
        )
        handler = getattr(module, "handle", None)
        if not callable(handler):
            raise EventContractError(
                f"app '{sub.consumer_app}' 的 handler '{sub.handler}' "
                f"未定义 handle(data_source, payload)"
            )
        self._handler_cache[sub.consumer_app + ":" + sub.name] = handler
        return handler

    def clear_handler_cache(self) -> None:
        self._handler_cache.clear()

    # ---- 后台线程 ----

    def start(self) -> bool:
        """启动后台投递线程（幂等：已在运行则返回 False）。"""
        if self._thread is not None and self._thread.is_alive():
            return False
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop, name="event-dispatcher", daemon=True
        )
        self._thread.start()
        logger.info(
            "[EventDispatcher] 已启动 (interval=%ss, publishers=%s)",
            self.poll_interval, self.registry.publisher_app_ids,
        )
        return True

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.dispatch_once()
            except Exception:  # noqa: BLE001 - 后台线程绝不因单轮异常退出
                logger.exception("[EventDispatcher] dispatch_once 异常")
            self._stop_event.wait(self.poll_interval)


_default_dispatcher: Optional[EventDispatcher] = None


def start_event_dispatcher() -> Optional[EventDispatcher]:
    """启动全局 Dispatcher。契约注册表为空（无应用声明 events）时不启动 → legacy 零变化。"""
    global _default_dispatcher
    registry = get_event_contract_registry()
    if registry.is_empty:
        logger.debug("[EventDispatcher] 无事件契约 → 不启动")
        return None
    if _default_dispatcher is None:
        _default_dispatcher = EventDispatcher(registry)
    _default_dispatcher.start()
    return _default_dispatcher


def stop_event_dispatcher() -> None:
    global _default_dispatcher
    if _default_dispatcher is not None:
        _default_dispatcher.stop()


def get_event_dispatcher() -> Optional[EventDispatcher]:
    return _default_dispatcher