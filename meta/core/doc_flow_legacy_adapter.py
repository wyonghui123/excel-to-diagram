# -*- coding: utf-8 -*-
"""[S9 T1] DocFlow legacy 兼容事实唯一只读适配器。

约束（spec-doc-flow-reversal-return §12.7）：
- 仅此处允许识别 legacy 字符串形态（``derive_key`` 前缀 / ``#red:`` 等旧规则后缀
  / ``status='reversed'``）；投影层、metrics、展示层不得再各写一份前缀判断；
- 只读：不改边、不写库、不参与新写入身份（S9 结构化身份以
  ``biz_ref_type/biz_ref_id/reverses_edge_id`` 为准）；
- S9 新写事实（带 ``biz_ref_*`` 或 ``edge_kind != normal``）恒判定为非 legacy。
"""
from __future__ import annotations

from typing import Any, Dict

LEGACY_DERIVE_PREFIXES = ("red:", "rev:", "count:")
#: 旧规则 id 后缀（仅适配器内部可做 base 归并，禁止扩散到通用展示逻辑）
LEGACY_RULE_SUFFIXES = ("#red:", "#rev:", "#count:")


def _text(value: Any) -> str:
    return str(value or "").strip()


def classify_edge(row: Dict[str, Any]) -> Dict[str, Any]:
    """返回 ``{legacy, reason}``；纯只读判定。"""
    if not isinstance(row, dict):
        return {"legacy": False, "reason": ""}
    if _text(row.get("biz_ref_type")) or _text(row.get("biz_ref_id")):
        return {"legacy": False, "reason": ""}
    edge_kind = _text(row.get("edge_kind")) or "normal"
    if edge_kind != "normal":
        return {"legacy": False, "reason": ""}
    if _text(row.get("status")) == "reversed":
        return {"legacy": True, "reason": "reversed_status"}
    derive_key = _text(row.get("derive_key"))
    for prefix in LEGACY_DERIVE_PREFIXES:
        if derive_key.startswith(prefix):
            return {"legacy": True, "reason": "derive_key_prefix"}
    rule_id = _text(row.get("rule_id"))
    for marker in LEGACY_RULE_SUFFIXES:
        if marker in rule_id:
            return {"legacy": True, "reason": "rule_id_suffix"}
    return {"legacy": False, "reason": ""}


def is_legacy_edge(row: Dict[str, Any]) -> bool:
    return bool(classify_edge(row).get("legacy"))


def is_legacy_reversed(status: Any) -> bool:
    """legacy A 档历史翻转（status=reversed）的唯一判定入口。"""
    return _text(status) == "reversed"


def legacy_rule_base(rule_id: Any) -> str:
    """legacy 规则 id 后缀归并（仅 legacy 适配器内部使用）。"""
    text = _text(rule_id)
    for marker in LEGACY_RULE_SUFFIXES:
        if marker in text:
            return text.split(marker, 1)[0]
    return text


def legacy_red_prefix(edge_id: Any) -> str:
    """legacy 红字子边 derive_key 前缀（唯一形态定义）。"""
    return "red:{0}:".format(_text(edge_id))
