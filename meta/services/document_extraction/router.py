# -*- coding: utf-8 -*-
"""通道路由（T1-2）：魔数 → 容器 → PDF 文本层 → 通道决策。

禁止仅凭扩展名选通道（扫描 PDF 常被改名）。本模块只做决策，不解析字段。
"""

import io
import os
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from meta.services.document_extraction import archive
from meta.services.document_extraction import constants as C
from meta.services.document_extraction import gate

MIN_TEXT_CHARS = 50
TEXT_ANCHORS = ('发票', '价税合计', '发票号码', 'INVOICE', 'Total')
PDF_PROBE_PAGES = 3
HEAD_BYTES = 8192


@dataclass
class RouteDecision:
    channel: str
    container: str = 'single'          # single | ofd | zip
    member_name: Optional[str] = None
    data: Optional[bytes] = None       # zip 成员内容（container=zip 时有值）
    page_count: Optional[int] = None
    error_code: Optional[str] = None
    error_message: str = ''
    warnings: List[str] = field(default_factory=list)


def _read_head(path: Optional[str], data: Optional[bytes]) -> bytes:
    if data is not None:
        return bytes(data[:HEAD_BYTES])
    with open(path, 'rb') as fp:
        return fp.read(HEAD_BYTES)


def _read_all(path: Optional[str], data: Optional[bytes]) -> bytes:
    if data is not None:
        return bytes(data)
    with open(path, 'rb') as fp:
        return fp.read()


def sniff(head: bytes) -> str:
    """返回 zip | pdf | xml | image | unknown。"""
    if not head:
        return 'unknown'
    if head.startswith(b'PK'):
        return 'zip'
    if head.startswith(b'%PDF'):
        return 'pdf'
    if gate.looks_like_xml(head):
        return 'xml'
    if head.startswith(b'\xff\xd8\xff') or head.startswith(b'\x89PNG'):
        return 'image'
    if head.startswith(b'RIFF') and head[8:12] == b'WEBP':
        return 'image'
    return 'unknown'


def _pdf_info(source) -> Tuple[Optional[int], bool]:
    """返回 (page_count, has_text_layer)。缺 pdfplumber 时按无文本层处理。"""
    try:
        import pdfplumber
    except ImportError:
        return None, False
    try:
        with pdfplumber.open(source) as doc:
            pages = doc.pages
            page_count = len(pages)
            text = ''.join((p.extract_text() or '')
                           for p in pages[:PDF_PROBE_PAGES])
    except Exception:
        return None, False
    has_text = len(text.strip()) >= MIN_TEXT_CHARS and any(
        anchor in text for anchor in TEXT_ANCHORS)
    return page_count, has_text


def _pdf_channel(source, max_pages: int,
                 warnings: List[str]) -> Tuple[Optional[str], Optional[int]]:
    page_count, has_text = _pdf_info(source)
    if page_count is not None and page_count > max_pages:
        return C.ERROR_PDF_PAGE_LIMIT, page_count
    if has_text:
        return C.CHANNEL_PDF_TEXT, page_count
    warnings.append('pdf_no_text_layer')
    return C.CHANNEL_OCR, page_count


def route(path: Optional[str] = None, *, data: Optional[bytes] = None,
          file_name: str = '', ocr_enabled: Optional[bool] = None,
          max_pages: int = 20) -> RouteDecision:
    if path is None and data is None:
        raise ValueError('route 需要 path 或 data')
    if ocr_enabled is None:
        ocr_enabled = os.environ.get('EXTRACTION_OCR_ENABLED', '1') != '0'
    head = _read_head(path, data)
    ext = os.path.splitext(file_name or path or '')[1].lower().lstrip('.')
    kind = sniff(head)
    warnings: List[str] = []

    if kind == 'zip':
        source = data if data is not None else path
        try:
            is_ofd = ext == 'ofd' or archive.has_ofd_marker(source)
            if is_ofd:
                return RouteDecision(channel=C.CHANNEL_OFD, container='ofd',
                                     data=_read_all(path, data))
            member = archive.extract_first(source)
        except archive.ArchiveError as exc:
            return RouteDecision(channel=C.CHANNEL_XML, container='zip',
                                 error_code=exc.code,
                                 error_message=exc.message)
        if member.kind == 'xml':
            if not gate.looks_like_xml(member.data):
                return RouteDecision(channel=C.CHANNEL_XML, container='zip',
                                     member_name=member.name,
                                     error_code=C.ERROR_BAD_XML,
                                     error_message='凭证包内 XML 内容非法')
            return RouteDecision(channel=C.CHANNEL_XML, container='zip',
                                 member_name=member.name, data=member.data)
        if member.kind == 'ofd':
            return RouteDecision(channel=C.CHANNEL_OFD, container='zip',
                                 member_name=member.name, data=member.data)
        channel, page_count = _pdf_channel(io.BytesIO(member.data), max_pages,
                                           warnings)
        return RouteDecision(channel=channel or C.CHANNEL_OCR, container='zip',
                             member_name=member.name, data=member.data,
                             page_count=page_count, warnings=warnings,
                             error_code=(channel
                                         if channel == C.ERROR_PDF_PAGE_LIMIT
                                         else None))

    if kind == 'pdf':
        source = data if data is not None else path
        channel, page_count = _pdf_channel(source, max_pages, warnings)
        return RouteDecision(channel=channel or C.CHANNEL_OCR, container='single',
                             page_count=page_count, warnings=warnings,
                             error_code=(channel
                                         if channel == C.ERROR_PDF_PAGE_LIMIT
                                         else None))

    if kind == 'xml':
        return RouteDecision(channel=C.CHANNEL_XML, warnings=warnings)

    if kind == 'image':
        if not ocr_enabled:
            warnings.append('ocr_disabled')
        return RouteDecision(channel=C.CHANNEL_OCR, warnings=warnings)

    return RouteDecision(channel=C.CHANNEL_XML,
                         error_code=C.ERROR_UNREADABLE,
                         error_message='无法识别文件类型（魔数探测失败）')