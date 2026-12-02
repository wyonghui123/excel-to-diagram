# -*- coding: utf-8 -*-
"""OCR 兜底通道（通道④，T1-7）：RapidOCR（ONNX Runtime，纯 CPU）。

扫描 PDF 先用 pypdfium2 栅格化，再整体识别；图片直接送引擎。
引擎与模型全部延迟加载：未安装时抛 extraction_no_text，不阻塞进程导入。
"""

import os
import re
import tempfile
from typing import List, Optional

from meta.services.document_extraction import constants as C
from meta.services.document_extraction.parsers import base
from meta.services.document_extraction.types import ParseResult

VERSION = '1.0.0'
CHANNEL = C.CHANNEL_OCR
RENDER_SCALE = 200 / 72
IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.webp', '.bmp')


def _engine():
    try:
        from rapidocr import RapidOCR
        return RapidOCR()
    except ImportError:
        pass
    try:
        from rapidocr_onnxruntime import RapidOCR
        return RapidOCR()
    except ImportError as exc:
        raise base.ParseError(C.ERROR_NO_TEXT,
                              'OCR 引擎未安装（rapidocr / onnxruntime）') from exc


def _run(engine, image):
    output = engine(image)
    rows = output[0] if isinstance(output, tuple) else output
    return rows or []


def _render_pdf(data: bytes):
    import numpy as np
    import pypdfium2 as pdfium
    document = pdfium.PdfDocument(data)
    page_count = len(document)
    page = document[0]
    bitmap = page.render(scale=RENDER_SCALE)
    array = np.asarray(bitmap.to_numpy())
    return array, page_count


def _load_image(path: Optional[str], data: Optional[bytes], file_name: str):
    import numpy as np
    if data is not None:
        suffix = os.path.splitext(file_name or '')[1] or '.png'
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as fp:
            fp.write(data)
            temp_path = fp.name
        try:
            from PIL import Image
            return np.asarray(Image.open(temp_path).convert('RGB')), 1
        finally:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
    from PIL import Image
    return np.asarray(Image.open(path).convert('RGB')), 1


def _box_bbox(box, width, height):
    if not box:
        return None
    xs = [float(point[0]) for point in box]
    ys = [float(point[1]) for point in box]
    return base.normalize_bbox(min(xs), min(ys), max(xs), max(ys), width, height)


def _locate(rows, value, width, height):
    digits = re.sub(r'[^0-9.]', '', str(value or ''))
    if not digits:
        return None
    for row in rows:
        text = str(row[1] if len(row) > 1 else '')
        if digits in re.sub(r'[^0-9.]', '', text):
            return _box_bbox(row[0], width, height)
    return None


def parse(path: Optional[str] = None, *, data: Optional[bytes] = None,
          file_name: str = '') -> ParseResult:
    if os.environ.get('EXTRACTION_OCR_ENABLED', '1') == '0':
        raise base.ParseError(C.ERROR_NO_TEXT, 'OCR 已禁用（EXTRACTION_OCR_ENABLED=0）')
    if data is None and path is None:
        raise base.ParseError(C.ERROR_UNREADABLE, '缺少图片/PDF 内容')
    if data is None:
        with open(path, 'rb') as fp:
            data = fp.read()

    is_pdf = data.startswith(b'%PDF')
    if is_pdf:
        try:
            image, page_count = _render_pdf(data)
        except ImportError as exc:
            raise base.ParseError(C.ERROR_NO_TEXT,
                                  'PDF 栅格化依赖缺失（pypdfium2/numpy）') from exc
    else:
        try:
            image, page_count = _load_image(path, data, file_name)
        except ImportError as exc:
            raise base.ParseError(C.ERROR_NO_TEXT,
                                  '图片读取依赖缺失（Pillow/numpy）') from exc

    rows = _run(_engine(), image)
    text = '\n'.join(str(row[1]) for row in rows if len(row) > 1 and row[1]).strip()
    if not text:
        raise base.ParseError(C.ERROR_NO_TEXT, 'OCR 未识别到文本')

    height, width = image.shape[0], image.shape[1]
    result = ParseResult(channel=CHANNEL, engine='rapidocr',
                         engine_version=VERSION, page_count=page_count)
    result.fields = base.extract_header_fields(
        text, C.CONFIDENCE_BY_CHANNEL[CHANNEL])
    for field in result.fields:
        field.bbox = _locate(rows, field.value, width, height)
    result.raw = {'pages': page_count, 'lines': len(rows)}
    present = {field.key for field in result.fields}
    for key in ('supplier_invoice_no', 'invoice_date', 'gross_amount'):
        if key not in present:
            base.append_warning(result, 'fields_missing:%s' % key)
    return result