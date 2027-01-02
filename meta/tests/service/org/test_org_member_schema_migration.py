# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批223 双后端化：SQLite 专有用例已显式 PG skip，保留 SQLite 基线夹具与模式断言
"""org_members 扩列与唯一索引迁移（Q11 M2-1a）回归测试。

覆盖:
  · YAML 契约：source / access_mode 默认值与枚举、新增字段、唯一索引维度；
  · generated_schema.sql：新列 CHECK 与 (tenant_id, user_id, org_id, source) 唯一索引；
  · v473 迁移：存量回填 manual / write / DATE(joined_at)、行数不变、幂等、verify；
  · 来源维度：同 (user, org) 可并存 derived 与 exception，重复派生被唯一索引拒绝；
  · 回滚：恢复 (tenant_id, user_id, org_id) 旧唯一索引。
"""
import pathlib
import sqlite3

import pytest
import yaml

pytestmark = pytest.mark.unit

from meta.migrations import v473__org_member_source_and_access as v473
from meta.tests.factories import _hcm_helpers

SCHEMA_DIR = pathlib.Path(__file__).resolve().parents[3] / 'schemas'


def _raw_schema(name: str) -> dict:
    with open(SCHEMA_DIR / name, encoding='utf-8') as f:
        return yaml.safe_load(f)


def _generated_sql() -> str:
    return (SCHEMA_DIR / 'generated_schema.sql').read_text(encoding='utf-8')


def _fetch(db, sql, params=()):
    conn = sqlite3.connect(str(db))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _index_columns(db, index_name: str):
    return [row[2] for row in _fetch(db, 'PRAGMA index_info(%s)' % index_name)]


def _build_legacy_db(tmp_path):
    """v473 之前的 org_members：3 行存量 + 旧唯一索引 (user_id, org_id)。"""
    db = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db))
    try:
        _hcm_helpers.create_legacy_org_member_schema(conn)
        _hcm_helpers.seed(conn, 'org_members', [
            {'id': 1, 'user_id': 101, 'org_id': 10, 'is_manager': 0,
             'joined_at': '2024-03-05 09:00:00', 'tenant_id': 1},
            {'id': 2, 'user_id': 101, 'org_id': 11, 'is_manager': 1,
             'joined_at': '2024-06-01', 'tenant_id': 1},
            {'id': 3, 'user_id': 102, 'org_id': 10, 'is_manager': 0,
             'joined_at': None, 'tenant_id': 2},
        ])
        conn.commit()
    finally:
        conn.close()
    return db


# ---------------------------------------------------------------- YAML 契约
def test_schema_contract():
    obj = _raw_schema('org_member.yaml')
    assert obj['table_name'] == 'org_members'

    fields = {f['id']: f for f in obj['fields']}
    for required in ('source', 'source_assignment_id', 'effective_from',
                     'effective_to', 'access_mode'):
        assert required in fields, f'缺字段 {required}'

    assert fields['source']['default'] == 'manual'
    assert [v['value'] for v in fields['source']['enum_values']] == \
        ['derived', 'manual', 'exception']
    assert fields['access_mode']['default'] == 'write'
    assert [v['value'] for v in fields['access_mode']['enum_values']] == ['read', 'write']

    unique = [i for i in obj['indexes'] if i.get('unique')]
    assert unique and unique[0]['name'] == 'idx_org_member_unique'
    assert unique[0]['fields'] == ['user_id', 'org_id', 'source']


def test_generated_schema_has_check_and_source_index():
    sql = _generated_sql()
    marker = 'CREATE TABLE IF NOT EXISTS org_members ('
    start = sql.index(marker)
    block = sql[start:sql.index('\n)', start) + 2]
    assert "source VARCHAR(20) NOT NULL DEFAULT 'manual'" in block
    assert "CHECK (source IN ('derived', 'manual', 'exception'))" in block
    assert "access_mode VARCHAR(20) NOT NULL DEFAULT 'write'" in block
    assert "CHECK (access_mode IN ('read', 'write'))" in block
    assert 'ON org_members(tenant_id, user_id, org_id, source)' in sql


# ---------------------------------------------------------------- 迁移回填
def test_migration_backfills_legacy_rows(tmp_path):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='用例夹具自建 sqlite3 连接/SQLiteAdapter 验证 org_member 迁移，PG profile 禁止 sqlite3')
    db = _build_legacy_db(tmp_path)
    before = _fetch(db, 'SELECT COUNT(*) FROM org_members')[0][0]

    assert v473.migrate(db) is True
    assert v473.verify(db) is True

    rows = _fetch(db, 'SELECT id, source, access_mode, effective_from '
                      'FROM org_members ORDER BY id')
    assert len(rows) == before == 3
    assert all(row[1] == 'manual' and row[2] == 'write' for row in rows)
    assert rows[0][3] == '2024-03-05'
    assert rows[1][3] == '2024-06-01'
    assert rows[2][3] is None

    # 迁移后列级 CHECK 也必须生效（ALTER 加不了，由 rebuild 补齐）
    ddl = _fetch(db, "SELECT sql FROM sqlite_master "
                      "WHERE type='table' AND name='org_members'")[0][0]
    assert "CHECK (source IN ('derived', 'manual', 'exception'))" in ddl
    assert "CHECK (access_mode IN ('read', 'write'))" in ddl


def test_migration_switches_unique_index_to_source(tmp_path):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='用例夹具自建 sqlite3 连接/SQLiteAdapter 验证 org_member 迁移，PG profile 禁止 sqlite3')
    db = _build_legacy_db(tmp_path)
    assert v473.migrate(db) is True

    cols = set(_index_columns(db, 'idx_org_member_unique'))
    assert {'user_id', 'org_id', 'source'}.issubset(cols)

    conn = sqlite3.connect(str(db))
    try:
        # 同 (user, org) 可同时存在 derived 与 exception（读取侧去重）
        _hcm_helpers.seed(conn, 'org_members', [
            {'user_id': 101, 'org_id': 10, 'source': 'derived',
             'source_assignment_id': 501, 'access_mode': 'write', 'tenant_id': 1},
            {'user_id': 101, 'org_id': 10, 'source': 'exception',
             'source_assignment_id': None, 'access_mode': 'read', 'tenant_id': 1},
        ])
        conn.commit()
        # 同来源重复仍被唯一索引拒绝
        with pytest.raises(sqlite3.IntegrityError):
            _hcm_helpers.seed(conn, 'org_members', [
                {'user_id': 101, 'org_id': 10, 'source': 'derived', 'tenant_id': 1},
            ])
            conn.commit()
        conn.rollback()
    finally:
        conn.close()


def test_migration_is_idempotent(tmp_path):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='用例夹具自建 sqlite3 连接/SQLiteAdapter 验证 org_member 迁移，PG profile 禁止 sqlite3')
    db = _build_legacy_db(tmp_path)
    assert v473.migrate(db) is True
    assert v473.migrate(db) is True
    assert v473.verify(db) is True
    assert _fetch(db, 'SELECT COUNT(*) FROM org_members')[0][0] == 3


# ---------------------------------------------------------------- 回滚
def _columns(db, table='org_members'):
    return {row[1] for row in _fetch(db, 'PRAGMA table_info(%s)' % table)}


NEW_COLUMNS = {'source', 'source_assignment_id', 'effective_from',
               'effective_to', 'access_mode'}


def test_rollback_fully_removes_new_columns_and_restores_index(tmp_path):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='用例夹具自建 sqlite3 连接/SQLiteAdapter 验证 org_member 迁移，PG profile 禁止 sqlite3')
    db = _build_legacy_db(tmp_path)
    assert v473.migrate(db) is True
    assert NEW_COLUMNS.issubset(_columns(db))

    assert v473.rollback(db) is True

    # 新增列（含 CHECK）被彻底删除，而不是残留
    assert not (NEW_COLUMNS & _columns(db))
    assert {'id', 'user_id', 'org_id', 'is_manager', 'joined_at',
            'tenant_id'}.issubset(_columns(db))

    # 旧唯一索引恢复为 (tenant_id, user_id, org_id)
    assert _index_columns(db, 'idx_org_member_unique') == \
        ['tenant_id', 'user_id', 'org_id']
    # 其余索引保留
    for index_name in ('idx_org_member_org', 'idx_org_member_user',
                       'idx_org_members_tenant'):
        assert _index_columns(db, index_name)
    # 数据不丢
    assert _fetch(db, 'SELECT COUNT(*) FROM org_members')[0][0] == 3


def test_rollback_then_migrate_again(tmp_path):
    """回滚后再次迁移必须可重放（列可重新添加、索引可重新切换）。"""
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='用例夹具自建 sqlite3 连接/SQLiteAdapter 验证 org_member 迁移，PG profile 禁止 sqlite3')
    db = _build_legacy_db(tmp_path)
    assert v473.migrate(db) is True
    assert v473.rollback(db) is True
    assert v473.migrate(db) is True
    assert v473.verify(db) is True
    rows = _fetch(db, 'SELECT source, access_mode, effective_from '
                      'FROM org_members ORDER BY id')
    assert [row[0] for row in rows] == ['manual'] * 3
    assert [row[1] for row in rows] == ['write'] * 3


def test_rollback_refuses_on_multi_source_duplicates(tmp_path):
    """同 (tenant, user, org) 存在 derived + exception 时回滚须拒绝且不改 schema。"""
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='用例夹具自建 sqlite3 连接/SQLiteAdapter 验证 org_member 迁移，PG profile 禁止 sqlite3')
    db = _build_legacy_db(tmp_path)
    assert v473.migrate(db) is True

    conn = sqlite3.connect(str(db))
    try:
        _hcm_helpers.seed(conn, 'org_members', [
            {'user_id': 101, 'org_id': 10, 'source': 'derived', 'tenant_id': 1},
            {'user_id': 101, 'org_id': 10, 'source': 'exception', 'tenant_id': 1},
        ])
        conn.commit()
    finally:
        conn.close()

    assert v473.rollback(db) is False
    # schema 保持迁移后形态，数据未丢
    assert NEW_COLUMNS.issubset(_columns(db))
    assert 'source' in _index_columns(db, 'idx_org_member_unique')
    assert _fetch(db, 'SELECT COUNT(*) FROM org_members')[0][0] == 5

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
