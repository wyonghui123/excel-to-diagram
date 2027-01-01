# -*- coding: utf-8 -*-
"""主数据目标治理测试夹具：把原始 SQL 种子/读取集中在此，测试正文不出现 DML。"""
from __future__ import annotations

import json
from pathlib import Path

from meta.tests import test_db_support as _tds


def make_legacy_qualification_conn(tmp_path: Path):
    """构造 v672 迁移前的存量库（supplier_qualification + scope_map 参数）。"""
    conn = _tds.new_compat_conn('legacy.db', tmp_path=tmp_path)
    conn.execute('CREATE TABLE supplier_qualification '
                 '(id INTEGER PRIMARY KEY, category_id INTEGER)')
    conn.executemany(
        'INSERT INTO supplier_qualification (id, category_id) VALUES (?, ?)',
        [(1, 2), (2, 3), (3, 2), (4, 0), (5, None)])
    conn.execute('CREATE TABLE control_parameter_defs '
                 '(id INTEGER PRIMARY KEY, code TEXT, default_value TEXT)')
    conn.execute('CREATE TABLE control_parameter_values '
                 '(id INTEGER PRIMARY KEY, control_parameter_id INTEGER, value TEXT)')
    conn.execute(
        'INSERT INTO control_parameter_defs (id, code, default_value) VALUES (?, ?, ?)',
        (1, 'quality.qualification.scope_map',
         json.dumps({'groups': {'10': 1}, 'sites': {}})))
    conn.execute(
        'INSERT INTO control_parameter_values (id, control_parameter_id, value) '
        'VALUES (?, ?, ?)',
        (1, 1, json.dumps({'groups': {'11': 2}, 'sites': {}})))
    conn.commit()
    return conn


def read_categories(conn):
    """返回 {id: (code, name, status)}。"""
    return {row[0]: (row[1], row[2], row[3]) for row in conn.execute(
        'SELECT id, code, name, status FROM qualification_categories')}


def count_categories(conn) -> int:
    return int(conn.execute(
        'SELECT COUNT(*) FROM qualification_categories').fetchone()[0])


def has_category_table(conn) -> bool:
    from meta.migrations._migration_schema import has_table
    return has_table(conn, 'qualification_categories')
