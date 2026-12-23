# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 enum_types / enum_values 最小 DDL。
"""v498：考勤补签 / 申诉枚举注册（attendance_request_status / attendance_appeal_type）。"""

import sqlite3

from meta.migrations import v498__hcm_attendance_request_enums as v498

DDL = [
    'CREATE TABLE enum_types ('
    'id VARCHAR(200) PRIMARY KEY, name VARCHAR(200) NOT NULL, '
    'category VARCHAR(200) NOT NULL, mutability VARCHAR(200) NOT NULL, '
    'dimension_schema TEXT, description TEXT, created_at DATETIME)',
    'CREATE TABLE enum_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id VARCHAR(200) NOT NULL, '
    'code VARCHAR(64) NOT NULL, name VARCHAR(200) NOT NULL, name_en VARCHAR(200), '
    'sort_order INTEGER, is_active INTEGER DEFAULT 1, is_system INTEGER DEFAULT 0, '
    'created_at DATETIME)',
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


def _codes(db_path, enum_type_id):
    conn = sqlite3.connect(str(db_path))
    try:
        return [row[0] for row in conn.execute(
            'SELECT code FROM enum_values WHERE enum_type_id=? ORDER BY sort_order',
            (enum_type_id,))]
    finally:
        conn.close()


def _types(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0] for row in conn.execute('SELECT id FROM enum_types')}
    finally:
        conn.close()


def test_播种枚举与验证(tmp_path):
    db_path = _make_db(tmp_path)
    assert v498.migrate(db_path) is True
    assert v498.verify(db_path) is True

    assert _types(db_path) == set(v498.ENUM_TYPE_IDS)
    assert _codes(db_path, 'attendance_request_status') == [
        'DRAFT', 'SUBMITTED', 'APPROVED', 'REJECTED', 'CANCELLED']
    assert _codes(db_path, 'attendance_appeal_type') == ['LATE', 'EARLY']


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    assert v498.migrate(db_path) is True
    assert v498.migrate(db_path) is True
    assert len(_codes(db_path, 'attendance_request_status')) == 5


def test_保留存量枚举(tmp_path):
    db_path = _make_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO enum_types (id, name, category, mutability) "
            "VALUES ('absence_request_status', '请假申请状态', 'business', 'extensible')")
        conn.commit()
    finally:
        conn.close()

    assert v498.migrate(db_path) is True
    assert v498.rollback(db_path) is True
    assert _types(db_path) == {'absence_request_status'}, '回滚不得删除其他迁移的枚举'


def test_回滚再迁移(tmp_path):
    db_path = _make_db(tmp_path)
    assert v498.migrate(db_path) is True
    assert v498.rollback(db_path) is True
    assert _types(db_path) == set()
    assert v498.verify(db_path) is False
    assert v498.migrate(db_path) is True
    assert v498.verify(db_path) is True


# --- P2 PG 兼容（批 68）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
