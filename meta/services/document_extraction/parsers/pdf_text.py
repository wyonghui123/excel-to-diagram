# -*- coding: utf-8 -*-
"""PDF 文本层解析（通道②，T1-6）。

只处理带文本层的 PDF；扫描件由 router 分流到 OCR，不在本解析器降级。
字段置信度 0.95，坐标按词框归一化。
"""

import io
import re
from typing import Optional, Tuple

from meta.services.document_extraction import constants as C
from meta.services.document_extraction.parsers import base
from meta.services.document_extraction.types import ParseResult

VERSION = '1.0.0'
CHANNEL = C.CHANNEL_PDF_TEXT
MAX_PAGES = 20
BBOX_SCAN_PAGES = 2


def _open_pdf(path: Optional[str], data: Optional[bytes]):
    import pdfplumber
    if data is not None:
        return pdfplumber.open(io.BytesIO(data))
    return pdfplumber.open(path)


def _locate(pages, value) -> Tuple[Optional[tuple], Optional[int]]:
    digits = re.sub(r'[^0-9.]', '', str(value or ''))
    if not digits:
        return None, None
    for page in pages[:BBOX_SCAN_PAGES]:
        for word in page.extract_words():
            text_digits = re.sub(r'[^0-9.]', '', word.get('text', ''))
            if digits and digits in text_digits:
                bbox = base.normalize_bbox(word['x0'], word['top'],
                                           word['x1'], word['bottom'],
                                           page.width, page.height)
                return bbox, page.page_number
    return None, None


def parse(path: Optional[str] = None, *, data: Optional[bytes] = None) -> ParseResult:
    try:
        document = _open_pdf(path, data)
    except ImportError as exc:
        raise base.ParseError(C.ERROR_NO_TEXT, '缺少 pdfplumber 依赖') from exc
    except Exception as exc:
        raise base.ParseError(C.ERROR_UNREADABLE, 'PDF 打开失败: %s' % exc) from exc

    with document as doc:
        pages = doc.pages
        if len(pages) > MAX_PAGES:
            raise base.ParseError(C.ERROR_PDF_PAGE_LIMIT,
                                  'PDF 页数 %d 超过上限 %d' % (len(pages), MAX_PAGES))
        texts = [(page.extract_text() or '') for page in pages]
        text = '\n'.join(texts).strip()
        if not text:
            raise base.ParseError(C.ERROR_NO_TEXT, 'PDF 无可提取文本层')
        result = ParseResult(channel=CHANNEL, engine='pdf_text',
                             engine_version=VERSION, page_count=len(pages))
        result.fields = base.extract_header_fields(
            text, C.CONFIDENCE_BY_CHANNEL[CHANNEL])
        for field in result.fields:
            bbox, page_no = _locate(pages, field.value)
            if bbox:
                field.bbox = bbox
                field.page_no = page_no

    result.raw = {'pages': result.page_count}
    present = {field.key for field in result.fields}
    for key in ('supplier_invoice_no', 'invoice_date', 'gross_amount'):
        if key not in present:
            base.append_warning(result, 'fields_missing:%s' % key)
    return result