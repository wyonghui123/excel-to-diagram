# -*- coding: utf-8 -*-
"""跨实例对象身份 uid（S1）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §4.1 uid 格式 / §12.7 不依赖 DB 事务 / §13 S1 步骤 1

格式::

    <instance_code>-<type_code>-<ulid_body>
    例: SZ01-PO-01J8ZQ7K3M4N5P6Q7R8S9T0V1W

- ``instance_code``：2–8 位大写字母数字，来自环境变量 ``INSTANCE_CODE``，
  缺失或格式非法时**首次调用**才抛 :class:`UidError`（import 不抛，避免
  影响不使用 uid 的进程 / 测试）。
- ``type_code``：2–6 位大写，必须已在 ``meta/uid_type_codes.yaml`` 登记。
- ``ulid_body``：26 位 Crockford Base32（10 位 48-bit 毫秒时间戳 + 16 位随机），
  进程内生成、无 DB 往返；同毫秒内以单调递增计数器保证不重复（仿官方 ULID）。
"""

from __future__ import annotations

import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Tuple

__all__ = ["UidError", "new_uid", "parse_uid", "is_valid_uid", "type_code_for_table"]

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_ULID_TIME_CHARS = 10
_ULID_RANDOM_CHARS = 16
_ULID_RANDOM_BITS = 80
_ULID_RANDOM_MAX = (1 << _ULID_RANDOM_BITS) - 1

_INSTANCE_CODE_RE = re.compile(r"^[A-Z0-9]{2,8}$")
_TYPE_CODE_RE = re.compile(r"^[A-Z0-9]{2,6}$")
_ULID_BODY_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")

REGISTRY_PATH = Path(__file__).resolve().parents[1] / "uid_type_codes.yaml"

_lock = threading.Lock()
_last_timestamp_ms = -1
_last_random = 0
_registry_cache = None


class UidError(Exception):
    """uid 生成 / 解析失败（实例码缺失、类型码未登记、格式非法等）。"""


def _instance_code() -> str:
    """读取并校验 ``INSTANCE_CODE`` 环境变量（每次调用读取，缺失即抛错）。"""
    raw = os.environ.get("INSTANCE_CODE")
    code = (raw or "").strip()
    if not code or not _INSTANCE_CODE_RE.match(code):
        raise UidError(
            "INSTANCE_CODE 缺失或格式非法（要求 ^[A-Z0-9]{2,8}$）: %r" % raw
        )
    return code


def _load_registry() -> dict:
    """加载 ``meta/uid_type_codes.yaml``（table_name -> TYPE_CODE），进程内缓存。"""
    global _registry_cache
    if _registry_cache is not None:
        return _registry_cache
    import yaml

    if not REGISTRY_PATH.is_file():
        raise UidError("类型码注册表不存在: %s" % REGISTRY_PATH)
    try:
        data = yaml.safe_load(REGISTRY_PATH.read_text(encoding="utf-8")) or {}
    except Exception as e:  # noqa: BLE001 - 注册表损坏同样视为不可用
        raise UidError("类型码注册表解析失败: %s" % e)
    if not isinstance(data, dict):
        raise UidError("类型码注册表格式非法（应为 table_name: TYPE_CODE）: %s" % REGISTRY_PATH)
    registry = {}
    for table, code in data.items():
        if not isinstance(code, str) or not _TYPE_CODE_RE.match(code):
            raise UidError("类型码非法: %s -> %r" % (table, code))
        registry[str(table)] = code
    _registry_cache = registry
    return registry


def _encode_base32(value: int, length: int) -> str:
    chars = []
    for _ in range(length):
        chars.append(_CROCKFORD[value % 32])
        value //= 32
    return "".join(reversed(chars))


def _new_ulid_body() -> str:
    """生成 26 位 ULID 主体（同毫秒单调递增，不重复）。"""
    global _last_timestamp_ms, _last_random
    with _lock:
        now = int(time.time() * 1000)
        if now > _last_timestamp_ms:
            _last_timestamp_ms = now
            _last_random = secrets.randbits(_ULID_RANDOM_BITS)
        else:
            # 同一毫秒（或时钟回拨）：随机段 +1，保证进程内单调且不重复
            _last_random += 1
            if _last_random > _ULID_RANDOM_MAX:
                _last_timestamp_ms += 1
                _last_random = 0
        timestamp = _last_timestamp_ms
        random_part = _last_random
    return (
        _encode_base32(timestamp, _ULID_TIME_CHARS)
        + _encode_base32(random_part, _ULID_RANDOM_CHARS)
    )


def new_uid(type_code: str) -> str:
    """生成 ``<instance_code>-<type_code>-<ulid_body>``。

    ``type_code`` 必须已在注册表登记，否则抛 :class:`UidError`。
    """
    if not isinstance(type_code, str) or not _TYPE_CODE_RE.match(type_code):
        raise UidError("type_code 非法（要求 ^[A-Z0-9]{2,6}$）: %r" % (type_code,))
    registered = set(_load_registry().values())
    if type_code not in registered:
        raise UidError("type_code 未在 %s 登记: %s" % (REGISTRY_PATH.name, type_code))
    return "%s-%s-%s" % (_instance_code(), type_code, _new_ulid_body())


def type_code_for_table(table_name: str) -> str:
    """按表名查注册表类型码；未登记抛 :class:`UidError`（写路径据此盖章）。"""
    code = _load_registry().get(str(table_name))
    if not code:
        raise UidError("表未在 %s 登记类型码: %s" % (REGISTRY_PATH.name, table_name))
    return code


def parse_uid(uid) -> Tuple[str, str, str]:
    """解析 uid 为 ``(instance_code, type_code, ulid_body)``，格式非法抛 :class:`UidError`。"""
    if not isinstance(uid, str):
        raise UidError("uid 必须是字符串: %r" % (uid,))
    parts = uid.split("-")
    if len(parts) != 3:
        raise UidError("uid 段数非法（应为 3 段）: %r" % (uid,))
    instance_code, type_code, ulid_body = parts
    if not _INSTANCE_CODE_RE.match(instance_code):
        raise UidError("uid 实例码非法: %r" % (uid,))
    if not _TYPE_CODE_RE.match(type_code):
        raise UidError("uid 类型码非法: %r" % (uid,))
    if not _ULID_BODY_RE.match(ulid_body):
        raise UidError("uid 主体非法: %r" % (uid,))
    return instance_code, type_code, ulid_body


def is_valid_uid(uid) -> bool:
    """uid 格式是否合法（不含注册表 / 实例码校验）。"""
    try:
        parse_uid(uid)
    except UidError:
        return False
    return True
