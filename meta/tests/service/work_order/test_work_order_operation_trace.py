# -*- coding: utf-8 -*-
"""G12：作业步骤补作业定义溯源

依据:
  docs/specs/spec-project-type-object-model-research-2026-10-31.md §3 G12 / D4
  docs/specs/tasks-project-g12-g13-execution-boundary-2026-11-01.md P1

【本文件守什么】
  P1-1 work_order_operation 声明可空 work_definition_id / work_definition_operation_id
       （字段 + 索引，不声明真外键；空值 = 手填步骤）
  P1-2 表单 / 详情可见工艺溯源
  P1-3 v184 迁移对存量库补列 + 补索引，幂等；回滚只删索引、保留列
  P1-4 作业步骤**不新增** project_task_id（§8.2 红线 2 不被 G12 破坏）
"""
# ALLOW_SQLITE_SYNTAX: v184 迁移临时表 DDL / PRAGMA / sqlite_master 经 new_compat_conn 翻译，双后端已验证。
import logging
import os
import sys

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, ROOT)

from meta.core.models import registry  # noqa: E402
from meta.core.schema_generator import SchemaGenerator  # noqa: E402
from meta.migrations import v184__work_order_operation_definition_trace as v184  # noqa: E402

SCHEMA_DIR = os.path.join(ROOT, "meta", "schemas")

pytestmark = pytest.mark.unit


def _load_raw(bo_id):
    with open(os.path.join(SCHEMA_DIR, bo_id + ".yaml"), "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _field(schema, field_id):
    for f in schema.get("fields") or []:
        if f.get("id") == field_id:
            return f
    return None


def _reload_quietly():
    logging.disable(logging.CRITICAL)
    try:
        registry.reload(SCHEMA_DIR)
    finally:
        logging.disable(logging.NOTSET)


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info({0})'.format(table))}


def _index_count(conn, name):
    return len(conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name=?",
        (name,)).fetchall())


def _build_legacy_operation_db(tmp_path, name):
    """最小骨架表：模拟 v184 之前（无溯源列）的存量库。"""
    from meta.tests.test_db_support import new_compat_conn
    conn = new_compat_conn(name, tmp_path=tmp_path)
    conn.execute('CREATE TABLE {0} (id INTEGER PRIMARY KEY, '
                 'work_order_id INTEGER, seq INTEGER)'.format(
                     v184.OPERATION_TABLE))
    conn.commit()
    return conn


class TestDefinitionTraceSchema:
    def test_trace_fields_declared_nullable(self):
        raw = _load_raw('work_order_operation')
        for fid in (v184.DEFINITION_COLUMN, v184.DEFINITION_OP_COLUMN):
            field = _field(raw, fid)
            assert field is not None
            assert field['nullable'] is True
            assert field['semantics']['display']['type'] == 'association'

    def test_no_true_foreign_key_for_trace(self):
        raw = _load_raw('work_order_operation')
        relations = {r['id'] for r in raw['relations']}
        assert 'work_order_operation_to_work_definition' not in relations
        indexes = {i['name'] for i in raw['indexes']}
        assert v184.INDEXES[0][0] in indexes
        assert v184.INDEXES[1][0] in indexes

    def test_red_line_operation_has_no_project_task_id(self):
        raw = _load_raw('work_order_operation')
        assert _field(raw, 'project_task_id') is None

    def test_ui_exposes_trace_in_form_and_detail(self):
        ui = _load_raw('work_order_operation')['ui_view_config']
        form_fields = [
            f for section in ui['form']['sections']
            for column in section['columns']
            for f in column['fields']
        ]
        assert v184.DEFINITION_COLUMN in form_fields
        assert v184.DEFINITION_OP_COLUMN in form_fields
        detail_fields = [f for facet in ui['detail']['facets'] for f in facet['fields']]
        assert v184.DEFINITION_COLUMN in detail_fields
        assert v184.DEFINITION_OP_COLUMN in detail_fields

    def test_generated_ddl_has_plain_nullable_columns(self):
        _reload_quietly()
        mo = registry.get('work_order_operation')
        assert mo is not None
        sql = SchemaGenerator("sqlite").generate_create_table(mo)
        assert 'work_definition_id INTEGER' in sql
        assert 'work_definition_operation_id INTEGER' in sql
        assert 'FOREIGN KEY (work_definition_id)' not in sql


class TestDefinitionTraceMigration:
    def test_migration_adds_columns_and_indexes(self, tmp_path):
        db = _build_legacy_operation_db(tmp_path, 'g12_trace.db')
        try:
            assert v184.verify_conn(db) is False
            assert v184.migrate_conn(db) is True
            db.commit()
            assert v184.verify_conn(db) is True
            columns = _columns(db, v184.OPERATION_TABLE)
            assert v184.DEFINITION_COLUMN in columns
            assert v184.DEFINITION_OP_COLUMN in columns
            assert _index_count(db, v184.INDEXES[0][0]) == 1
            assert _index_count(db, v184.INDEXES[1][0]) == 1
        finally:
            db.close()

    def test_migration_is_idempotent(self, tmp_path):
        db = _build_legacy_operation_db(tmp_path, 'g12_trace_twice.db')
        try:
            assert v184.migrate_conn(db) is True
            db.commit()
            assert v184.migrate_conn(db) is True
            db.commit()
            assert v184.verify_conn(db) is True
            assert _index_count(db, v184.INDEXES[0][0]) == 1
        finally:
            db.close()

    def test_rollback_drops_indexes_keeps_columns(self, tmp_path):
        db = _build_legacy_operation_db(tmp_path, 'g12_trace_rollback.db')
        try:
            assert v184.migrate_conn(db) is True
            db.commit()
            assert v184.rollback_conn(db) is True
            db.commit()
            assert _index_count(db, v184.INDEXES[0][0]) == 0
            assert _index_count(db, v184.INDEXES[1][0]) == 0
            columns = _columns(db, v184.OPERATION_TABLE)
            assert v184.DEFINITION_COLUMN in columns
        finally:
            db.close()


# --- P2 PG 兼容（批 63）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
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
