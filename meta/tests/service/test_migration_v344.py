# -*- coding: utf-8 -*-
"""v344a / v344 迁移：质量检验 P0 物理列与种子。

覆盖:
  · v344a 幂等（第二次执行 SKIP），列/索引只建一次
  · v344 幂等（第二次执行 SKIP），各表行数不变
  · 枚举 / 编号 / 头类型 / 控制参数 / 权限 / 议题类型 / 菜单 终态正确
"""

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v344__quality_inspection_seed as v344
from meta.migrations import v344a__items_inspection_required as v344a
from meta.tests.shared.schema_subset import create_tables

TABLES = (
    'items',
    'enum_types',
    'enum_values',
    'number_sequences',
    'type_definitions',
    'permissions',
    'control_parameter_defs',
    'control_parameter_values',
    'case_types',
    'menus',
)


def _make_db(path):
    conn = sqlite3.connect(str(path))
    try:
        create_tables(conn, TABLES)
        conn.commit()
    finally:
        conn.close()


def _count(path, table):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
    finally:
        conn.close()


def _columns(path, table):
    conn = sqlite3.connect(str(path))
    try:
        return {row[1] for row in conn.execute(
            'PRAGMA table_info(%s)' % table).fetchall()}
    finally:
        conn.close()


def test_items_column_is_additive_and_idempotent(tmp_path):
    path = tmp_path / 'quality.db'
    _make_db(path)

    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "INSERT INTO items (id, code, name, item_type, item_group_id, base_uom) "
            "VALUES (1, 'IT-1', '既有物料', 'goods', 1, 1)")
        conn.commit()
    finally:
        conn.close()

    assert v344a.migrate(path) is True
    assert 'inspection_required' in _columns(path, 'items')
    assert v344a.migrate(path) is True
    assert v344a.verify(path) is True

    conn = sqlite3.connect(str(path))
    try:
        value = conn.execute(
            'SELECT inspection_required FROM items WHERE id=1').fetchone()[0]
        assert value == 0
        indexes = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND tbl_name='items'")}
        assert 'idx_items_inspection_required' in indexes
    finally:
        conn.close()


def test_seed_is_idempotent_and_complete(tmp_path):
    path = tmp_path / 'quality.db'
    _make_db(path)
    assert v344a.migrate(path) is True

    assert v344.migrate(path) is True
    first = {table: _count(path, table) for table in (
        'enum_types', 'enum_values', 'number_sequences', 'type_definitions',
        'permissions', 'control_parameter_defs', 'control_parameter_values',
        'case_types', 'menus')}

    assert v344.migrate(path) is True
    second = {table: _count(path, table) for table in first}
    assert second == first

    assert first['enum_types'] == 2
    assert first['enum_values'] == 6
    assert first['number_sequences'] == 2
    assert first['type_definitions'] == 2
    assert first['permissions'] == 9
    assert first['control_parameter_defs'] == 2
    assert first['control_parameter_values'] == 2
    assert first['case_types'] == 1
    assert first['menus'] == 3
    assert v344.verify(path) is True


def test_seed_rows_match_spec(tmp_path):
    path = tmp_path / 'quality.db'
    _make_db(path)
    assert v344a.migrate(path) is True
    assert v344.migrate(path) is True

    conn = sqlite3.connect(str(path))
    try:
        params = dict(conn.execute(
            'SELECT code, enum_type_id FROM control_parameter_defs').fetchall())
        assert params == {
            'quality.inspection.mode': 'quality_inspection_mode',
            'quality.inspection.no_plan_policy': 'quality_no_plan_policy',
        }
        defaults = dict(conn.execute(
            'SELECT d.code, v.value FROM control_parameter_values v '
            'JOIN control_parameter_defs d ON d.id = v.control_parameter_id'
        ).fetchall())
        assert defaults == {
            'quality.inspection.mode': 'inherit',
            'quality.inspection.no_plan_policy': 'block',
        }
        header_types = dict(conn.execute(
            'SELECT code, number_sequence_id FROM type_definitions '
            "WHERE scope_bo='quality_inspection'").fetchall())
        assert set(header_types) == {'QPL_STD', 'QIN_STD'}
        assert all(v is not None for v in header_types.values())
        paths = {row[0] for row in conn.execute('SELECT menu_path FROM menus')}
        assert paths == {'/quality/characteristics', '/quality/inspection-plans',
                         '/quality/inspections'}
        assert conn.execute(
            "SELECT COUNT(*) FROM permissions WHERE code LIKE 'quality_%'"
        ).fetchone()[0] == 9
        assert conn.execute(
            "SELECT source_object_types FROM case_types WHERE code='QUALITY'"
        ).fetchone()[0].find('inspection') > 0
    finally:
        conn.close()


def test_verify_rejects_missing_schema(tmp_path):
    path = tmp_path / 'empty.db'
    sqlite3.connect(str(path)).close()
    assert v344.verify(path) is False
