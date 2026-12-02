# -*- coding: utf-8 -*-
"""OCR 兜底通道（T1-7）：禁用开关与依赖缺失时的降级行为。"""

import pytest

from meta.services.document_extraction import constants as C
from meta.services.document_extraction.parsers import base, ocr_cn
from meta.tests.service import extraction_fixtures as fx


def _engine_available() -> bool:
    try:
        import rapidocr  # noqa: F401
        return True
    except ImportError:
        pass
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def test_ocr_disabled_raises(monkeypatch):
    monkeypatch.setenv('EXTRACTION_OCR_ENABLED', '0')
    with pytest.raises(base.ParseError) as exc:
        ocr_cn.parse(data=fx.jpg_bytes(), file_name='photo.jpg')
    assert exc.value.error_code == C.ERROR_NO_TEXT
    assert 'disabled' in str(exc.value).lower() or '禁用' in str(exc.value)


@pytest.mark.skipif(not _engine_available(), reason='OCR 引擎未安装')
def test_ocr_image_extracts_fields(monkeypatch):
    monkeypatch.setenv('EXTRACTION_OCR_ENABLED', '1')
    result = ocr_cn.parse(data=fx.jpg_bytes(), file_name='photo.jpg')
    assert result.channel == C.CHANNEL_OCR
    assert result.engine == 'rapidocr'