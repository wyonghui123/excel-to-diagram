# -*- coding: utf-8 -*-
"""上传候选判定与内容防护（T1-1）。

只回答两件事：
1. 某分类是否允许某扩展名上传（发票分类对 .xml/.ofd/.zip 的显式例外）；
2. 上传内容是否与扩展名相符，并拒绝 XML DTD / 外部实体（XXE）。

通道选择见 router.py，字段解析见 parsers/*；本模块不读库、不解析业务字段。
"""

XML_EXTENSIONS = frozenset({'xml'})
CONTAINER_EXTENSIONS = frozenset({'ofd', 'zip'})
PDF_EXTENSIONS = frozenset({'pdf'})
IMAGE_EXTENSIONS = frozenset({'jpg', 'jpeg', 'png', 'webp'})

# 发票分类（attachment_category）允许的扩展名；BLOCKED_EXTENSIONS 的显式例外
INVOICE_CATEGORY = 'invoice_image'
EXTRACTION_CATEGORIES = frozenset({INVOICE_CATEGORY})
INVOICE_EXTENSIONS = frozenset(
    XML_EXTENSIONS | CONTAINER_EXTENSIONS | PDF_EXTENSIONS | IMAGE_EXTENSIONS)

MAGIC_HEAD = {
    'pdf': (b'%PDF',),
    'jpg': (b'\xff\xd8\xff',),
    'jpeg': (b'\xff\xd8\xff',),
    'png': (b'\x89PNG',),
    'webp': (b'RIFF',),
    'ofd': (b'PK\x03\x04',),
    'zip': (b'PK\x03\x04',),
}

XML_MIME = 'application/xml'
OFD_MIME = 'application/ofd'

_XML_PREFIXES = (b'<?xml', b'<')
_DTD_MARKERS = (b'<!doctype', b'<!entity')


class GateError(ValueError):
    """静态内容校验失败（由上传服务转换为 AttachmentError）。"""

    def __init__(self, code: str, message: str, status: int = 400):
        self.code = code
        self.message = message
        self.status = status
        super().__init__(message)


def is_extraction_category(category: str) -> bool:
    return category in EXTRACTION_CATEGORIES


def allows_extension(ext: str, category: str) -> bool:
    """发票分类才放行 XML / OFD / ZIP；其他分类沿用全局黑名单。"""
    return is_extraction_category(category) and ext in INVOICE_EXTENSIONS


def mime_for(ext: str) -> str:
    if ext == 'xml':
        return XML_MIME
    if ext == 'ofd':
        return OFD_MIME
    return 'application/octet-stream'


def looks_like_xml(head: bytes) -> bool:
    data = (head or b'').lstrip(b'\xef\xbb\xbf').lstrip()
    if not data:
        return False
    if any(data.startswith(prefix) for prefix in _XML_PREFIXES):
        return True
    # <?xml 前可能有 BOM/空白，已处理；再兜底大小写
    return data[:5].lower() == b'<?xml'


def assert_xml_safe(data) -> None:
    """拒绝含 DOCTYPE / 实体声明的 XML（防 XXE / 外部实体）。"""
    raw = data.encode('utf-8', 'ignore') if isinstance(data, str) else (data or b'')
    lowered = raw.lower()
    for marker in _DTD_MARKERS:
        if marker in lowered:
            raise GateError('attachment_invalid_mime',
                            'XML 含 DTD/实体声明，已按安全策略拒绝')


def assert_content(head: bytes, ext: str, category: str) -> None:
    """发票分类的内容一致性校验；其他分类由上传服务沿用原逻辑。"""
    if not is_extraction_category(category) or ext not in INVOICE_EXTENSIONS:
        return
    if ext == 'xml':
        if not looks_like_xml(head):
            raise GateError('attachment_invalid_mime',
                            '文件内容不是合法 XML，与扩展名 .xml 不匹配')
        assert_xml_safe(head[:8192])
        return
    prefixes = MAGIC_HEAD.get(ext)
    if prefixes and not any((head or b'').startswith(p) for p in prefixes):
        raise GateError('attachment_invalid_mime',
                        '文件内容与扩展名 .%s 不匹配' % ext)