# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在用例级隔离库建应计表/权限表并还原旧索引
# ALLOW_BROAD_RAISES: PG 唯一索引冲突抛 psycopg2 异常，按消息断言 duplicate/unique
# ALLOW_SQLITE_SYNTAX: PRAGMA index_info 经 compat 连接在 PG 侧翻译为 pg_index 查询
"""v507：应计作业唯一索引重建 + 3 个动作权限码播种。

覆盖:
  · 索引列从「来源单据 3 列」扩到「+ 员工/计划/生效日」；
  · 同 source_type/source_id/event_type 下允许多员工多计划发放（应计无来源单据）；
  · 权限码 INSERT OR IGNORE 幂等；verify 能识别列漂移与缺码。
"""

import pytest

from meta.migrations import v507__hcm_absence_accrual_jobs as v507
from meta.tests.shared.schema_subset import create_tables
from meta.tests.test_db_support import new_compat_conn

LEGACY_INDEX_COLUMNS = ('tenant_id', 'source_type', 'source_id', 'event_type')
SEED_CODES = {code for code, _ in v507.SEED}


def _make_conn(tmp_path):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    create_tables(conn, ['absence_ledgers', 'permissions'])
    # 还原迁移前索引：只按来源单据去重
    conn.execute('DROP INDEX IF EXISTS %s' % v507.INDEX_NAME)
    conn.execute(
        'CREATE UNIQUE INDEX %s ON absence_ledgers(%s)'
        % (v507.INDEX_NAME, ', '.join(LEGACY_INDEX_COLUMNS)))
    conn.commit()
    return conn


def _index_cols(conn):
    return tuple(row[2] for row in conn.execute(
        'PRAGMA index_info(%s)' % v507.INDEX_NAME).fetchall())


def _permission_codes(conn):
    return [row[0] for row in conn.execute(
        'SELECT code FROM permissions').fetchall()]


def _insert_accrual_grant(conn, employee_id, plan_id, effective_date='2026-03-01'):
    conn.execute(
        'INSERT INTO absence_ledgers (tenant_id, employee_id, plan_id, event_type, '
        'quantity, unit, effective_date, source_type, source_id) '
        "VALUES (1, ?, ?, 'GRANT', 1.5, 'DAY', ?, 'ACCRUAL_JOB', 0)",
        (employee_id, plan_id, effective_date))


def test_migrate_rebuilds_index_and_seeds_permissions(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert _index_cols(conn) == LEGACY_INDEX_COLUMNS
        assert v507.migrate_conn(conn) == len(SEED_CODES)
        conn.commit()
        assert _index_cols(conn) == v507.INDEX_COLUMNS
        assert SEED_CODES <= set(_permission_codes(conn))
        assert v507.verify_conn(conn) is True
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        v507.migrate_conn(conn)
        v507.migrate_conn(conn)
        conn.commit()
        assert sorted(_permission_codes(conn)) == sorted(SEED_CODES)
        assert v507.verify_conn(conn) is True
    finally:
        conn.close()


def test_new_index_allows_multi_employee_accrual_rows(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        v507.migrate_conn(conn)
        conn.commit()
        # 同一来源(0)+事件(GRANT) 的多员工多计划发放不再冲突
        _insert_accrual_grant(conn, employee_id=1, plan_id=1)
        _insert_accrual_grant(conn, employee_id=2, plan_id=1)
        _insert_accrual_grant(conn, employee_id=1, plan_id=2)
        _insert_accrual_grant(conn, employee_id=1, plan_id=1,
                              effective_date='2026-04-01')
        conn.commit()
        assert conn.execute(
            'SELECT COUNT(*) FROM absence_ledgers').fetchone()[0] == 4
        # 同员工同计划同生效日的重复发放仍被拦截
        with pytest.raises(Exception) as excinfo:
            _insert_accrual_grant(conn, employee_id=1, plan_id=1)
        msg = str(excinfo.value).lower()
        assert 'duplicate' in msg or 'unique' in msg
        conn.rollback()
    finally:
        conn.close()


def test_verify_detects_drift(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        v507.migrate_conn(conn)
        conn.commit()
        # 回退成旧索引 → verify 必须报红
        conn.execute('DROP INDEX %s' % v507.INDEX_NAME)
        conn.execute(
            'CREATE UNIQUE INDEX %s ON absence_ledgers(%s)'
            % (v507.INDEX_NAME, ', '.join(LEGACY_INDEX_COLUMNS)))
        conn.commit()
        assert v507.verify_conn(conn) is False
    finally:
        conn.close()
