# -*- coding: utf-8 -*-
"""[M2-03 2026-11-16] 幂等键统一入口（D-PC-07 / D-PC-14 / spec §6.5.9）

统一两类幂等键：
    1. **内部派生键**（服务端生成）：
       `build_key(scope, subject_id, attempt, stage_no)` →
       `{scope}:{subject_id}:{attempt}[:s{stage}]`
       作业/任务/决策统一走这里，不再各域自造格式。
    2. **客户端键**（对外写接口）：HTTP `Idempotency-Key` 头，≤255 字符，
       禁止 PII（邮箱/手机号），服务端保留 ≥24h 并比对请求参数指纹。
       同键不同参数 → `IdempotencyKeyReused`（API 映射 409 IDEMPOTENCY_KEY_REUSED）。

分层纪律:
    - `decision_effect.build_effect_key` 保留旧输出格式（`T-1:1` / `T-1:1:s2`），
      内部委托本模块（scope=None 即不加前缀），只统一算法、不改契约。
    - 客户端键的落库复用 `task_idempotency`（scope='http'），不新建第二张去重表。
    - 灰度开关 `CLIENT_IDEMPOTENCY_ENABLED` 默认 0：关闭时调用方不读取请求头。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from typing import Any, Mapping, Optional

logger = logging.getLogger(__name__)

CLIENT_KEY_HEADER = "Idempotency-Key"
MAX_KEY_LENGTH = 255
CLIENT_IDEMPOTENCY_ENABLED_ENV = "CLIENT_IDEMPOTENCY_ENABLED"
SCOPE_HTTP = "http"

#: API 错误码（同键不同参数）
KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"

_SEPARATOR = ":"
_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_MOBILE_RE = re.compile(r"^1[3-9]\d{9}$")
_DISABLED_VALUES = ("0", "off", "false", "no", "disabled")


class IdempotencyKeyError(ValueError):
    """幂等键非法（为空 / 超长 / 含 PII / 组件含分隔符）。"""


class IdempotencyKeyReused(RuntimeError):
    """同一客户端幂等键被用于不同请求参数（应返回 409）。"""

    code = KEY_REUSED


def _clean_component(value: Any, field: str) -> str:
    text = "" if value is None else str(value).strip()
    if not text:
        raise IdempotencyKeyError(f"{field} 不能为空")
    if _SEPARATOR in text:
        raise IdempotencyKeyError(f"{field} 不得含分隔符 {_SEPARATOR!r}: {text!r}")
    return text


def build_key(
    scope: Optional[str],
    subject_id: Any,
    attempt: int = 1,
    stage_no: Optional[int] = None,
) -> str:
    """派生幂等键（D-PC-07）。

    Args:
        scope: 领域前缀（如 `import` / `export`）；None 表示不加前缀
            （供 `decision_effect` 保持旧格式 `T-1:1[:s2]`）。
        subject_id: 主体 id（任务号 / 作业 id / 单号）；不得含 `:`。
        attempt: 尝试序号，从 1 起。
        stage_no: 阶段序号；>1 时追加 `s{stage}`，首阶段不追加（旧格式兼容）。

    Raises:
        IdempotencyKeyError: 组件为空 / 含分隔符 / attempt 非法
    """
    try:
        attempt_int = 1 if attempt is None or attempt == "" else int(attempt)
    except (TypeError, ValueError):
        raise IdempotencyKeyError(f"attempt 必须为整数：{attempt!r}")
    if attempt_int < 1:
        raise IdempotencyKeyError(f"attempt 从 1 起，收到 {attempt_int}")

    parts = []
    if scope:
        parts.append(_clean_component(scope, "scope"))
    parts.append(_clean_component(subject_id, "subject_id"))
    parts.append(str(attempt_int))

    if stage_no is not None:
        try:
            stage_int = int(stage_no)
        except (TypeError, ValueError):
            raise IdempotencyKeyError(f"stage_no 必须为整数：{stage_no!r}")
        if stage_int > 1:
            parts.append(f"s{stage_int}")

    key = _SEPARATOR.join(parts)
    if len(key) > MAX_KEY_LENGTH:
        raise IdempotencyKeyError(f"幂等键超长（>{MAX_KEY_LENGTH}）")
    return key


def assert_key_sane(key: str) -> str:
    """校验客户端幂等键：非空、≤255、无控制字符、不含 PII。

    Raises:
        IdempotencyKeyError
    """
    text = "" if key is None else str(key).strip()
    if not text:
        raise IdempotencyKeyError("Idempotency-Key 不能为空")
    if len(text) > MAX_KEY_LENGTH:
        raise IdempotencyKeyError(
            f"Idempotency-Key 超长（>{MAX_KEY_LENGTH}），建议使用 UUID/随机串")
    if any(ch in text for ch in ("\r", "\n", "\x00")):
        raise IdempotencyKeyError("Idempotency-Key 不得含控制字符")
    if _EMAIL_RE.search(text):
        raise IdempotencyKeyError("Idempotency-Key 不得包含邮箱（PII）")
    if _MOBILE_RE.match(text):
        raise IdempotencyKeyError("Idempotency-Key 不得包含手机号（PII）")
    return text


def read_client_key(headers: Any) -> Optional[str]:
    """从请求头读取 `Idempotency-Key`（大小写不敏感）；缺失返回 None。

    Raises:
        IdempotencyKeyError: 键存在但不合法（由 API 映射 400）
    """
    if headers is None:
        return None
    value = None
    try:
        getter = getattr(headers, "get", None)
        if callable(getter):
            value = getter(CLIENT_KEY_HEADER)
            if value is None:
                value = getter(CLIENT_KEY_HEADER.lower())
    except Exception:  # noqa: BLE001 - 第三方 header 对象异常按缺失处理
        value = None
    if value is None and isinstance(headers, Mapping):
        for key, raw in headers.items():
            if str(key).lower() == CLIENT_KEY_HEADER.lower():
                value = raw
                break
    if value is None:
        return None
    text = str(value).strip()
    return assert_key_sane(text) if text else None


def is_client_idempotency_enabled() -> bool:
    """灰度开关（默认 0：关闭时对外接口不读取客户端幂等键）。"""
    return (os.environ.get(CLIENT_IDEMPOTENCY_ENABLED_ENV, "0").strip().lower()
            not in _DISABLED_VALUES)


def fingerprint_payload(payload: Any) -> str:
    """请求参数指纹（用于识别"同键不同参数"）。"""
    try:
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        raw = str(payload)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def check_client_key(
    data_source, client_key: str, fingerprint: str
) -> bool:
    """领取/校验客户端幂等键（与业务写同事务，不自行提交）。

    Returns:
        True = 首次请求或同参数重放（调用方可继续返回首次结果）

    Raises:
        IdempotencyKeyReused: 同键但请求参数不同（API 映射 409）
        IdempotencyKeyError: 键非法
    """
    from meta.core.task_idempotency import (
        claim_idempotent,
        complete_idempotent,
        get_idempotent,
    )

    key = assert_key_sane(client_key)
    if claim_idempotent(data_source, key, scope=SCOPE_HTTP):
        complete_idempotent(data_source, key, {"fingerprint": fingerprint})
        return True

    existing = get_idempotent(data_source, key) or {}
    stored = existing.get("result")
    if isinstance(stored, str):
        try:
            stored = json.loads(stored)
        except (TypeError, ValueError):
            stored = {}
    stored_fingerprint = (stored or {}).get("fingerprint") if isinstance(
        stored, dict) else None
    if stored_fingerprint and stored_fingerprint != fingerprint:
        logger.info("[Idempotency] 同键不同参数: key=%s", key)
        raise IdempotencyKeyReused(
            f"{KEY_REUSED}: 幂等键 {key!r} 已用于不同请求参数")
    return True
