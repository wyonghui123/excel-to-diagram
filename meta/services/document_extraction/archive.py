# -*- coding: utf-8 -*-
"""ZIP 电子凭证包安全解包（T1-3）。

防护：路径穿越 / 绝对路径 / 符号链接 / 成员数超限 / 单成员超限 / 解压炸弹。
只解出「第一个可解析件」，不做全量落盘。
"""

import io
import os
import zipfile
from dataclasses import dataclass
from typing import List, Optional, Tuple

MAX_MEMBERS = 50
MAX_MEMBER_BYTES = 50 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED = 100 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100

PREFERRED_KINDS = ('xml', 'ofd', 'pdf')
KIND_EXTENSIONS = {
    'xml': ('.xml',),
    'ofd': ('.ofd',),
    'pdf': ('.pdf',),
}


class ArchiveError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class ArchiveMember:
    name: str
    data: bytes
    kind: str


def _open(source):
    if isinstance(source, (bytes, bytearray)):
        return zipfile.ZipFile(io.BytesIO(bytes(source)))
    return zipfile.ZipFile(source)


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    return ((info.external_attr >> 16) & 0o170000) == 0o120000


def _bad_name(name: str) -> bool:
    normalized = (name or '').replace('\\', '/')
    if not normalized or normalized.startswith('/'):
        return True
    if len(normalized) > 1 and normalized[1] == ':':      # C:\...
        return True
    parts = [p for p in normalized.split('/') if p not in ('', '.')]
    return any(part == '..' for part in parts)


def _validate(zf: zipfile.ZipFile) -> List[zipfile.ZipInfo]:
    infos = zf.infolist()
    if len(infos) > MAX_MEMBERS:
        raise ArchiveError('archive_too_many_members',
                           '压缩包成员数 %d 超过上限 %d'
                           % (len(infos), MAX_MEMBERS))
    total_size = 0
    total_compressed = 0
    for info in infos:
        if _bad_name(info.filename):
            raise ArchiveError('archive_path_traversal',
                               '压缩包含非法路径: %s' % info.filename)
        if _is_symlink(info):
            raise ArchiveError('archive_symlink',
                               '压缩包含符号链接: %s' % info.filename)
        if info.is_dir():
            continue
        if info.file_size > MAX_MEMBER_BYTES:
            raise ArchiveError('archive_member_too_large',
                               '成员 %s 解压后超过 %d MB'
                               % (info.filename, MAX_MEMBER_BYTES // 1024 // 1024))
        total_size += info.file_size
        total_compressed += info.compress_size
    if total_size > MAX_TOTAL_UNCOMPRESSED:
        raise ArchiveError('archive_too_large',
                           '解压总量超过 %d MB'
                           % (MAX_TOTAL_UNCOMPRESSED // 1024 // 1024))
    if (total_compressed > 0 and total_size > 1024 * 1024
            and total_size / total_compressed > MAX_COMPRESSION_RATIO):
        raise ArchiveError('archive_bomb',
                           '压缩比超过 %d，疑似解压炸弹' % MAX_COMPRESSION_RATIO)
    return infos


def _kind_of(name: str) -> Optional[str]:
    lowered = (name or '').lower()
    for kind, exts in KIND_EXTENSIONS.items():
        if lowered.endswith(exts):
            return kind
    return None


def _candidates(infos: List[zipfile.ZipInfo]) -> List[Tuple[int, str, str]]:
    rows = []
    for info in infos:
        if info.is_dir():
            continue
        name = info.filename.replace('\\', '/')
        if name.startswith('__MACOSX/') or '/.' in '/' + name:
            continue
        kind = _kind_of(name)
        if not kind:
            continue
        rows.append((PREFERRED_KINDS.index(kind), name, kind))
    rows.sort(key=lambda r: (r[0], r[1]))
    return rows


def has_ofd_marker(source) -> bool:
    """ZIP 根目录存在 OFD.xml 即视为 OFD 容器。"""
    try:
        with _open(source) as zf:
            return any(info.filename.replace('\\', '/').lstrip('./') == 'OFD.xml'
                       for info in zf.infolist())
    except zipfile.BadZipFile:
        return False


def extract_first(source) -> ArchiveMember:
    """按 XML → OFD → PDF 取第一个可解析成员。"""
    try:
        with _open(source) as zf:
            infos = _validate(zf)
            candidates = _candidates(infos)
            if not candidates:
                raise ArchiveError('archive_no_supported_member',
                                   '压缩包内无可解析的 XML/OFD/PDF 文件')
            _, name, kind = candidates[0]
            data = zf.read(name)
    except zipfile.BadZipFile as exc:
        raise ArchiveError('archive_invalid',
                           '压缩包损坏或不是 ZIP: %s' % exc) from exc
    if len(data) > MAX_MEMBER_BYTES:
        raise ArchiveError('archive_member_too_large',
                           '成员 %s 解压后超过上限' % name)
    return ArchiveMember(name=name, data=data, kind=kind)


def member_extension(name: str) -> str:
    return os.path.splitext(name or '')[1].lower().lstrip('.')