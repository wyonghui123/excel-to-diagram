# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 permissions 最小 DDL。
"""v547：福利动作权限码（参保终止 / 福利缴费生成）。"""

import sqlite3

from meta.migrations import v547__hcm_benefit_action_permissions as v547

DDL = [
    'CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'code VARCHAR(120) UNIQUE NOT NULL, name VARCHAR(200) NOT NULL)',
]


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in DDL:
            conn.execute(ddl)
        conn.commit()
    finally:
        conn.close()
    return db_path


def _rows(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def test_权限码登记齐备(tmp_path):
    db_path = _make_db(tmp_path)
    assert v547.migrate(db_path) is True
    codes = {row[0] for row in _rows(db_path, 'SELECT code FROM permissions')}
    assert {code for code, _name in v547.PERMISSION_CODES} <= codes
    assert 'benefit_enrollment:terminate' in codes
    assert 'benefit_contribution:generate' in codes
    assert v547.verify(db_path) is True


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    assert v547.migrate(db_path) is True
    assert v547.migrate(db_path) is True
    assert v547.verify(db_path) is True
    assert len(_rows(db_path, 'SELECT id FROM permissions')) == len(
        v547.PERMISSION_CODES)


def test_缺表跳过(tmp_path):
    db_path = tmp_path / 'empty.db'
    conn = sqlite3.connect(str(db_path))
    conn.commit()
    conn.close()
    assert v547.migrate(db_path) is True
    assert v547.verify(db_path) is True


def test_权限码缺失不通过(tmp_path):
    db_path = _make_db(tmp_path)
    assert v547.migrate(db_path) is True
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("DELETE FROM permissions WHERE code='benefit_contribution:generate'")
        conn.commit()
    finally:
        conn.close()
    assert v547.verify(db_path) is False


def test_回滚撤销权限码(tmp_path):
    db_path = _make_db(tmp_path)
    assert v547.migrate(db_path) is True
    assert v547.rollback(db_path) is True
    assert _rows(db_path, 'SELECT code FROM permissions') == []