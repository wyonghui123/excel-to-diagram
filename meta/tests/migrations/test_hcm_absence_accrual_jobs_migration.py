# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v507：应计作业唯一索引重建 + 3 个动作权限码播种。

覆盖:
  · 索引列从「来源单据 3 列」扩到「+ 员工/计划/生效日」；
  · 同 source_type/source_id/event_type 下允许多员工多计划发放（应计无来源单据）；
  · 权限码 INSERT OR IGNORE 幂等；verify 能识别列漂移与缺码。
"""

import sqlite3

import pytest

from meta.migrations import v507__hcm_absence_accrual_jobs as v507
from meta.tests.shared.schema_subset import create_tables

LEGACY_INDEX_COLUMNS = ('tenant_id', 'source_type', 'source_id', 'event_type')
SEED_CODES = {code for code, _ in v507.SEED}


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        create_tables(conn, ['absence_ledgers', 'permissions'])
        # 还原迁移前索引：只按来源单据去重
        conn.execute('DROP INDEX IF EXISTS %s' % v507.INDEX_NAME)
        conn.execute(
            'CREATE UNIQUE INDEX %s ON absence_ledgers(%s)'
            % (v507.INDEX_NAME, ', '.join(LEGACY_INDEX_COLUMNS)))
        conn.commit()
    finally:
        conn.close()
    return db_path


def _index_columns(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return tuple(row[2] for row in conn.execute(
            'PRAGMA index_info(%s)' % v507.INDEX_NAME).fetchall())
    finally:
        conn.close()


def _permission_codes(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return [row[0] for row in conn.execute('SELECT code FROM permissions').fetchall()]
    finally:
        conn.close()


def _insert_accrual_grant(conn, employee_id, plan_id, effective_date='2026-03-01'):
    conn.execute(
        'INSERT INTO absence_ledgers (tenant_id, employee_id, plan_id, event_type, '
        'quantity, unit, effective_date, source_type, source_id) '
        "VALUES (1, ?, ?, 'GRANT', 1.5, 'DAY', ?, 'ACCRUAL_JOB', 0)",
        (employee_id, plan_id, effective_date))


def test_migrate_rebuilds_index_and_seeds_permissions(tmp_path):
    db_path = _make_db(tmp_path)
    assert _index_columns(db_path) == LEGACY_INDEX_COLUMNS

    assert v507.migrate(str(db_path)) is True

    assert _index_columns(db_path) == v507.INDEX_COLUMNS
    assert SEED_CODES <= set(_permission_codes(db_path))
    assert v507.verify(str(db_path)) is True


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)

    v507.migrate(str(db_path))
    v507.migrate(str(db_path))

    codes = _permission_codes(db_path)
    assert sorted(codes) == sorted(SEED_CODES)
    assert v507.verify(str(db_path)) is True


def test_new_index_allows_multi_employee_accrual_rows(tmp_path):
    db_path = _make_db(tmp_path)
    v507.migrate(str(db_path))

    conn = sqlite3.connect(str(db_path))
    try:
        # 同一来源(0)+事件(GRANT) 的多员工多计划发放不再冲突
        _insert_accrual_grant(conn, employee_id=1, plan_id=1)
        _insert_accrual_grant(conn, employee_id=2, plan_id=1)
        _insert_accrual_grant(conn, employee_id=1, plan_id=2)
        _insert_accrual_grant(conn, employee_id=1, plan_id=1, effective_date='2026-04-01')
        conn.commit()
        assert conn.execute(
            'SELECT COUNT(*) FROM absence_ledgers').fetchone()[0] == 4
        # 同员工同计划同生效日的重复发放仍被拦截
        with pytest.raises(sqlite3.IntegrityError):
            _insert_accrual_grant(conn, employee_id=1, plan_id=1)
    finally:
        conn.close()


def test_verify_detects_drift(tmp_path):
    db_path = _make_db(tmp_path)
    v507.migrate(str(db_path))
    # 回退成旧索引 → verify 必须报红
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute('DROP INDEX %s' % v507.INDEX_NAME)
        conn.execute(
            'CREATE UNIQUE INDEX %s ON absence_ledgers(%s)'
            % (v507.INDEX_NAME, ', '.join(LEGACY_INDEX_COLUMNS)))
        conn.commit()
    finally:
        conn.close()

    assert v507.verify(str(db_path)) is False