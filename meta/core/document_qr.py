# -*- coding: utf-8 -*-
"""二维码（通用 L0）：URL → 内联 SVG。

口径（spec §5.3）:
- 纯 Python 依赖 ``qrcode``（无二进制），SVG 由 ``SvgPathImage`` 生成；
- 返回值可直接内联进 HTML，不引用任何外部资源（无外链）；
- ``qrcode`` 缺失时降级返回空串并记 warning，调用方省略二维码、不阻断出证。
"""

from __future__ import annotations

import io
import logging
import re

logger = logging.getLogger(__name__)

_XML_DECL = re.compile(r'^\s*<\?xml[^>]*\?>\s*', re.IGNORECASE)


def svg_for_url(url: str, *, box_size: int = 4, border: int = 1) -> str:
    """把 URL 编码为内联 ``<svg>`` 文本；空 URL 返回空串。"""
    text = (url or '').strip()
    if not text:
        return ''
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:  # 依赖缺失不阻断出证，由调用方省略二维码
        logger.warning('[document_qr] qrcode 未安装，跳过二维码: %s', text)
        return ''

    image = qrcode.make(
        text,
        image_factory=qrcode.image.svg.SvgPathImage,
        box_size=box_size,
        border=border,
    )
    buffer = io.BytesIO()
    image.save(buffer)
    svg = buffer.getvalue().decode('utf-8')
    return _XML_DECL.sub('', svg).strip()


__all__ = ['svg_for_url']