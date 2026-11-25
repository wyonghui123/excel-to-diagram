# -*- coding: utf-8 -*-
"""质量检验 schema 契约（spec §17.15.14 / T0-18..24 钉桩）。

用 generated_schema.sql 的真实 DDL 断言平台行为，避免「元数据写了但库没生效」：
  · 枚举 CHECK 拒绝非法值（T0-20）
  · 可空唯一键：多条 NULL 允许、重复值拒绝
  · FK restrict：被计划行引用的检验项不可删除
  · 审计物理列：created_at/created_by/updated_by，无 updated_at（T0-21）
  · 派生字段不落库：accepted_qty/rejected_qty/sampling_quantity（T0-22）
  · 唯一索引随表创建（T0-18）
"""

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.tests.shared.schema_subset import create_tables

TABLES = (
    'inspection_characteristics',
    'inspection_plans',
    'inspection_plan_lines',
    'inspections',
    'inspection_lines',
)

_INSPECTION_SQL = """
INSERT INTO inspections
  (inspection_no, inspection_type, source_doc_type, source_key, org_id,
   item_id, lot_qty, quality_status_before, scope_type, sample_size,
   active_scope_key, status)
VALUES (?, 'inventory', 'manual', ?, 1, 1, 10, 'unrestricted', 'batch', 10,
        ?, ?)
"""


def _connect(tmp_path, *, with_indexes=False, foreign_keys=False):
    conn = sqlite3.connect(str(tmp_path / 'quality_schema.db'))
    if foreign_keys:
        conn.execute('PRAGMA foreign_keys=ON')
    create_tables(conn, TABLES, with_indexes=with_indexes)
    conn.commit()
    return conn


def _inspection(conn, no, *, key=None, active_scope_key=None, status='pending'):
    conn.execute(_INSPECTION_SQL,
                 (no, key or ('test:' + no), active_scope_key, status))


def _columns(conn, table):
    return {row[1] for row in conn.execute(
        'PRAGMA table_info({0})'.format(table))}


def test_enum_check_rejects_invalid_status(tmp_path):
    conn = _connect(tmp_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            _inspection(conn, 'QIN-BAD', status='foo')

        _inspection(conn, 'QIN-1', status='pending')
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                'UPDATE inspections SET disposition=\'bar\' WHERE inspection_no=?',
                ('QIN-1',))
    finally:
        conn.close()


def test_nullable_unique_keys(tmp_path):
    conn = _connect(tmp_path)
    try:
        _inspection(conn, 'QIN-1')
        _inspection(conn, 'QIN-2')  # 两条 active_scope_key=NULL 允许
        _inspection(conn, 'QIN-3', active_scope_key='1|1|*|*|inventory')
        with pytest.raises(sqlite3.IntegrityError):
            _inspection(conn, 'QIN-4', active_scope_key='1|1|*|*|inventory')
        with pytest.raises(sqlite3.IntegrityError):
            _inspection(conn, 'QIN-2')

        conn.execute(
            'INSERT INTO inspection_plans (plan_no, name, inspection_type, org_id) '
            "VALUES ('QPL-1', 'P1', 'receiving', 1)")
        conn.execute(
            'INSERT INTO inspection_plans (plan_no, name, inspection_type, org_id) '
            "VALUES ('QPL-2', 'P2', 'receiving', 1)")
        conn.execute(
            'INSERT INTO inspection_plans '
            '(plan_no, name, inspection_type, org_id, approved_scope_key) '
            "VALUES ('QPL-3', 'P3', 'receiving', 1, 'k')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                'INSERT INTO inspection_plans '
                '(plan_no, name, inspection_type, org_id, approved_scope_key) '
                "VALUES ('QPL-4', 'P4', 'receiving', 1, 'k')")
    finally:
        conn.close()


def test_fk_restrict_blocks_referenced_characteristic(tmp_path):
    conn = _connect(tmp_path, foreign_keys=True)
    try:
        # 外键开启时父表必须存在（只建最小桩，不复制真实主数据）
        for stub in ('uoms', 'orgs', 'items', 'parties'):
            conn.execute(
                'CREATE TABLE IF NOT EXISTS {0} (id INTEGER PRIMARY KEY)'.format(stub))
        conn.execute('INSERT INTO orgs (id) VALUES (1)')
        conn.execute(
            'INSERT INTO inspection_characteristics (id, code, name, data_type) '
            "VALUES (1, 'CH-1', '尺寸', 'numeric')")
        conn.execute(
            'INSERT INTO inspection_plans (id, plan_no, name, inspection_type, org_id) '
            "VALUES (1, 'QPL-1', 'P1', 'receiving', 1)")
        conn.execute(
            'INSERT INTO inspection_plan_lines (plan_id, line_no, characteristic_id) '
            'VALUES (1, 10, 1)')
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute('DELETE FROM inspection_characteristics WHERE id=1')
    finally:
        conn.close()


def test_audit_columns_have_no_updated_at(tmp_path):
    """T0-21 结论：audit_aspect 只落 created_at/created_by/updated_by。"""
    conn = _connect(tmp_path)
    try:
        for table in ('inspections', 'inspection_plans',
                      'inspection_characteristics'):
            columns = _columns(conn, table)
            assert {'created_at', 'created_by', 'updated_by'} <= columns
            assert 'updated_at' not in columns, table
        lines = _columns(conn, 'inspection_lines')
        assert 'updated_at' not in lines
    finally:
        conn.close()


def test_derived_quantities_are_not_physical(tmp_path):
    """T0-22 结论：派生字段 db_column=null，不建物理列。"""
    conn = _connect(tmp_path)
    try:
        columns = _columns(conn, 'inspections')
        for name in ('accepted_qty', 'rejected_qty', 'sampling_quantity'):
            assert name not in columns, name
    finally:
        conn.close()


def test_unique_indexes_created_with_table(tmp_path):
    """T0-18 结论：schema 快照含索引，可随建表下发。"""
    conn = _connect(tmp_path, with_indexes=True)
    try:
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(inspections)')}
        assert {'uq_inspection_no', 'uq_inspection_source_key',
                'uq_inspection_active_scope'} <= indexes
    finally:
        conn.close()
