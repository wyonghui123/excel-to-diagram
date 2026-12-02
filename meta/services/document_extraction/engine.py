# -*- coding: utf-8 -*-
"""解析引擎注册表与调度（T1 收口）。

通道 → 引擎（名称 + 版本 + 解析函数）。队列在入队时读取 engine/version，
解析在子进程内只调用 `parse()`，禁止在此写库。
"""

from dataclasses import dataclass
from typing import Callable, Optional

from meta.services.document_extraction import classifier
from meta.services.document_extraction import constants as C
from meta.services.document_extraction import router
from meta.services.document_extraction.parsers import base, ocr_cn, ofd_cn, pdf_text, xml_cn
from meta.services.document_extraction.types import ParseResult


@dataclass(frozen=True)
class EngineSpec:
    name: str
    version: str
    channel: str
    parse: Callable[..., ParseResult]


ENGINES = {
    C.CHANNEL_XML: EngineSpec('xml_cn', xml_cn.VERSION, C.CHANNEL_XML, xml_cn.parse),
    C.CHANNEL_OFD: EngineSpec('ofd_cn', ofd_cn.VERSION, C.CHANNEL_OFD, ofd_cn.parse),
    C.CHANNEL_PDF_TEXT: EngineSpec('pdf_text', pdf_text.VERSION,
                                   C.CHANNEL_PDF_TEXT, pdf_text.parse),
    C.CHANNEL_OCR: EngineSpec('rapidocr', ocr_cn.VERSION, C.CHANNEL_OCR, ocr_cn.parse),
}


def get_engine(channel: str) -> EngineSpec:
    spec = ENGINES.get(channel)
    if spec is None:
        raise base.ParseError(C.ERROR_UNREADABLE, '未知解析通道: %s' % channel)
    return spec


def engine_name_for(channel: str) -> str:
    return get_engine(channel).name


def engine_version_for(channel: str) -> str:
    return get_engine(channel).version


def parse(channel: str, *, path: Optional[str] = None,
          data: Optional[bytes] = None, file_name: str = '') -> ParseResult:
    """按通道解析并完成票种/辖区推断。"""
    spec = get_engine(channel)
    if channel == C.CHANNEL_OCR:
        result = spec.parse(path, data=data, file_name=file_name)
    else:
        result = spec.parse(path, data=data)
    classifier.classify(result)
    return result


def probe(path: Optional[str] = None, *, data: Optional[bytes] = None,
          file_name: str = '', ocr_enabled: Optional[bool] = None):
    """入队前探测通道与引擎（不解析内容）。

    返回 (RouteDecision, EngineSpec)；即使探测到错误也返回可用引擎，
    由 worker 在解析阶段统一记录失败。
    """
    decision = router.route(path, data=data, file_name=file_name,
                            ocr_enabled=ocr_enabled)
    return decision, get_engine(decision.channel)


def parse_file(path: str, file_name: str = '', *,
               ocr_enabled: Optional[bool] = None) -> ParseResult:
    """路由 + 解析的便捷入口（worker 与测试共用）。"""
    decision = router.route(path, file_name=file_name, ocr_enabled=ocr_enabled)
    if decision.error_code:
        raise base.ParseError(decision.error_code, decision.error_message)
    result = parse(decision.channel, path=path, data=decision.data,
                   file_name=decision.member_name or file_name)
    result.raw['container'] = decision.container
    if decision.member_name:
        result.raw['member'] = decision.member_name
    if result.page_count is None:
        result.page_count = decision.page_count
    for warning in decision.warnings:
        if warning not in result.warnings:
            result.warnings.append(warning)
    return result