# -*- coding: utf-8 -*-
"""OFD 直解（通道③，T1-5）：ZIP + XML 文本块。

OFD 是 ZIP 容器，页码在 Doc_*/Pages/Page_*/Content.xml；文本落在
ofd:TextCode（X/Y 为版式坐标）。本解析器只做文本块聚合 + 标签抽取，
置信度 0.95。
"""

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import List, Optional, Tuple

from meta.services.document_extraction import constants as C
from meta.services.document_extraction import gate
from meta.services.document_extraction.parsers import base
from meta.services.document_extraction.types import ParseResult

VERSION = '1.0.0'
CHANNEL = C.CHANNEL_OFD

PAGE_PATTERN = re.compile(r'(?:^|/)(?:Doc_\d+/)?Pages/Page_(\d+)/Content\.xml$',
                          re.IGNORECASE)
DEFAULT_PAGE_SIZE = (210.0, 297.0)


def _local(tag: str) -> str:
    return str(tag or '').split('}')[-1]


def _open(source):
    if isinstance(source, (bytes, bytearray)):
        return zipfile.ZipFile(io.BytesIO(bytes(source)))
    return zipfile.ZipFile(source)


def _page_entries(zf: zipfile.ZipFile) -> List[str]:
    entries = []
    for name in zf.namelist():
        normalized = name.replace('\\', '/')
        if PAGE_PATTERN.search(normalized):
            entries.append(normalized)
    if not entries:
        entries = [n for n in zf.namelist()
                   if n.replace('\\', '/').endswith('/Content.xml')
                   or n == 'Content.xml']
    return sorted(entries)


def _page_size(root) -> Tuple[float, float]:
    for element in root.iter():
        if _local(element.tag) == 'PhysicalBox':
            parts = (element.text or '').split()
            if len(parts) >= 4:
                try:
                    width = float(parts[2]) - float(parts[0])
                    height = float(parts[3]) - float(parts[1])
                    if width > 0 and height > 0:
                        return width, height
                except ValueError:
                    pass
    return DEFAULT_PAGE_SIZE


def _text_codes(root) -> List[Tuple[str, float, float, float, float]]:
    rows = []

    def _boundary(node) -> Tuple[float, float]:
        parts = (node.get('Boundary') or '').split()
        if len(parts) == 4:
            try:
                return float(parts[2]), float(parts[3])
            except ValueError:
                pass
        return 0.0, 0.0

    for obj in root.iter():
        if _local(obj.tag) != 'TextObject':
            continue
        width, height = _boundary(obj)
        for code in obj.iter():
            if _local(code.tag) != 'TextCode':
                continue
            text = (code.text or '').strip()
            if not text:
                continue
            try:
                x = float(code.get('X', 0) or 0)
                y = float(code.get('Y', 0) or 0)
            except ValueError:
                x, y = 0.0, 0.0
            rows.append((text, x, y, width, height))
    if rows:
        return rows
    # 兜底：无 TextObject 包裹的 TextCode
    for element in root.iter():
        if _local(element.tag) != 'TextCode':
            continue
        text = (element.text or '').strip()
        if not text:
            continue
        try:
            x = float(element.get('X', 0) or 0)
            y = float(element.get('Y', 0) or 0)
        except ValueError:
            x, y = 0.0, 0.0
        rows.append((text, x, y, 0.0, 0.0))
    return rows


def _locate(codes, value, page_size):
    digits = re.sub(r'[^0-9.]', '', str(value or ''))
    if not digits:
        return None
    for text, x, y, width, height in codes:
        if digits in re.sub(r'[^0-9.]', '', text):
            return base.normalize_bbox(x, y, x + width, y + height,
                                       page_size[0], page_size[1])
    return None


def parse(path: Optional[str] = None, *, data: Optional[bytes] = None) -> ParseResult:
    source = data if data is not None else path
    if source is None:
        raise base.ParseError(C.ERROR_UNREADABLE, '缺少 OFD 内容')
    try:
        with _open(source) as zf:
            pages = _page_entries(zf)
            if not pages:
                raise base.ParseError(C.ERROR_BAD_XML, 'OFD 缺少 Content.xml')
            page_texts = []
            page_codes = []
            page_sizes = []
            for name in pages:
                payload = zf.read(name)
                try:
                    gate.assert_xml_safe(payload)
                except gate.GateError as exc:
                    raise base.ParseError(C.ERROR_BAD_XML, exc.message) from exc
                try:
                    root = ET.fromstring(payload)
                except ET.ParseError as exc:
                    raise base.ParseError(C.ERROR_BAD_XML,
                                          'OFD 页面 XML 解析失败: %s' % exc) from exc
                size = _page_size(root)
                codes = _text_codes(root)
                page_sizes.append(size)
                page_codes.append(codes)
                page_texts.append(' '.join(code[0] for code in codes))
    except zipfile.BadZipFile as exc:
        raise base.ParseError(C.ERROR_BAD_XML, 'OFD 容器损坏: %s' % exc) from exc

    text = '\n'.join(page_texts).strip()
    if not text:
        raise base.ParseError(C.ERROR_NO_TEXT, 'OFD 无可提取文本')

    result = ParseResult(channel=CHANNEL, engine='ofd_cn',
                         engine_version=VERSION, page_count=len(pages))
    result.fields = base.extract_header_fields(text, C.CONFIDENCE_BY_CHANNEL[CHANNEL])
    # 坐标回填：按值在文本块中的首次出现定位（仅第 1 页）
    for field in result.fields:
        if field.line_no == 0 and field.bbox is None:
            field.bbox = _locate(page_codes[0] if page_codes else [], field.value,
                                 page_sizes[0] if page_sizes else DEFAULT_PAGE_SIZE)
    result.raw = {'pages': len(pages)}
    present = {field.key for field in result.fields}
    for key in ('supplier_invoice_no', 'invoice_date', 'gross_amount'):
        if key not in present:
            base.append_warning(result, 'fields_missing:%s' % key)
    return result