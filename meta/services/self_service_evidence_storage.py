# -*- coding: utf-8 -*-
"""[HCM 自助门户 P1-K5] 证据扫描件上传（仅传输，不产生业务行）。

布局: ``<root>/self/<tenant>/<party>/<yyyymm>/<uuid32>.<ext>``
约束:
  - 扩展名白名单 pdf/jpg/jpeg/png；
  - ≤10MB（流式计数，超限立即中止并清理半成品）；
  - ``evidence_ref`` 归属校验：``self/`` 键必须与当前租户 + 员工一致；
    P0 平台附件键（``attachments/...``）保持兼容（内容寻址 + 附件平台鉴权）。
"""

import logging
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from meta.core.tenant_context import current_tenant_id
from meta.services.attachment_storage import storage_root

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = frozenset({'pdf', 'jpg', 'jpeg', 'png'})
MAX_EVIDENCE_BYTES = 10 * 1024 * 1024
CHUNK = 1024 * 1024

_SELF_KEY_RE = re.compile(
    r'^self/(\d+)/(\d+)/(\d{6})/([0-9a-f]{32})\.([a-z0-9]+)$')


class EvidenceUploadError(Exception):
    """上传校验失败（API 层映射为统一错误信封）。"""

    def __init__(self, message: str, code: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


def _extension(filename: Optional[str]) -> str:
    name = str(filename or '').strip().replace('\\', '/').rsplit('/', 1)[-1]
    if '.' not in name:
        return ''
    return name.rsplit('.', 1)[-1].strip().lower()


def store_evidence(stream, *, party_id: int, original_filename: str = '',
                   tenant_id: Optional[int] = None) -> str:
    """流式写入证据文件，返回 ``storage_key``。不写 DB、不发事件。"""
    ext = _extension(original_filename)
    if ext not in ALLOWED_EXTENSIONS:
        raise EvidenceUploadError(
            '仅支持 %s 格式' % ' / '.join(sorted(ALLOWED_EXTENSIONS)),
            'SELF_FILE_TYPE', 400)

    tid = int(tenant_id) if tenant_id is not None else int(current_tenant_id())
    pid = int(party_id)
    key = 'self/%d/%d/%s/%s.%s' % (
        tid, pid, datetime.now().strftime('%Y%m'), uuid.uuid4().hex, ext)

    root = Path(storage_root()).resolve()
    path = (root / key).resolve()
    if not path.is_relative_to(root):
        raise EvidenceUploadError('非法存储路径', 'SELF_STORAGE_INVALID', 400)
    path.parent.mkdir(parents=True, exist_ok=True)

    tmp = path.with_name(path.name + '.part')
    size = 0
    try:
        with open(tmp, 'wb') as handle:
            while True:
                buf = stream.read(CHUNK)
                if not buf:
                    break
                size += len(buf)
                if size > MAX_EVIDENCE_BYTES:
                    raise EvidenceUploadError(
                        '文件超过上限 10 MB', 'SELF_FILE_TOO_LARGE', 413)
                handle.write(buf)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise

    logger.info(
        '[self-service] evidence uploaded tenant=%s party=%s key=%s size=%d',
        tid, pid, key, size)
    return key


def evidence_ref_belongs_to(ref, tenant_id: int, party_id: int) -> bool:
    """``self/`` 键必须匹配当前租户/员工；其余平台附件键交给附件平台鉴权。"""
    text = str(ref or '').strip()
    if not text:
        return False
    match = _SELF_KEY_RE.match(text)
    if match is None:
        return not text.startswith('self/')
    return (int(match.group(1)) == int(tenant_id)
            and int(match.group(2)) == int(party_id))