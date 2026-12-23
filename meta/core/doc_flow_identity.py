# -*- coding: utf-8 -*-
"""[S9 A1/A3] DocFlow 结构化身份编码/解码唯一入口（D5 / R-SF-08）。

新写入事实不依赖 ``derive_key`` 前缀或 ``rule_id`` 的 ``#red:`` 后缀：
业务引用统一写入 ``biz_ref_type`` / ``biz_ref_id`` 两列，编码规则只在本模块实现。

枚举（评审冻结，初版）:
  - ``doc_flow_edge``：``biz_ref_id`` = 原边 ID（uuid hex）
  - ``doc_line``：``biz_ref_id`` = ``<bo>:<id>[:<item>]``
  - ``document``：``biz_ref_id`` = ``<bo>:<id>``

禁止业务代码手拼上述字符串；非法引用 fail-closed
（错误码 ``DOC_FLOW_SINGLE_FACT_IDENTITY_UNSUPPORTED``）。
"""
from __future__ import annotations

from typing import Any, Dict, Tuple

BIZ_REF_EDGE = "doc_flow_edge"
BIZ_REF_DOC_LINE = "doc_line"
BIZ_REF_DOCUMENT = "document"

BIZ_REF_TYPES: Tuple[str, ...] = (
    BIZ_REF_EDGE, BIZ_REF_DOC_LINE, BIZ_REF_DOCUMENT,
)

_IDENTITY_ERROR_CODE = "DOC_FLOW_SINGLE_FACT_IDENTITY_UNSUPPORTED"


class DocFlowIdentityError(Exception):
    """结构化身份校验失败（fail-closed）。"""

    def __init__(self, code: str, message: str,
                 details: Dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details or {})


def _clean_part(value: Any, name: str) -> str:
    text = str(value if value is not None else "").strip()
    if not text:
        raise DocFlowIdentityError(
            _IDENTITY_ERROR_CODE, "结构化引用缺少部分: %s" % name)
    if ":" in text:
        raise DocFlowIdentityError(
            _IDENTITY_ERROR_CODE,
            "结构化引用部分不允许包含冒号: %s=%r" % (name, text))
    return text


def encode_document(bo: str, doc_id: Any) -> str:
    """编码单据引用：``<bo>:<id>``。"""
    return "%s:%s" % (_clean_part(bo, "bo"),
                      _clean_part(doc_id, "doc_id"))


def encode_doc_line(bo: str, doc_id: Any, item: Any = "") -> str:
    """编码单据行引用：``<bo>:<id>[:<item>]``。"""
    base = encode_document(bo, doc_id)
    text = str(item if item is not None else "").strip()
    if not text:
        return base
    return "%s:%s" % (base, _clean_part(text, "item"))


def encode_edge_ref(edge_id: str) -> str:
    """编码原边引用（``doc_flow_edge`` 类型的值）。"""
    return _clean_part(edge_id, "edge_id")


def decode_biz_ref(ref_type: str, ref_id: str) -> Dict[str, Any]:
    """解码结构化引用（供追溯/展示/校验使用）。"""
    kind = str(ref_type or "").strip()
    value = str(ref_id or "").strip()
    if kind not in BIZ_REF_TYPES:
        raise DocFlowIdentityError(
            _IDENTITY_ERROR_CODE,
            "未知 biz_ref_type: %r（允许 %s）" % (ref_type, list(BIZ_REF_TYPES)))
    if not value:
        raise DocFlowIdentityError(
            _IDENTITY_ERROR_CODE, "biz_ref_id 不能为空")
    if kind == BIZ_REF_EDGE:
        return {"type": kind, "edge_id": value}
    parts = value.split(":")
    if kind == BIZ_REF_DOCUMENT:
        if len(parts) != 2 or not all(parts):
            raise DocFlowIdentityError(
                _IDENTITY_ERROR_CODE,
                "document 引用格式应为 <bo>:<id>: %r" % value)
        return {"type": kind, "bo": parts[0], "id": parts[1]}
    if len(parts) not in (2, 3) or not all(parts):
        raise DocFlowIdentityError(
            _IDENTITY_ERROR_CODE,
            "doc_line 引用格式应为 <bo>:<id>[:<item>]: %r" % value)
    return {
        "type": kind, "bo": parts[0], "id": parts[1],
        "item": parts[2] if len(parts) == 3 else "",
    }


def normalize_biz_ref(ref_type: str, ref_id: Any) -> Tuple[str, str]:
    """校验并归一结构化引用；非法即抛 DocFlowIdentityError（fail-closed）。"""
    kind = str(ref_type or "").strip()
    value = encode_edge_ref(ref_id) if kind == BIZ_REF_EDGE \
        else str(ref_id if ref_id is not None else "").strip()
    decode_biz_ref(kind, value)
    return kind, value


def structured_rule_id(base_rule_id: str, ref_type: str, ref_id: str) -> str:
    """结构化边 rule_id：``<base>#<ref_type>:<ref_id>``。

    与 legacy ``#red:``/``#rev:`` 后缀区分；保证 7 元组唯一索引下不同业务锚
    可各自成边、同锚重放天然命中。
    """
    base = str(base_rule_id or "").split("#", 1)[0]
    if not base:
        raise DocFlowIdentityError(
            _IDENTITY_ERROR_CODE, "结构化边缺少基 rule_id")
    kind, value = normalize_biz_ref(ref_type, ref_id)
    return "%s#%s:%s" % (base, kind, value)


def identity_columns_available(app_ds: Any) -> bool:
    """边表是否已具备结构化身份列（edge_kind/reverses_edge_id/biz_ref_*）。"""
    try:
        rows = app_ds.execute(
            "PRAGMA table_info('doc_flow_edges')").fetchall()
    except Exception:  # noqa: BLE001 - 不可读视为不可用
        return False
    columns = {str(row[1]) for row in rows}
    return {"edge_kind", "reverses_edge_id",
            "biz_ref_type", "biz_ref_id"}.issubset(columns)


def require_identity_columns(app_ds: Any) -> None:
    """结构化身份列缺失 → fail-closed（禁止回退 derive_key 前缀/status 翻转）。"""
    if not identity_columns_available(app_ds):
        raise DocFlowIdentityError(
            _IDENTITY_ERROR_CODE,
            "边表缺少结构化身份列（edge_kind/reverses_edge_id/biz_ref_type/biz_ref_id）；"
            "S9 新写入禁止回退 legacy status 翻转或 derive_key 前缀")
