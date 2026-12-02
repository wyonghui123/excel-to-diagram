# -*- coding: utf-8 -*-
"""文档抽取的数据类型（解析器 ↔ 队列 ↔ 落库 的统一契约）。

子进程只构造 ParseResult 并以 JSON 回传，由主进程转换后写入
attachment_extractions / attachment_extraction_fields。
"""

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from meta.services.document_extraction.constants import (
    DOC_TYPE_VENDOR_INVOICE,
    JURISDICTION_CN,
    VALUE_TYPE_STRING,
)


@dataclass
class ParsedField:
    """一个抽取字段。

    bbox 为归一化坐标 (x, y, w, h)，取值 0..1；无坐标时为 None。
    line_no=0 表示头字段，1..N 表示行项目。
    """

    key: str
    value: Any
    value_type: str = VALUE_TYPE_STRING
    confidence: float = 1.0
    is_inferred: bool = False
    is_ambiguous: bool = False
    page_no: Optional[int] = None
    bbox: Optional[Tuple[float, float, float, float]] = None
    line_no: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ParseResult:
    """一次解析的完整产物（不含 DB 侧状态）。"""

    channel: str
    engine: str
    engine_version: str
    doc_type: str = DOC_TYPE_VENDOR_INVOICE
    doc_subtype: Optional[str] = None
    jurisdiction: str = JURISDICTION_CN
    document_standard: Optional[str] = None
    fields: List[ParsedField] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    page_count: Optional[int] = None
    error_code: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data['fields'] = [f.to_dict() for f in self.fields]
        return data


@dataclass
class PrecheckResult:
    """建草稿前置校验结果（V-DE-01..16 的聚合输出）。"""

    ok: bool
    code: str = ''
    message: str = ''
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)