# -*- coding: utf-8 -*-
"""[P1 2026-11-24] table_const 闸门：服务层表名字面量只能在基线内。"""
import pytest

pytestmark = pytest.mark.unit

from meta.tools.platform_check import ERROR, collect_table_const


def _write_service(root, name, content):
    services = root / 'services'
    services.mkdir(parents=True, exist_ok=True)
    (services / name).write_text(content, encoding='utf-8')


def test_literal_table_constant_is_error(tmp_path):
    _write_service(tmp_path, 'demo_service.py', "DEMO_TABLE = 'demo_rows'\n")

    issues = collect_table_const(tmp_path)

    assert [item['item'] for item in issues] == ['DEMO_TABLE']
    assert issues[0]['level'] == ERROR
    assert issues[0]['mechanism'] == 'table_const'


def test_resolver_table_constant_is_allowed(tmp_path):
    _write_service(
        tmp_path, 'demo_service.py',
        "from meta.core.metadata_resolver import MetadataResolver\n"
        "DEMO_TABLE = MetadataResolver.get_table_name('demo') or 'demo_rows'\n")

    assert collect_table_const(tmp_path) == []


def test_non_table_assignment_is_ignored(tmp_path):
    _write_service(tmp_path, 'demo_service.py', "DEMO_TABLE_NAME = 'x'\nTABLE = 'y'\n")

    assert collect_table_const(tmp_path) == []
