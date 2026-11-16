# -*- coding: utf-8 -*-
"""[M2-02 2026-11-16] 通知模板服务（D-PC-04 / spec §6.5.8）

职责:
    通知与事件分层——域只发事件，通知服务消费事件并按模板渲染标题/正文。
    模板独立成表 `notification_templates`，避免标题/正文继续散落在各域代码里。

契约:
    - 模板按 `event_name` 唯一（如 `approval.pending`）。
    - `{var}` 占位符：有值即替换；缺变量**保留占位符**并记入 `missing`
      （便于发现上游漏传，而不是渲染出空串）。
    - 模板声明支持渠道 `channels`；订阅渠道不在其中时投递端记 `skipped`
      （不是失败重试，避免永远投不出去的死循环）。

分层纪律:
    - 本模块不创建任何通知/投递记录，只负责"模板 → 渲染结果"。
    - 不新增第二套事件名真源：模板键即平台事件名（见 `meta/core/event_names.py`）。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

TABLE = "notification_templates"
DEFAULT_CHANNELS: Tuple[str, ...] = ("in_app",)

TABLE_DDL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    event_name VARCHAR(80) NOT NULL UNIQUE,
    subject    VARCHAR(200) NOT NULL DEFAULT '',
    body       TEXT NOT NULL DEFAULT '',
    channels   TEXT NOT NULL DEFAULT '["in_app"]',
    enabled    INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

#: 平台种子模板（与 migration v230 保持一致）
SEED_TEMPLATES: Tuple[Tuple[str, str, str, Tuple[str, ...]], ...] = (
    (
        "approval.pending",
        "待审批：{title}",
        "单据 {title}（{doc_no}）等待你审批。发起人：{applicant}",
        ("in_app", "email"),
    ),
    (
        "approval.approved",
        "审批通过：{title}",
        "单据 {title}（{doc_no}）已通过审批。审批人：{approver}",
        ("in_app", "email"),
    ),
    (
        "approval.rejected",
        "审批驳回：{title}",
        "单据 {title}（{doc_no}）被驳回。审批人：{approver}；意见：{comment}",
        ("in_app", "email"),
    ),
    (
        "import.committed",
        "导入完成：{title}",
        "导入作业 {title} 已提交，成功 {success} 行，失败 {failed} 行。",
        ("in_app",),
    ),
    (
        "export.generated",
        "导出完成：{title}",
        "导出作业 {title} 已生成，文件：{file_name}。",
        ("in_app",),
    ),
)

_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

_COLUMNS = "id, event_name, subject, body, channels, enabled"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_notification_templates(data_source) -> int:
    """建表并补齐种子（幂等）；返回本次新增条数。"""
    data_source.execute(TABLE_DDL)
    inserted = 0
    now = _now_iso()
    for event_name, subject, body, channels in SEED_TEMPLATES:
        cursor = data_source.execute(
            f"INSERT OR IGNORE INTO {TABLE} "
            f"(event_name, subject, body, channels, enabled, created_at, updated_at) "
            f"VALUES (?, ?, ?, ?, 1, ?, ?)",
            (event_name, subject, body,
             json.dumps(list(channels), ensure_ascii=False), now, now),
        )
        inserted += int(getattr(cursor, "rowcount", 0) or 0)
    return inserted


def _parse_channels(raw: Any) -> Tuple[str, ...]:
    if isinstance(raw, (list, tuple)):
        values = [str(v) for v in raw]
    else:
        try:
            parsed = json.loads(raw or "[]")
            values = [str(v) for v in parsed] if isinstance(parsed, list) else []
        except (TypeError, ValueError):
            values = [c.strip() for c in str(raw or "").split(",") if c.strip()]
    return tuple(values) or DEFAULT_CHANNELS


def _row_to_template(row: Sequence[Any]) -> Dict[str, Any]:
    return {
        "id": row[0],
        "event_name": row[1],
        "subject": row[2] or "",
        "body": row[3] or "",
        "channels": _parse_channels(row[4]),
        "enabled": bool(row[5]),
    }


def get_template(data_source, event_name: str,
                 include_disabled: bool = False) -> Optional[Dict[str, Any]]:
    """按事件名取模板；表不存在/查询失败返回 None（不阻断通知主流程）。"""
    if not event_name:
        return None
    try:
        row = data_source.execute(
            f"SELECT {_COLUMNS} FROM {TABLE} WHERE event_name = ?",
            (str(event_name),),
        ).fetchone()
    except Exception as exc:  # noqa: BLE001 - 迁移未跑/旧库
        logger.debug("[NotificationTemplate] 读取模板失败: %s", exc)
        return None
    if not row:
        return None
    template = _row_to_template(row)
    if not template["enabled"] and not include_disabled:
        return None
    return template


def list_templates(data_source) -> List[Dict[str, Any]]:
    rows = data_source.execute(
        f"SELECT {_COLUMNS} FROM {TABLE} ORDER BY event_name").fetchall()
    return [_row_to_template(row) for row in rows]


def render_template(template: Mapping[str, Any],
                    variables: Optional[Mapping[str, Any]] = None
                    ) -> Dict[str, Any]:
    """渲染 `{var}` 占位符；缺变量保留占位符并收集到 `missing`。"""
    values = variables or {}
    missing: List[str] = []

    def _replace(match: "re.Match[str]") -> str:
        key = match.group(1)
        value = values.get(key)
        if value is None or value == "":
            missing.append(key)
            return match.group(0)
        return str(value)

    rendered = {
        "subject": _PLACEHOLDER_RE.sub(_replace, str(template.get("subject") or "")),
        "body": _PLACEHOLDER_RE.sub(_replace, str(template.get("body") or "")),
        "missing": sorted(set(missing)),
    }
    if rendered["missing"]:
        logger.debug("[NotificationTemplate] %s 缺变量: %s",
                     template.get("event_name"), rendered["missing"])
    return rendered


def channel_supported(template: Mapping[str, Any], channel: str) -> bool:
    """订阅渠道是否被模板声明支持（不支持 → 投递记 skipped）。"""
    return str(channel or "") in tuple(template.get("channels") or ())


def notification_event_name(event: Mapping[str, Any]) -> Optional[str]:
    """从变更事件中解析"通知事件名"（域代码在 payload 里显式声明）。

    兼容 payload 为 JSON 字符串的存量事件；没有该键 → None（沿用旧渲染逻辑）。
    """
    if not isinstance(event, Mapping):
        return None
    payload = event.get("payload") or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            payload = {}
    if isinstance(payload, Mapping):
        for key in ("notification_event", "notification_name", "event_name"):
            value = payload.get(key)
            if value:
                return str(value)
    for key in ("notification_event", "notification_name"):
        value = event.get(key)
        if value:
            return str(value)
    return None


def render_for_event(data_source, event_name: str,
                     variables: Optional[Mapping[str, Any]] = None,
                     channel: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """取模板并渲染；返回含 template_id / channels / channel_supported 的结果。"""
    template = get_template(data_source, event_name)
    if not template:
        return None
    rendered = render_template(template, variables)
    rendered.update({
        "template_id": template["id"],
        "event_name": template["event_name"],
        "channels": list(template["channels"]),
        "channel_supported": (
            True if channel is None else channel_supported(template, channel)
        ),
    })
    return rendered
