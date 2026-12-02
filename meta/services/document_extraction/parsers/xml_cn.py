# -*- coding: utf-8 -*-
"""数电票 / 增值税发票 XML 直解（通道①，T1-4）。

- 命名空间无关：按 localname 取值；
- 拒绝 DOCTYPE / 实体声明；
- 置信度 1.0；字段值做金额/日期归一化。
"""

import xml.etree.ElementTree as ET
from typing import Dict, List, Optional

from meta.services.document_extraction import constants as C
from meta.services.document_extraction import gate
from meta.services.document_extraction.parsers import base
from meta.services.document_extraction.types import ParseResult

VERSION = '1.0.0'
CHANNEL = C.CHANNEL_XML

HEADER_ALIASES = {
    'supplier_invoice_no': ('InvoiceNumber', 'EInvoiceNumber', 'InvoiceNo',
                            'InvoiceNum', 'Fphm'),
    'invoice_code': ('InvoiceCode', 'Fpdm'),
    'check_code': ('CheckCode', 'Jym'),
    'invoice_date': ('RequestTime', 'InvoiceDate', 'IssueDate', 'Kprq',
                     'BillingDate'),
    'invoice_type': ('InvoiceType', 'InvoiceTypeName', 'Fplx'),
    'supplier_name': ('SellerName', 'Xsfmc', 'Seller'),
    'supplier_tax_no': ('SellerIdNum', 'SellerTaxNo', 'SellerTaxID',
                        'SellerTaxpayerId', 'Xsfnsrsbh'),
    'buyer_name': ('BuyerName', 'Gmfmc'),
    'buyer_tax_no': ('BuyerIdNum', 'BuyerTaxNo', 'BuyerTaxID',
                     'BuyerTaxpayerId', 'Gmfnsrsbh'),
    'currency': ('Currency', 'CurrencyCode', 'CurrencyType', 'Bz'),
    'net_amount': ('TotalAmWithoutTax', 'TotalAmountWithoutTax',
                   'AmountWithoutTax', 'Hjje'),
    'tax_amount': ('TotalTaxAm', 'TotalTaxAmount', 'TaxAmount', 'Hjse'),
    'gross_amount': ('TotalTax-includedAmount', 'TotalTaxIncludedAmount',
                     'TotalAmount', 'TotalTaxIncluded', 'TotalAmountWithTax',
                     'Jshj'),
    'drawer': ('Drawer', 'DrawerName', 'Kpr'),
    'original_invoice_no': ('OriginalInvoiceNumber', 'OriginalInvoiceNo',
                            'OriginalInvoiceNum'),
    'red_confirmation_no': ('RedConfirmationNo', 'RedNoticeNo',
                            'RedConfirmationNumber'),
    'remarks': ('Remark', 'Remarks', 'Bz'),
}

LINE_TAGS = ('IssuItemInformation', 'ItemInformation', 'InvoiceItem',
             'GoodsItem', 'DetailItem')
LINE_ALIASES = {
    'item_name': ('ItemName', 'GoodsName', 'Name', 'Item'),
    'item_tax_no': ('ItemTaxNo', 'TaxNo'),
    'qty': ('Quantity', 'Qty', 'Num'),
    'uom': ('Unit', 'MeasureUnit', 'Uom'),
    'unit_price': ('UnitPrice', 'Price'),
    'tax_rate': ('TaxRate', 'Rate'),
    'line_net_amount': ('ItemAmount', 'AmountWithoutTax', 'Amount',
                        'TotalAmWithoutTax'),
    'line_tax_amount': ('TaxAmount', 'ItemTaxAmount'),
    'line_gross_amount': ('ItemTotalAmount', 'TotalTaxIncludedAmount',
                          'GrossAmount', 'TotalTax-includedAmount'),
}
AMOUNT_KEYS = {'net_amount', 'tax_amount', 'gross_amount',
               'line_net_amount', 'line_tax_amount', 'line_gross_amount'}
NUMERIC_KEYS = AMOUNT_KEYS | {'qty', 'unit_price', 'tax_rate'}
DATE_KEYS = {'invoice_date'}
CODE_KEYS = {'invoice_code', 'check_code', 'supplier_tax_no', 'buyer_tax_no',
             'item_tax_no'}
REQUIRED_KEYS = ('supplier_invoice_no', 'invoice_date', 'gross_amount')

TYPE_CODE_LABELS = {
    '01': '增值税专用发票',
    '04': '增值税普通发票',
    '08': '电子发票（增值税专用发票）',
    '10': '电子发票（普通发票）',
}


def _decode(data: bytes) -> str:
    for encoding in ('utf-8-sig', 'utf-8', 'gb18030'):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise base.ParseError(C.ERROR_BAD_XML, 'XML 编码无法识别')


def _local(tag: str) -> str:
    return str(tag or '').split('}')[-1]


def _flatten(root) -> Dict[str, List[str]]:
    values: Dict[str, List[str]] = {}
    for element in root.iter():
        text = (element.text or '').strip()
        if text:
            values.setdefault(_local(element.tag), []).append(text)
    return values


def _first(values: Dict[str, List[str]], aliases) -> Optional[str]:
    for alias in aliases:
        for text in values.get(alias, ()):
            if text:
                return text
    return None


def _build_header(values: Dict[str, List[str]]) -> List:
    fields = []
    for key, aliases in HEADER_ALIASES.items():
        raw = _first(values, aliases)
        if raw is None:
            continue
        value_type = C.VALUE_TYPE_STRING
        is_ambiguous = False
        if key in DATE_KEYS:
            raw, is_ambiguous = base.normalize_date(raw)
            value_type = C.VALUE_TYPE_DATE
        elif key in NUMERIC_KEYS:
            raw = base.normalize_amount(raw)
            value_type = C.VALUE_TYPE_NUMBER
        elif key in CODE_KEYS:
            value_type = C.VALUE_TYPE_CODE
        if key == 'invoice_type' and raw in TYPE_CODE_LABELS:
            raw = TYPE_CODE_LABELS[raw]
        field = base.make_field(key, raw, confidence=1.0,
                                value_type=value_type,
                                is_ambiguous=is_ambiguous)
        if field:
            fields.append(field)
    return fields


def _build_lines(root) -> List:
    fields = []
    line_no = 0
    for element in root.iter():
        if _local(element.tag) not in LINE_TAGS:
            continue
        children = {}
        for child in element.iter():
            if child is element:
                continue
            text = (child.text or '').strip()
            if text:
                children.setdefault(_local(child.tag), []).append(text)
        if not children:
            continue
        line_no += 1
        for key, aliases in LINE_ALIASES.items():
            raw = _first(children, aliases)
            if raw is None:
                continue
            value_type = C.VALUE_TYPE_STRING
            if key in AMOUNT_KEYS:
                raw = base.normalize_amount(raw)
                value_type = C.VALUE_TYPE_NUMBER
            elif key in NUMERIC_KEYS:
                raw = base.normalize_number(raw)
                value_type = C.VALUE_TYPE_NUMBER
            elif key == 'item_tax_no':
                value_type = C.VALUE_TYPE_CODE
            field = base.make_field(key, raw, confidence=1.0,
                                    value_type=value_type, line_no=line_no)
            if field:
                fields.append(field)
    return fields


def parse(path: Optional[str] = None, *, data: Optional[bytes] = None) -> ParseResult:
    if data is None:
        if path is None:
            raise base.ParseError(C.ERROR_UNREADABLE, '缺少 XML 内容')
        with open(path, 'rb') as fp:
            data = fp.read()
    text = _decode(data)
    try:
        gate.assert_xml_safe(text)
    except gate.GateError as exc:
        raise base.ParseError(C.ERROR_BAD_XML, exc.message) from exc
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise base.ParseError(C.ERROR_BAD_XML, 'XML 解析失败: %s' % exc) from exc

    values = _flatten(root)
    result = ParseResult(channel=CHANNEL, engine='xml_cn',
                         engine_version=VERSION, page_count=1)
    result.fields = _build_header(values) + _build_lines(root)
    result.raw = {'root': _local(root.tag)}
    present = {field.key for field in result.fields if field.line_no == 0}
    for key in REQUIRED_KEYS:
        if key not in present:
            base.append_warning(result, 'fields_missing:%s' % key)
    return result