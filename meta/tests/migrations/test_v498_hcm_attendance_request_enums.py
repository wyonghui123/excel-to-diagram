# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试在用例级隔离库手写最小 DDL 并直连验证。
# ALLOW_RAW_SQL: 迁移测试在隔离库手写 enum_types / enum_values 最小 DDL。
"""v498：考勤补签 / 申诉枚举注册（attendance_request_status / attendance_appeal_type）。"""

from meta.migrations import v498__hcm_attendance_request_enums as v498
from meta.tests.test_db_support import new_compat_conn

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
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in DDL:
        conn.execute(ddl)
    conn.commit()
    return conn


def _codes(conn, enum_type_id):
    return [row[0] for row in conn.execute(
        'SELECT code FROM enum_values WHERE enum_type_id=? ORDER BY sort_order',
        (enum_type_id,))]


def _types(conn):
    return {row[0] for row in conn.execute('SELECT id FROM enum_types')}


def test_播种枚举与验证(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v498.migrate_conn(conn) is True
        assert v498.verify_conn(conn) is True

        assert _types(conn) == set(v498.ENUM_TYPE_IDS)
        assert _codes(conn, 'attendance_request_status') == [
            'DRAFT', 'SUBMITTED', 'APPROVED', 'REJECTED', 'CANCELLED']
        assert _codes(conn, 'attendance_appeal_type') == ['LATE', 'EARLY']
    finally:
        conn.close()


def test_重复执行幂等(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v498.migrate_conn(conn) is True
        assert v498.migrate_conn(conn) is True
        assert len(_codes(conn, 'attendance_request_status')) == 5
    finally:
        conn.close()


def test_保留存量枚举(tmp_path):
    conn = _make_db(tmp_path)
    try:
        conn.execute(
            "INSERT INTO enum_types (id, name, category, mutability) "
            "VALUES ('absence_request_status', '请假申请状态', 'business', 'extensible')")
        conn.commit()

        assert v498.migrate_conn(conn) is True
        assert v498.rollback_conn(conn) is True
        assert _types(conn) == {'absence_request_status'}, '回滚不得删除其他迁移的枚举'
    finally:
        conn.close()


def test_回滚再迁移(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v498.migrate_conn(conn) is True
        assert v498.rollback_conn(conn) is True
        assert _types(conn) == set()
        assert v498.verify_conn(conn) is False
        assert v498.migrate_conn(conn) is True
        assert v498.verify_conn(conn) is True
    finally:
        conn.close()
