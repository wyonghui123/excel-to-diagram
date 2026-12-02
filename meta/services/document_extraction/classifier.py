# -*- coding: utf-8 -*-
"""票种 / 辖区 / 标准推断（T1-8）。

只基于解析结果做确定性映射，不猜测：
- 红字（贷项）必须有票面证据（红字标识 / 负数价税合计 / 原票号）；
- 境外通过币种或非中国税号格式识别，记录 jurisdiction 供 P2 扩展；
- 推断证据写入 result.raw['inference']，不落业务表。
"""

import re

from meta.services.document_extraction import constants as C
from meta.services.document_extraction.types import ParseResult

CN_TAX_NO = re.compile(r'^[0-9A-Z]{15,20}$')
FOREIGN_TAX_NO = re.compile(r'^([A-Z]{2})[0-9A-Z]{6,}$')
CURRENCY_TO_JURISDICTION = {
    'USD': 'US', 'EUR': 'EU', 'GBP': 'GB', 'JPY': 'JP', 'HKD': 'HK',
    'KRW': 'KR', 'SGD': 'SG', 'AUD': 'AU', 'CAD': 'CA',
}
DIGITAL_MARKERS = ('电子', '数电', '数字化')
PAPER_MARKERS = ('纸质', '卷票', '平推')


def _values(result: ParseResult):
    return {field.key: field.value for field in result.fields if field.line_no == 0}


def _infer_subtype(text: str, values) -> str:
    if '机动车' in text:
        return C.DOC_SUBTYPE_MOTOR_VEHICLE
    if '通行费' in text:
        return C.DOC_SUBTYPE_TOLL
    special = '专用' in text
    general = '普通' in text or '普票' in text
    invoice_no = str(values.get('supplier_invoice_no') or '')
    has_code = bool(values.get('invoice_code'))
    digital = (any(marker in text for marker in DIGITAL_MARKERS)
               or (not has_code and len(invoice_no) == 20))
    if any(marker in text for marker in PAPER_MARKERS):
        digital = False
    if special:
        return (C.DOC_SUBTYPE_DIGITAL_SPECIAL if digital
                else C.DOC_SUBTYPE_PAPER_SPECIAL)
    if general:
        return (C.DOC_SUBTYPE_DIGITAL_GENERAL if digital
                else C.DOC_SUBTYPE_PAPER_GENERAL)
    return None


def _infer_jurisdiction(values) -> str:
    currency = str(values.get('currency') or '').upper()
    if currency and currency not in ('CNY', 'RMB'):
        return CURRENCY_TO_JURISDICTION.get(currency, 'XX')
    for key in ('supplier_tax_no', 'buyer_tax_no'):
        tax_no = str(values.get(key) or '')
        if not tax_no or CN_TAX_NO.match(tax_no):
            continue
        matched = FOREIGN_TAX_NO.match(tax_no)
        if matched:
            return matched.group(1)
    if currency in ('CNY', 'RMB'):
        return C.JURISDICTION_CN
    return C.JURISDICTION_CN


def _standard_for(subtype) -> str:
    if subtype in (C.DOC_SUBTYPE_DIGITAL_SPECIAL, C.DOC_SUBTYPE_DIGITAL_GENERAL):
        return C.DOCUMENT_STANDARD_CN_DIGITAL
    if subtype in (C.DOC_SUBTYPE_PAPER_SPECIAL, C.DOC_SUBTYPE_PAPER_GENERAL):
        return C.DOCUMENT_STANDARD_CN_PAPER
    return None


def classify(result: ParseResult) -> dict:
    values = _values(result)
    invoice_type = str(values.get('invoice_type') or '')
    gross = str(values.get('gross_amount') or '')
    is_red = ('红字' in invoice_type or gross.startswith('-')
              or 'original_invoice_no' in values)
    category = (C.DOCUMENT_CATEGORY_CREDIT_MEMO if is_red
                else C.DOCUMENT_CATEGORY_INVOICE)
    subtype = _infer_subtype(invoice_type, values)
    jurisdiction = _infer_jurisdiction(values)
    standard = _standard_for(subtype)

    result.doc_subtype = subtype
    result.jurisdiction = jurisdiction
    result.document_standard = standard
    evidence = {
        'category': category,
        'is_red': is_red,
        'subtype': subtype,
        'jurisdiction': jurisdiction,
        'standard': standard,
        'signals': {
            'invoice_type': invoice_type,
            'has_invoice_code': bool(values.get('invoice_code')),
            'currency': values.get('currency'),
            'invoice_no_length': len(str(values.get('supplier_invoice_no') or '')),
        },
    }
    result.raw['inference'] = evidence

    if is_red:
        _warn(result, 'red_invoice_manual_flow_required')
    if subtype is None:
        _warn(result, 'doc_subtype_uncertain')
    if jurisdiction not in C.SUPPORTED_JURISDICTIONS:
        _warn(result, 'jurisdiction_unsupported:%s' % jurisdiction)
    if subtype is not None and subtype not in C.SUPPORTED_DOC_SUBTYPES:
        _warn(result, 'doc_subtype_unsupported:%s' % subtype)
    return evidence


def _warn(result: ParseResult, code: str) -> None:
    if code not in result.warnings:
        result.warnings.append(code)