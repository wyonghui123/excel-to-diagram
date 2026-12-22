# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写枚举 / 权限表结构。
"""[T1] v548 薪资结果承接 + 工资条迁移：三表 / 索引 / 2 个状态枚举 / 4 个动作权限码
/ 幂等 / 回滚 / YAML 一致。

依据: docs/specs/spec-hcm-payroll-result-payslip-2026-12-13.md §2 / §6
  · payroll_result_status 四值 IMPORTED / RECONCILED / PUBLISHED / REVOKED
  · payslip_status 两值 PUBLISHED / REVOKED
  · 唯一 ux_payroll_result_batch_code(tenant_id, code)、
    ux_payroll_result_batch_source(tenant_id, source_system, source_batch_no)、
    ux_payslip_batch_employee(tenant_id, batch_id, employee_id)
  · 动作权限码 payroll_result_batch:import / reconcile / publish / revoke
"""

import pathlib
import sqlite3

import yaml

from meta.migrations import v548__hcm_payroll_result_payslip as v548

SCHEMA_DIR = pathlib.Path(__file__).resolve().parents[2] / 'schemas'

#: YAML 文件 -> {字段 id: 期望的 enum_type_id}
ENUM_FIELDS = {
    'payroll_result_batch': {
        'source_system': 'payroll_target_system',
        'status': 'payroll_result_status',
    },
    'payroll_result_line': {
        'category': 'payroll_item_category',
        'unit': 'payroll_line_unit',
    },
    'payslip': {
        'status': 'payslip_status',
    },
}


def _make_db(tmp_path, with_seed_tables=True):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute('CREATE TABLE _anchor (id INTEGER PRIMARY KEY)')
        if with_seed_tables:
            conn.execute(
                'CREATE TABLE enum_types (id TEXT PRIMARY KEY, name TEXT, '
                'category TEXT, mutability TEXT, dimension_schema TEXT, '
                'description TEXT, created_at TEXT)')
            conn.execute(
                'CREATE TABLE enum_values (enum_type_id TEXT, code TEXT, name TEXT, '
                'name_en TEXT, sort_order INTEGER, is_active INTEGER, '
                'is_system INTEGER, created_at TEXT)')
            conn.execute(
                'CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
                'code VARCHAR(200) UNIQUE NOT NULL, name VARCHAR(200) NOT NULL, '
                'resource_type VARCHAR(200), action VARCHAR(200), description TEXT)')
        conn.commit()
    finally:
        conn.close()
    return db_path


def _q(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _has_table(db_path, table):
    return bool(_q(db_path,
                   "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                   (table,)))


def _load_yaml(name):
    with open(SCHEMA_DIR / (name + '.yaml'), encoding='utf-8') as f:
        return yaml.safe_load(f)


def _enum_codes(field):
    values = field.get('enum_values') or []
    return [v if isinstance(v, str) else v.get('value') for v in values]


def test_三表与索引落地(tmp_path):
    db_path = _make_db(tmp_path)
    assert v548.migrate(str(db_path)) is True

    for table, columns, indexes in (
            (v548.TABLE_BATCH, v548.REQUIRED_COLUMNS[v548.TABLE_BATCH],
             v548.REQUIRED_INDEXES[v548.TABLE_BATCH]),
            (v548.TABLE_PAYSLIP, v548.REQUIRED_COLUMNS[v548.TABLE_PAYSLIP],
             v548.REQUIRED_INDEXES[v548.TABLE_PAYSLIP]),
            (v548.TABLE_LINE, v548.REQUIRED_COLUMNS[v548.TABLE_LINE],
             v548.REQUIRED_INDEXES[v548.TABLE_LINE])):
        assert _has_table(db_path, table)
        actual_columns = {row[1] for row in _q(db_path, 'PRAGMA table_info("%s")' % table)}
        for name in columns:
            assert name in actual_columns, '%s.%s' % (table, name)
        actual_indexes = {row[1] for row in _q(db_path, 'PRAGMA index_list("%s")' % table)}
        for name in indexes:
            assert name in actual_indexes, '%s.%s' % (table, name)

    assert v548.verify(str(db_path)) is True


def test_批次唯一键按租户(tmp_path):
    db_path = _make_db(tmp_path)
    v548.migrate(str(db_path))
    insert = (
        'INSERT INTO payroll_result_batches (code, payroll_period_id, source_system, '
        'source_batch_no, currency_id, imported_at, tenant_id) '
        'VALUES (?, 1, ?, ?, 1, ?, ?)')
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(insert, ('PRB-001', 'GENERIC_CSV', 'EXT-1', '2026-12-13', 1))
        # 同编码不同租户：允许
        conn.execute(insert, ('PRB-001', 'GENERIC_CSV', 'EXT-2', '2026-12-13', 2))
        conn.commit()
        duplicated = True
        try:
            conn.execute(insert, ('PRB-001', 'SAP_HCM', 'EXT-3', '2026-12-13', 1))
            conn.commit()
        except sqlite3.IntegrityError:
            duplicated = False
        assert duplicated is False

        # 同租户同 (source_system, source_batch_no)：拒绝
        conn.execute(insert, ('PRB-010', 'SAP_HCM', 'EXT-9', '2026-12-13', 1))
        conn.commit()
        duplicated_source = True
        try:
            conn.execute(insert, ('PRB-011', 'SAP_HCM', 'EXT-9', '2026-12-13', 1))
            conn.commit()
        except sqlite3.IntegrityError:
            duplicated_source = False
        assert duplicated_source is False
    finally:
        conn.close()


def test_工资条按批次员工唯一(tmp_path):
    db_path = _make_db(tmp_path)
    v548.migrate(str(db_path))
    insert = (
        'INSERT INTO payslips (batch_id, employee_id, period_code, period_start, '
        'period_end, currency, published_at, tenant_id) '
        'VALUES (1, ?, ?, ?, ?, ?, ?, 1)')
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(insert, (100, '2026-12', '2026-12-01', '2026-12-31',
                             'CNY', '2026-12-13'))
        conn.commit()
        duplicated = True
        try:
            conn.execute(insert, (100, '2026-12', '2026-12-01', '2026-12-31',
                                 'CNY', '2026-12-13'))
            conn.commit()
        except sqlite3.IntegrityError:
            duplicated = False
        assert duplicated is False
    finally:
        conn.close()


def test_状态枚举播种(tmp_path):
    db_path = _make_db(tmp_path)
    v548.migrate(str(db_path))

    batch_status = dict(_q(db_path,
                           'SELECT code, sort_order FROM enum_values '
                           'WHERE enum_type_id=? ORDER BY sort_order',
                           ('payroll_result_status',)))
    assert set(batch_status) == {'IMPORTED', 'RECONCILED', 'PUBLISHED', 'REVOKED'}
    assert sorted(batch_status.values()) == [1, 2, 3, 4]

    payslip_status = dict(_q(db_path,
                             'SELECT code, sort_order FROM enum_values '
                             'WHERE enum_type_id=? ORDER BY sort_order',
                             ('payslip_status',)))
    assert set(payslip_status) == {'PUBLISHED', 'REVOKED'}
    assert sorted(payslip_status.values()) == [1, 2]

    for enum_type_id, _name, _values in v548.NEW_ENUMS:
        assert _q(db_path, 'SELECT category FROM enum_types WHERE id=?',
                  (enum_type_id,))[0][0] == 'business'


def test_动作权限码播种(tmp_path):
    db_path = _make_db(tmp_path)
    v548.migrate(str(db_path))
    rows = dict(_q(db_path,
                   'SELECT code, action FROM permissions '
                   'WHERE resource_type=? ORDER BY code',
                   ('payroll_result_batch',)))
    assert set(rows) == {'payroll_result_batch:import',
                         'payroll_result_batch:reconcile',
                         'payroll_result_batch:publish',
                         'payroll_result_batch:revoke'}
    assert rows['payroll_result_batch:import'] == 'import'
    assert rows['payroll_result_batch:revoke'] == 'revoke'


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    v548.migrate(str(db_path))
    before = _q(db_path, 'SELECT COUNT(*) FROM permissions')[0][0]
    v548.migrate(str(db_path))
    assert _q(db_path, 'SELECT COUNT(*) FROM permissions')[0][0] == before == 4
    assert len(_q(db_path, 'SELECT code FROM enum_values WHERE enum_type_id=?',
                  ('payroll_result_status',))) == 4
    assert len(_q(db_path, 'SELECT code FROM enum_values WHERE enum_type_id=?',
                  ('payslip_status',))) == 2


def test_回滚删除三表与枚举权限(tmp_path):
    db_path = _make_db(tmp_path)
    v548.migrate(str(db_path))
    assert v548.rollback(str(db_path)) is True
    for table in (v548.TABLE_LINE, v548.TABLE_PAYSLIP, v548.TABLE_BATCH):
        assert not _has_table(db_path, table)
    for enum_type_id, _name, _values in v548.NEW_ENUMS:
        assert not _q(db_path, 'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,))
        assert not _q(db_path, 'SELECT 1 FROM enum_values WHERE enum_type_id=?',
                      (enum_type_id,))
    for code, _name in v548.PERMISSION_SEED:
        assert not _q(db_path, 'SELECT 1 FROM permissions WHERE code=?', (code,))


def test_快照建表时_verify_跳过(tmp_path):
    db_path = _make_db(tmp_path, with_seed_tables=False)
    assert v548.verify(str(db_path)) is True


def test_YAML枚举声明与迁移一致():
    """YAML enum_values ↔ 迁移 NEW_ENUMS 值集合一致（两个新增枚举）。"""
    seeded = {enum_type_id: [v[0] for v in values]
              for enum_type_id, _name, values in v548.NEW_ENUMS}

    for bo_name, fields in ENUM_FIELDS.items():
        bo = _load_yaml(bo_name)
        by_id = {f.get('id'): f for f in (bo.get('fields') or [])}
        for field_id, enum_type_id in fields.items():
            field = by_id[field_id]
            source = ((field.get('value_help') or {}).get('source') or {})
            assert source.get('type') == 'enum', '%s.%s 未声明 enum 值帮助' % (
                bo_name, field_id)
            assert source.get('enum_type_id') == enum_type_id, '%s.%s' % (
                bo_name, field_id)
            if enum_type_id in seeded:
                assert _enum_codes(field) == seeded[enum_type_id], (
                    'YAML %s.%s 与迁移 NEW_ENUMS[%s] 不一致'
                    % (bo_name, field_id, enum_type_id))

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
