# -*- coding: utf-8 -*-
"""解析器公共契约与文本归一化（T1-4）。

- ParseError：携带 constants 错误码，由 worker 转换为任务失败原因；
- 数值 / 日期 / 坐标归一化；
- 票面文本（PDF / OFD / OCR）的标签式头字段抽取。

解析器禁止写库、禁止 import 其他 meta.services 业务模块。
"""

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import List, Optional, Tuple

from meta.core.rounding import round_amount
from meta.services.document_extraction import constants as C
from meta.services.document_extraction.types import ParsedField

CONFIDENCE_BY_CHANNEL = C.CONFIDENCE_BY_CHANNEL


class ParseError(Exception):
    def __init__(self, error_code: str, message: str = ''):
        self.error_code = error_code
        self.message = message
        super().__init__(message or error_code)


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def normalize_bbox(x0: float, top: float, x1: float, bottom: float,
                   width: float, height: float) -> Optional[Tuple[float, float, float, float]]:
    """像素/毫米坐标 → 归一化 (x, y, w, h)；非法尺寸返回 None。"""
    if not width or not height:
        return None
    x = clamp01(min(x0, x1) / width)
    y = clamp01(min(top, bottom) / height)
    w = clamp01(abs(x1 - x0) / width)
    h = clamp01(abs(bottom - top) / height)
    return (round(x, 6), round(y, 6), round(w, 6), round(h, 6))


_NUMBER_CLEAN = re.compile(r'[¥￥$,\s]')
_DATE_PATTERNS = (
    re.compile(r'^(\d{4})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})\s*日?$'),
    re.compile(r'^(\d{4})(\d{2})(\d{2})$'),
)
_AMBIGUOUS_DATE = re.compile(r'^(\d{1,2})[/\.\-](\d{1,2})[/\.\-](\d{4})$')


def normalize_amount(value) -> Optional[str]:
    raw = _NUMBER_CLEAN.sub('', str(value or ''))
    if not raw:
        return None
    try:
        return str(round_amount(Decimal(raw), 2))
    except (InvalidOperation, ValueError):
        return None


def normalize_number(value) -> Optional[str]:
    raw = _NUMBER_CLEAN.sub('', str(value or '')).rstrip('%')
    if not raw:
        return None
    try:
        number = Decimal(raw).normalize()
    except (InvalidOperation, ValueError):
        return None
    text = format(number, 'f')
    return text


def normalize_date(value) -> Tuple[Optional[str], bool]:
    """返回 (ISO 日期, 是否歧义)。歧义时不猜，交由人工确认。"""
    raw = str(value or '').strip()
    if not raw:
        return None, False
    for pattern in _DATE_PATTERNS:
        matched = pattern.match(raw)
        if matched:
            year, month, day = (int(part) for part in matched.groups())
            try:
                return date(year, month, day).isoformat(), False
            except ValueError:
                return None, False
    if _AMBIGUOUS_DATE.match(raw):
        return raw, True
    return None, False


TYPE_ANCHORS = (
    ('机动车销售统一发票', '机动车销售统一发票'),
    ('通行费', '通行费发票'),
    ('增值税专用发票', '增值税专用发票'),
    ('增值税普通发票', '增值税普通发票'),
    ('电子发票（增值税专用发票）', '电子发票（增值税专用发票）'),
    ('电子发票（普通发票）', '电子发票（普通发票）'),
    ('数电票', '数电票'),
)


def detect_invoice_type(text: str) -> Optional[str]:
    for anchor, label in TYPE_ANCHORS:
        if anchor in (text or ''):
            return label
    return None


_HEADER_PATTERNS = {
    'supplier_invoice_no': (
        r'(?:发票号码|数电票号码|Invoice\s*No\.?)[:：]?\s*(\d{8,20})',),
    'invoice_code': (r'(?:发票代码)[:：]?\s*(\d{10,12})',),
    'check_code': (r'(?:校验码)[:：]?\s*([0-9]{6,20})',),
    'invoice_date': (
        r'(?:开票日期|出票日期)[:：]?\s*'
        r'(\d{4}\s*[年\-/.]\s*\d{1,2}\s*[月\-/.]\s*\d{1,2}\s*日?|\d{8})',),
    'supplier_name': (
        r'销售方[^\n]{0,20}?(?:名称)[:：]\s*([^\s:：]{2,80})',
        r'销方名称[:：]\s*([^\s:：]{2,80})',),
    'supplier_tax_no': (
        r'销售方[^\n]{0,30}?(?:纳税人识别号|统一社会信用代码)[:：]?\s*'
        r'([0-9A-Za-z]{15,20})',
        r'(?:销售方|销方)税号[:：]?\s*([0-9A-Za-z]{15,20})',),
    'buyer_name': (
        r'购买方[^\n]{0,20}?(?:名称)[:：]\s*([^\s:：]{2,80})',
        r'购方名称[:：]\s*([^\s:：]{2,80})',),
    'buyer_tax_no': (
        r'购买方[^\n]{0,30}?(?:纳税人识别号|统一社会信用代码)[:：]?\s*'
        r'([0-9A-Za-z]{15,20})',
        r'(?:购买方|购方)税号[:：]?\s*([0-9A-Za-z]{15,20})',),
    'currency': (r'(?:币种|货币)[:：]?\s*([A-Z]{3})',),
    'gross_amount': (
        r'价税合计[^\n]{0,16}?(?:[（(]小写[)）])?[:：]?\s*[¥￥]?\s*'
        r'(-?\d[\d,]*\.?\d{0,2})',),
    'net_amount': (
        r'(?:合计金额|金额合计)[:：]?\s*[¥￥]?\s*(-?\d[\d,]*\.\d{2})',),
    'tax_amount': (
        r'(?:合计税额|税额合计)[:：]?\s*[¥￥]?\s*(-?\d[\d,]*\.\d{2})',),
    'drawer': (r'(?:开票人|收款人)[:：]\s*([^\s:：]{2,20})',),
    'original_invoice_no': (r'(?:原发票号码|对应蓝字发票号码)[:：]?\s*(\d{8,20})',),
    'red_confirmation_no': (r'(?:红字发票信息确认单编号|确认单编号)[:：]?\s*([0-9A-Za-z]{8,40})',),
}

_NUMERIC_KEYS = {'net_amount', 'tax_amount', 'gross_amount'}
_DATE_KEYS = {'invoice_date'}
_CODE_KEYS = {'invoice_code', 'check_code', 'supplier_tax_no', 'buyer_tax_no'}


def make_field(key: str, value, *, confidence: float,
               value_type: str = C.VALUE_TYPE_STRING, is_ambiguous: bool = False,
               is_inferred: bool = False, page_no: Optional[int] = 1,
               bbox=None, line_no: int = 0) -> Optional[ParsedField]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return ParsedField(key=key, value=str(value), value_type=value_type,
                       confidence=round(float(confidence), 4),
                       is_inferred=is_inferred, is_ambiguous=is_ambiguous,
                       page_no=page_no, bbox=bbox, line_no=line_no)


def extract_header_fields(text: str, confidence: float,
                          page_no: int = 1) -> List[ParsedField]:
    """按票面标签抽取头字段；找不到的键不产生字段行。"""
    fields: List[ParsedField] = []
    warnings: List[str] = []
    invoice_type = detect_invoice_type(text)
    if invoice_type:
        field = make_field('invoice_type', invoice_type, confidence=confidence,
                           page_no=page_no)
        if field:
            fields.append(field)
    for key, patterns in _HEADER_PATTERNS.items():
        matched_value = None
        for pattern in patterns:
            matched = re.search(pattern, text or '')
            if matched:
                matched_value = matched.group(1)
                break
        if matched_value is None:
            continue
        value_type = C.VALUE_TYPE_STRING
        is_ambiguous = False
        if key in _DATE_KEYS:
            matched_value, is_ambiguous = normalize_date(matched_value)
            value_type = C.VALUE_TYPE_DATE
        elif key in _NUMERIC_KEYS:
            matched_value = normalize_amount(matched_value)
            value_type = C.VALUE_TYPE_NUMBER
        elif key in _CODE_KEYS:
            value_type = C.VALUE_TYPE_CODE
        field = make_field(key, matched_value, confidence=confidence,
                           value_type=value_type, is_ambiguous=is_ambiguous,
                           page_no=page_no)
        if field:
            fields.append(field)
    return fields


def append_warning(result, code: str) -> None:
    if code not in result.warnings:
        result.warnings.append(code)