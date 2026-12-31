# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在用例级隔离库手写 tasks / task_kind_profiles / enum_values 基线表并造数
# ALLOW_SQLITE_SYNTAX: 基线 DDL 用 AUTOINCREMENT（按 is_pg_shim 换 BIGSERIAL），并在 SQLite 分支读取 tasks CHECK DDL
"""v696：24 个告警 task_kind 退役（正向 / 幂等 / 失败路径 / rollback）。"""
from pathlib import Path

import pytest
import yaml

from meta.core.alert_type_profile import ALERT_TYPE_CODES
from meta.migrations import v696__task_kind_channel_alert_retire as v696
from meta.migrations._migration_schema import table_sql
from meta.tests.test_db_support import new_compat_conn

_RETAINED = v696.RETAINED_TASK_KIND_VALUES
_RETIRED = v696.RETIRED_TASK_KIND_VALUES
_ALL_KINDS = _RETAINED + _RETIRED
_ROOT = Path(__file__).resolve().parents[3]


def _make_conn(tmp_path, legacy_task=False):
    """tasks CHECK(53 值) + task_kind_profiles(53 行) + enum_types/enum_values(53 行)。"""
    conn = new_compat_conn('v696.db', tmp_path=tmp_path)
    autoinc = 'INTEGER PRIMARY KEY AUTOINCREMENT'
    if getattr(conn, 'is_pg_shim', False):
        autoinc = 'BIGSERIAL PRIMARY KEY'
    conn.execute(
        'CREATE TABLE tasks ('
        'id VARCHAR(200) PRIMARY KEY, '
        'title VARCHAR(200) NOT NULL, '
        'task_kind VARCHAR(40), '
        'tenant_id INTEGER NOT NULL DEFAULT 1)')
    conn.execute(
        'CREATE TABLE task_kind_profiles ('
        'id %s, '
        'kind VARCHAR(40) NOT NULL, '
        'label VARCHAR(50) NOT NULL, '
        'category VARCHAR(20) NOT NULL, '
        'is_warehouse_task_required INTEGER NOT NULL DEFAULT 0, '
        'transaction_profile VARCHAR(30) NOT NULL, '
        "stock_mode VARCHAR(10) NOT NULL DEFAULT 'any', "
        "result_profile VARCHAR(30) NOT NULL DEFAULT 'none', "
        'is_mobile_enabled INTEGER NOT NULL DEFAULT 0, '
        "mobile_profile VARCHAR(40) NOT NULL DEFAULT 'none', "
        'is_offline_allowed INTEGER NOT NULL DEFAULT 0, '
        'offline_ttl_minutes INTEGER NOT NULL DEFAULT 4320, '
        "phase VARCHAR(10) NOT NULL DEFAULT 'P1', "
        'is_enabled INTEGER NOT NULL DEFAULT 1, '
        'created_at DATETIME NOT NULL, '
        'tenant_id INTEGER NOT NULL DEFAULT 1, '
        'UNIQUE (tenant_id, kind))' % autoinc)
    conn.execute(
        'CREATE TABLE enum_types ('
        'id VARCHAR(200) PRIMARY KEY, name VARCHAR(200) NOT NULL, '
        'category VARCHAR(200) NOT NULL, '
        'mutability VARCHAR(200) NOT NULL)')
    conn.execute(
        'CREATE TABLE enum_values ('
        'id %s, '
        'enum_type_id VARCHAR(200) NOT NULL, '
        'code VARCHAR(200) NOT NULL, name VARCHAR(200) NOT NULL, '
        'name_en VARCHAR(200), sort_order INTEGER DEFAULT 0, '
        'is_active INTEGER DEFAULT 1, is_system INTEGER DEFAULT 0)' % autoinc)
    conn.execute(
        "INSERT INTO enum_types (id, name, category, mutability) "
        "VALUES ('task_kind', '任务类型', 'business', 'fullEditable')")
    for idx, kind in enumerate(_ALL_KINDS, start=1):
        conn.execute(
            'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
            'sort_order) VALUES (?, ?, ?, ?, ?)',
            ('task_kind', kind, kind, kind, idx))
        conn.execute(
            'INSERT INTO task_kind_profiles (kind, label, category, '
            'transaction_profile, is_enabled, created_at, tenant_id) '
            "VALUES (?, ?, 'exception', 'none', ?, "
            "'2026-12-01 00:00:00', 1)",
            (kind, kind, 0 if kind in _RETIRED else 1))
    if legacy_task:
        conn.execute(
            'INSERT INTO tasks (id, title, task_kind, tenant_id) '
            "VALUES ('t-legacy', '旧告警', ?, 1)", (_RETIRED[0],))
    else:
        conn.execute(
            'INSERT INTO tasks (id, title, task_kind, tenant_id) '
            "VALUES ('t-keep', '拣货', ?, 1)", (_RETAINED[0],))
    conn.commit()
    return conn


def _ddl(conn):
    return table_sql(conn, 'tasks') or ''


def test_migrate_retires_24_kinds_and_keeps_29(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        result = v696.migrate_conn(conn)
        conn.commit()
        assert result == {
            'enum_values_deleted': len(_RETIRED),
            'task_kind_profiles_deleted': len(_RETIRED)}
        assert v696.verify_conn(conn) is True

        enum_codes = {row[0] for row in conn.execute(
            "SELECT code FROM enum_values WHERE enum_type_id = 'task_kind'")}
        assert enum_codes == set(_RETAINED)
        profile_kinds = {row[0] for row in conn.execute(
            'SELECT kind FROM task_kind_profiles')}
        assert profile_kinds == set(_RETAINED)
        # 保留行不动，不物理删 tasks 行
        assert conn.execute(
            'SELECT id, task_kind FROM tasks ORDER BY id').fetchall() == [
            ('t-keep', _RETAINED[0])]
        if not getattr(conn, 'is_pg_shim', False):
            ddl = _ddl(conn)
            if 'CHECK' in ddl.upper():
                for code in _RETAINED:
                    assert "'%s'" % code in ddl, code
                for code in _RETIRED:
                    assert "'%s'" % code not in ddl, code
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v696.migrate_conn(conn)['task_kind_profiles_deleted'] == len(_RETIRED)
        conn.commit()
        count_after_first = conn.execute(
            'SELECT COUNT(1) FROM task_kind_profiles').fetchone()[0]
        second = v696.migrate_conn(conn)
        conn.commit()
        assert second == {'enum_values_deleted': 0,
                          'task_kind_profiles_deleted': 0}
        assert v696.verify_conn(conn) is True
        assert count_after_first == len(_RETAINED)
        assert conn.execute(
            'SELECT COUNT(1) FROM task_kind_profiles').fetchone()[0] == len(_RETAINED)
        assert conn.execute(
            "SELECT COUNT(1) FROM enum_values WHERE enum_type_id = 'task_kind'"
        ).fetchone()[0] == len(_RETAINED)
    finally:
        conn.close()


def test_migrate_aborts_when_retired_task_rows_exist(tmp_path):
    conn = _make_conn(tmp_path, legacy_task=True)
    try:
        ddl_before = _ddl(conn) if not getattr(conn, 'is_pg_shim', False) else None
        with pytest.raises(
                RuntimeError, match='tasks 仍有 1 行使用已退役 task_kind'):
            v696.migrate_conn(conn)
        conn.rollback()
        # 中止不产生任何副作用
        assert conn.execute(
            "SELECT COUNT(1) FROM enum_values WHERE enum_type_id = 'task_kind'"
        ).fetchone()[0] == len(_ALL_KINDS)
        assert conn.execute(
            'SELECT COUNT(1) FROM task_kind_profiles').fetchone()[0] == len(_ALL_KINDS)
        if ddl_before is not None:
            assert _ddl(conn) == ddl_before
    finally:
        conn.close()


def test_rollback_restores_24_profiles_enum_and_check(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v696.migrate_conn(conn)['task_kind_profiles_deleted'] == len(_RETIRED)
        conn.commit()
        first = v696.rollback_conn(conn)
        conn.commit()
        assert first == {'enum_values_restored': len(_RETIRED),
                         'task_kind_profiles_restored': len(_RETIRED)}
        second = v696.rollback_conn(conn)
        conn.commit()
        assert second == {'enum_values_restored': 0,
                          'task_kind_profiles_restored': 0}

        enum_codes = {row[0] for row in conn.execute(
            "SELECT code FROM enum_values WHERE enum_type_id = 'task_kind'")}
        assert enum_codes == set(_ALL_KINDS)
        profiles = {row[0]: row[1] for row in conn.execute(
            'SELECT kind, is_enabled FROM task_kind_profiles')}
        assert set(profiles) == set(_ALL_KINDS)
        assert all(profiles[code] == 1 for code in _RETIRED)
        if not getattr(conn, 'is_pg_shim', False):
            ddl = _ddl(conn)
            if 'CHECK' in ddl.upper():
                for code in _RETIRED:
                    assert "'%s'" % code in ddl, code
    finally:
        conn.close()


def test_migrate_conn_deletes_metadata_on_open_connection(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        result = v696.migrate_conn(conn)
        conn.commit()
        assert result['enum_values_deleted'] == len(_RETIRED)
        assert result['task_kind_profiles_deleted'] == len(_RETIRED)
    finally:
        conn.close()


def test_migrate_missing_db_returns_false(tmp_path):
    assert v696.migrate(tmp_path / 'missing.db') is False
    assert v696.verify(tmp_path / 'missing.db') is False
    assert v696.rollback(tmp_path / 'missing.db') is False


def test_constants_match_alert_types_and_task_schema():
    assert len(_RETAINED) == 29
    assert len(_RETIRED) == 24
    assert not (set(_RETAINED) & set(_RETIRED))
    assert set(_RETIRED) == set(ALERT_TYPE_CODES)
    task_doc = yaml.safe_load(
        (_ROOT / 'meta' / 'schemas' / 'task.yaml').read_text(encoding='utf-8'))
    field = [item for item in task_doc['fields']
             if item.get('id') == 'task_kind'][0]
    schema_values = {item['value'] for item in field.get('enum_values') or []}
    assert schema_values == set(_RETAINED)
