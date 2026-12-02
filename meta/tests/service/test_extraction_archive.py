# -*- coding: utf-8 -*-
"""ZIP 电子凭证包安全解包：路径穿越 / 符号链接 / 数量 / 解压炸弹（T1-3）。"""

import pytest

from meta.services.document_extraction import archive, router
from meta.tests.service import extraction_fixtures as fx


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


def test_extract_first_prefers_xml(tmp_path):
    data = fx.zip_bytes({'a.pdf': b'%PDF-1.4', 'b.xml': b'<EInvoice/>'})
    path = _write(tmp_path, 'package.zip', data)
    member = archive.extract_first(path)
    assert member.name == 'b.xml'
    assert member.kind == 'xml'
    assert member.data == b'<EInvoice/>'


def test_reject_path_traversal(tmp_path):
    data = fx.zip_bytes({'../evil.xml': b'<x/>'})
    path = _write(tmp_path, 'evil.zip', data)
    with pytest.raises(archive.ArchiveError) as exc:
        archive.extract_first(path)
    assert exc.value.code == 'archive_path_traversal'


def test_reject_too_many_members(tmp_path):
    data = fx.zip_bytes({'f%d.xml' % i: b'<x/>' for i in range(archive.MAX_MEMBERS + 1)})
    path = _write(tmp_path, 'many.zip', data)
    with pytest.raises(archive.ArchiveError) as exc:
        archive.extract_first(path)
    assert exc.value.code == 'archive_too_many_members'


def test_reject_compression_bomb(tmp_path):
    data = fx.zip_bytes({'big.xml': b'A' * (2 * 1024 * 1024)})
    path = _write(tmp_path, 'bomb.zip', data)
    with pytest.raises(archive.ArchiveError) as exc:
        archive.extract_first(path)
    assert exc.value.code == 'archive_bomb'


def test_reject_no_supported_member(tmp_path):
    data = fx.zip_bytes({'readme.txt': b'hello'})
    path = _write(tmp_path, 'plain.zip', data)
    with pytest.raises(archive.ArchiveError) as exc:
        archive.extract_first(path)
    assert exc.value.code == 'archive_no_supported_member'


def test_router_reports_archive_error(tmp_path):
    data = fx.zip_bytes({'readme.txt': b'hello'})
    path = _write(tmp_path, 'plain.zip', data)
    decision = router.route(path, file_name='plain.zip')
    assert decision.error_code == 'archive_no_supported_member'