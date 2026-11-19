# -*- coding: utf-8 -*-
"""
校验消息与校验明细（i18n）。

文案单一真源已迁至 ``meta/core/message_registry.py``；本模块保留
``ValidationMessageRegistry`` 兼容门面（既有导入无需改动）。

消息 key 格式：validation.{category}.{rule}
默认 locale 为 zh_CN。
"""

from dataclasses import dataclass
from typing import Dict, Any, Optional

from meta.core.message_catalog import fallback_code_for_rule
from meta.core.message_registry import MessageRegistry


@dataclass
class ValidationDetail:
    field_id: str = ""
    field_name: str = ""
    rule: str = ""
    message: str = ""
    i18n_key: str = ""
    params: Dict[str, Any] = None
    error_code: str = "data_invalid"
    # v2.2 消息契约（FR-14）：类型与处置语义；默认 E/block 保持既有行为
    message_code: str = ""
    message_type: str = "E"
    message_kind: str = "feedback"
    disposition: str = "block"

    def __post_init__(self):
        if self.params is None:
            self.params = {}
        # 无显式消息号时按 rule 兜底（VAL-0001/0002），保证 E 可追溯
        if not self.message_code and self.rule:
            self.message_code = fallback_code_for_rule(self.rule)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "field_id": self.field_id,
            "field_name": self.field_name,
            "rule": self.rule,
            "message": self.message,
            "error_code": self.error_code or "data_invalid",
            "i18n_key": self.i18n_key,
            "params": self.params,
            "message_code": self.message_code,
            "message_type": self.message_type,
            "message_kind": self.message_kind,
            "disposition": self.disposition,
        }

    def to_message(self) -> Dict[str, Any]:
        """转为统一 Message DTO（FR-14）。"""
        params = dict(self.params or {})
        if self.message_code in ("VAL-0001", "VAL-0002"):
            params.setdefault("field_name", self.field_name or self.field_id)
        if self.message_code == "VAL-0002":
            params.setdefault("reason", self.message)
        return {
            "message_code": self.message_code,
            "message_type": self.message_type,
            "message_kind": self.message_kind,
            "disposition": self.disposition,
            "error_code": self.error_code or "data_invalid",
            "text": self.message,
            "params": params,
            "field_id": self.field_id,
            "source": "validation",
        }


class ValidationMessageRegistry:
    """兼容门面：委托 ``MessageRegistry``（单一真源）。"""

    @classmethod
    def get(cls, key: str, locale: Optional[str] = None, **params) -> str:
        return MessageRegistry.get(key, locale=locale, **params)

    @classmethod
    def register_messages(cls, locale: str, messages: Dict[str, str]):
        MessageRegistry.register(locale, messages)

    @classmethod
    def set_locale(cls, locale: str):
        MessageRegistry.set_locale(locale)

    @classmethod
    def get_locale(cls) -> str:
        return MessageRegistry.get_locale()