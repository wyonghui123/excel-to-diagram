# -*- coding: utf-8 -*-
"""单据文本归一化（L0 公共口径）。

供应商发票号 / 发票代码 / 税号共用同一规则（R-VI-14）：全角→半角、
去空白、去连字符、统一大写。抽取侧（document_extraction）与匹配侧
（vendor_invoice_match_service）都依赖本模块，避免 L0 反向依赖 L4。
"""

from typing import Any


def normalize_supplier_invoice_no(value: Any) -> str:
    """供应商发票号归一化（R-VI-14）。

    全角→半角、去除首尾与内部空白、去除连字符、统一大写；不含金额。
    """
    if value is None:
        return ''
    text = str(value)
    chars = []
    for ch in text:
        code = ord(ch)
        if code == 0x3000:
            chars.append(' ')
        elif 0xFF01 <= code <= 0xFF5E:
            chars.append(chr(code - 0xFEE0))
        else:
            chars.append(ch)
    text = ''.join(chars)
    text = text.replace('-', '').replace('－', '')
    text = ''.join(text.split())
    return text.upper()