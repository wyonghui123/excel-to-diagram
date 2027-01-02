# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema（DDL 由 compat 翻译），SQLite 走独立临时库
# ALLOW_RAW_SQL: 自建最小 schema 表验证种子迁移落库与声明校验
"""[FR-003] seeds 声明（阶段 A）+ 迁移生成（阶段 B）测试。

本文件需要在临时库上建最小 schema，按 conftest 规则显式声明放行：
ALLOW_RAW_SQL（仅豁免本文件的 raw SQL 守卫，不影响其他测试）。
"""
import importlib.util

import pytest

from meta.core import seed_generator as sg
from meta.core.seed_declaration import SeedDeclaration, check_declaration
from meta.tests import test_db_support as _tds

DDL = (
    "CREATE TABLE number_sequences (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, pattern TEXT NOT NULL, "
    "date_field TEXT, start_value INTEGER NOT NULL DEFAULT 1, "
    "on_exhaust TEXT NOT NULL DEFAULT 'error', status TEXT NOT NULL DEFAULT 'active')",
    "CREATE TABLE type_definitions (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "tenant_id INTEGER NOT NULL DEFAULT 1, "
    "scope_bo TEXT NOT NULL, level TEXT NOT NULL, code TEXT NOT NULL, "
    "name TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active', "
    "document_category TEXT, line_category TEXT, is_default INTEGER NOT NULL DEFAULT 0, "
    "default_type_id INTEGER, number_sequence_id INTEGER)",
    "CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT UNIQUE NOT NULL, name TEXT NOT NULL)",
    "CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, domain TEXT NOT NULL DEFAULT 'sales', "
    "target_bo TEXT, status TEXT NOT NULL DEFAULT 'active')",
    "CREATE TABLE doc_flow_rule (rule_id TEXT PRIMARY KEY, source_bo TEXT NOT NULL, "
    "target_bo TEXT NOT NULL, pool TEXT NOT NULL DEFAULT 'default', "
    "status TEXT NOT NULL DEFAULT 'active')",
    "CREATE TABLE menus (menu_code TEXT PRIMARY KEY, "
    "menu_name TEXT NOT NULL DEFAULT '', menu_path TEXT NOT NULL DEFAULT '', "
    "page_type TEXT NOT NULL DEFAULT 'object_list', "
    "object_types TEXT NOT NULL DEFAULT '[]', "
    "primary_object_type TEXT NOT NULL DEFAULT '', "
    "bo_bindings TEXT NOT NULL DEFAULT '[]', "
    "required_permissions TEXT NOT NULL DEFAULT '[]', "
    "required_any_permission INTEGER NOT NULL DEFAULT 0, "
    "data_permission_hint TEXT NOT NULL DEFAULT '{}', "
    "page_config TEXT NOT NULL DEFAULT '{}', "
    "parent_menu TEXT NOT NULL DEFAULT '', is_active INTEGER NOT NULL DEFAULT 1, "
    # [C3 / TP-28 2026-11-21] 生成器现在写入展示字段
    "icon TEXT NOT NULL DEFAULT '', color TEXT NOT NULL DEFAULT '', "
    "description TEXT NOT NULL DEFAULT '', sort_order INTEGER NOT NULL DEFAULT 0, "
    "show_in_sidebar INTEGER NOT NULL DEFAULT 1, "
    "auto_generated INTEGER NOT NULL DEFAULT 0)",
)

DECL = SeedDeclaration(
    bo='demo_bo',
    source='demo.yaml',
    types=(
        {'level': 'header', 'code': 'DEMO_STD', 'name': '标准单据',
         'status': 'active', 'default_type': 'DEMO_ITEM'},
        {'level': 'line', 'code': 'DEMO_ITEM', 'name': '标准行', 'status': 'active'},
    ),
    numbering={'code': 'DEMO', 'name': '演示编号',
               'pattern': 'DEMO-{SEQ:5}', 'date_field': 'doc_date'},
    permissions=('demo_bo:create', 'demo_bo:read'),
    control_parameters=({'code': 'demo_tolerance', 'name': '演示容差'},),
    doc_flow=(),
)


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    connection = _tds.new_compat_conn('seed.db', tmp_path=tmp_path)
    for sql in DDL:
        connection.execute(sql)
    connection.commit()
    yield connection
    connection.close()


@pytest.fixture(autouse=True)
def _tenant_guard_relaxed(monkeypatch):
    """最小夹具表缺 tenant_id 时避免 PG strict 误报。"""
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    monkeypatch.setenv('TENANT_REQUIRE_CONTEXT', '0')


def _load_module(source, tmp_path, name):
    path = tmp_path / (name + '.py')
    path.write_text(source, encoding='utf-8')
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_generated_migration_is_create_only(conn, tmp_path):
    source = sg.render_migration(DECL)
    assert 'UPDATE ' not in source
    assert 'DELETE ' not in source

    module = _load_module(source, tmp_path, 'seed_create_only')
    assert module.migrate_conn(conn) is True

    assert conn.execute('SELECT COUNT(*) FROM type_definitions').fetchone()[0] == 2
    assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] == 2
    assert conn.execute('SELECT COUNT(*) FROM control_parameter_defs').fetchone()[0] == 1
    header = conn.execute(
        "SELECT number_sequence_id, default_type_id FROM type_definitions "
        "WHERE level='header'").fetchone()
    assert header[0] and header[1]


def test_generated_migration_is_idempotent(conn, tmp_path):
    module = _load_module(sg.render_migration(DECL), tmp_path, 'seed_idempotent')
    assert module.migrate_conn(conn) is True
    assert module.migrate_conn(conn) is True

    assert conn.execute('SELECT COUNT(*) FROM type_definitions').fetchone()[0] == 2
    assert conn.execute('SELECT COUNT(*) FROM number_sequences').fetchone()[0] == 1


def test_stage_a_matches_generated_rows(conn, tmp_path):
    module = _load_module(sg.render_migration(DECL), tmp_path, 'seed_stage_a')
    assert module.migrate_conn(conn) is True

    issues = check_declaration(DECL, conn)
    assert not issues, [i.message for i in issues]


def test_stage_a_reports_missing_seeds(conn):
    issues = check_declaration(DECL, conn)
    errors = [i for i in issues if i.level == 'ERROR']
    # 2 类型 + 1 编号 + 2 权限 + 1 控制参数
    assert len(errors) == 6, [i.item for i in errors]
    assert any('seeds.types' in i.item for i in errors)


def test_update_mode_only_touches_whitelisted_status(conn, tmp_path):
    module = _load_module(sg.render_migration(DECL), tmp_path, 'seed_base')
    assert module.migrate_conn(conn) is True
    conn.execute("UPDATE type_definitions SET status='inactive'")
    conn.commit()

    update_module = _load_module(
        sg.render_migration(DECL, update=True), tmp_path, 'seed_update')
    assert update_module.migrate_conn(conn) is True

    statuses = [row[0] for row in conn.execute(
        'SELECT status FROM type_definitions')]
    assert statuses == ['active', 'active']


def test_allowed_updates_rejects_non_whitelisted():
    assert sg.allowed_updates('type_definitions', ['status']) == ['status']
    with pytest.raises(ValueError):
        sg.allowed_updates('permissions', ['name'])
    with pytest.raises(ValueError):
        sg.allowed_updates('number_sequences', ['pattern'])


def test_render_requires_declaration():
    with pytest.raises(KeyError):
        sg.emit('no_such_bo', declarations={})


# ── [C8 加固 2026-11-21] menus 段生成（TP-20） ────────────────────────────

DECL_WITH_MENUS = SeedDeclaration(
    bo='demo_menu_bo',
    source='demo_menu.yaml',
    menus=({'menu_code': 'demo_menu_bo-list',
            'menu_path': '/demo-menu-bo',
            'required_permissions': ['demo_menu_bo:read']},),
)


def test_generated_migration_inserts_menus_idempotently(conn, tmp_path):
    source = sg.render_migration(DECL_WITH_MENUS)
    assert 'MENUS =' in source

    module = _load_module(source, tmp_path, 'seed_menus')
    assert module.migrate_conn(conn) is True
    assert module.migrate_conn(conn) is True

    rows = [tuple(row) for row in conn.execute(
        'SELECT menu_code, menu_name, menu_path, object_types, '
        'required_permissions FROM menus').fetchall()]
    assert rows == [(
        'demo_menu_bo-list', 'demo_menu_bo-list', '/demo-menu-bo',
        '["demo_menu_bo"]', '["demo_menu_bo:read"]')]


def test_generated_migration_skips_menus_without_table(tmp_path):
    module = _load_module(
        sg.render_migration(DECL_WITH_MENUS), tmp_path, 'seed_menus_no_table')
    empty = _tds.new_compat_conn('empty.db', tmp_path=tmp_path)
    try:
        assert module.migrate_conn(empty) is True
    finally:
        empty.close()
