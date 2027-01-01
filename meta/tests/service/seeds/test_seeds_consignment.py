# -*- coding: utf-8 -*-
"""[C8 2026-11-21] 寄售消耗 seeds 声明与生成迁移的一致性 / 幂等。"""
import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core.seed_declaration import check_declaration, load_declarations
from meta.tests.test_db_support import new_compat_conn


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

SCHEMA_DIR = Path(__file__).resolve().parents[3] / 'schemas'
CONSIGNMENT_BOS = (
    'customer_consignment_consumption',
    'customer_consignment_site',
    'consignment_consumption',
)
MENU_CODES = {
    'customer_consignment_consumption': 'customer_consignment_consumption-list',
    'customer_consignment_site': 'customer_consignment_site-list',
    'consignment_consumption': 'consignment_consumption-list',
}

MIGRATION = Path(__file__).resolve().parents[3] / 'migrations' / \
    'v330__customer_consignment_seed.py'


def _load_migration():
    spec = importlib.util.spec_from_file_location('v330_seed', MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _temp_db(tmp_path):
    conn = new_compat_conn('seed.db', tmp_path=tmp_path)
    conn.executescript("""
        CREATE TABLE type_definitions (
            id INTEGER PRIMARY KEY,
            scope_bo TEXT, level TEXT, code TEXT, name TEXT, status TEXT,
            document_category TEXT, line_category TEXT, is_default INTEGER,
            default_type_id INTEGER, number_sequence_id INTEGER);
        CREATE TABLE number_sequences (
            id INTEGER PRIMARY KEY,
            code TEXT, name TEXT, pattern TEXT, date_field TEXT,
            start_value INTEGER, on_exhaust TEXT, status TEXT);
        CREATE TABLE permissions (
            id INTEGER PRIMARY KEY, code TEXT, name TEXT);
        CREATE TABLE control_parameter_defs (
            id INTEGER PRIMARY KEY,
            code TEXT, name TEXT, domain TEXT, target_bo TEXT);
        CREATE TABLE menus (
            menu_code TEXT PRIMARY KEY, menu_name TEXT, menu_path TEXT,
            page_type TEXT, object_types TEXT, primary_object_type TEXT,
            bo_bindings TEXT, required_permissions TEXT,
            required_any_permission INTEGER, data_permission_hint TEXT,
            page_config TEXT, parent_menu TEXT, icon TEXT, color TEXT,
            description TEXT, sort_order INTEGER, is_active INTEGER,
            show_in_sidebar INTEGER, auto_generated INTEGER);
    """)
    conn.commit()
    return conn


class _KeepOpenConn:
    """sqlite3.connect 代理：迁移内部 close 不关闭共享兼容连接。"""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def close(self):
        pass


class _CompatSqliteModule:
    """仅替换迁移模块内的 sqlite3 引用，避免影响全局 sqlite3.connect（连接池）。"""

    def __init__(self, conn):
        self._conn = conn

    def connect(self, *args, **kwargs):
        return _KeepOpenConn(self._conn)


def _bind_migration_conn(monkeypatch, module, conn):
    monkeypatch.setattr(module, 'sqlite3', _CompatSqliteModule(conn))


def _seed_permissions(db_path, *codes, monkeypatch=None, conn=None):
    """[C3 / TP-28 2026-11-21] 用生成器把权限码落库，避免测试内联 raw SQL。"""
    from meta.core.seed_declaration import SeedDeclaration
    from meta.core.seed_generator import render_migration

    decl = SeedDeclaration(bo='demo', source='inline', permissions=tuple(codes))
    path = db_path.parent / 'perm_seed.py'
    path.write_text(render_migration(decl), encoding='utf-8')
    spec = importlib.util.spec_from_file_location('perm_seed', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if monkeypatch is not None and conn is not None:
        _bind_migration_conn(monkeypatch, module, conn)
    return module.migrate(db_path)


def test_declaration_loaded():
    declaration = load_declarations().get('customer_consignment_consumption')
    assert declaration is not None
    assert declaration.numbering['code'] == 'CCC'
    assert [item['code'] for item in declaration.types] == ['CCC_STD']
    assert 'customer_consignment_consumption:confirm' in declaration.permissions


def test_generated_migration_matches_declaration():
    module = _load_migration()
    declaration = load_declarations()['customer_consignment_consumption']
    assert [item['code'] for item in module.TYPES_HEADER] == \
        [item['code'] for item in declaration.types]
    assert module.NUMBERING['code'] == declaration.numbering['code']
    # 已执行迁移快照不可改（checksum 校验），新增权限由后续迁移补齐，见 v354
    assert set(module.PERMISSIONS) <= set(declaration.permissions)
    assert [item['code'] for item in module.CONTROL_PARAMETERS] == \
        [item['code'] for item in declaration.control_parameters]


def test_migration_is_idempotent(tmp_path, monkeypatch):
    module = _load_migration()
    db_path = tmp_path / 'seed.db'
    conn = _temp_db(tmp_path)
    db_path.touch(exist_ok=True)
    _bind_migration_conn(monkeypatch, module, conn)

    try:
        assert module.migrate(db_path) is True
        assert module.migrate(db_path) is True

        counts = {
            table: conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
            for table in ('type_definitions', 'number_sequences',
                          'permissions', 'control_parameter_defs')
        }
    finally:
        conn.close()
    assert counts == {
        'type_definitions': 1,
        'number_sequences': 1,
        'permissions': 2,
        'control_parameter_defs': 1,
    }


# ── [C8 / TP-17 2026-11-21] 菜单种子 ─────────────────────────────────────

def test_menu_seed_declared_for_consignment_bos():
    declarations = load_declarations()
    for bo, menu_code in MENU_CODES.items():
        assert bo in declarations, '缺少 seeds 声明: {0}'.format(bo)
        codes = [item.get('menu_code') for item in declarations[bo].menus]
        assert codes == [menu_code]


def test_menu_seed_missing_reports_error(tmp_path, monkeypatch):
    from meta.services.menu_auto_generator import MenuAutoGenerator

    conn = _temp_db(tmp_path)
    db_path = tmp_path / 'seed.db'
    db_path.touch(exist_ok=True)
    declaration = load_declarations()['customer_consignment_site']
    issues = check_declaration(declaration, conn)
    assert any(issue.level == 'ERROR' and
               issue.item.startswith('seeds.menus') for issue in issues)

    # 走真实菜单落库路径（INSERT OR IGNORE），避免测试内联 raw SQL。
    MenuAutoGenerator().persist_to_db(conn, [{
        'menu_code': 'customer_consignment_site-list',
        'menu_name': '客户寄售地点管理',
        'menu_path': '/customer-consignment-site',
    }], force=True)
    conn.commit()  # 释放写锁，供生成器另开连接补种权限
    # [C3 / TP-28 2026-11-21] 菜单权限联动校验：权限码须在库，用生成器补种。
    assert _seed_permissions(db_path,
                             'customer_consignment_site:read',
                             monkeypatch=monkeypatch, conn=conn) is True
    issues = check_declaration(declaration, conn)
    assert not [i for i in issues if i.item.startswith('seeds.menus')]
    conn.close()


def test_menu_auto_generator_is_idempotent(tmp_path):
    from meta.core.yaml_loader import (
        load_yaml_file, parse_aspects_yaml, parse_shared_properties,
    )
    from meta.services.menu_auto_generator import MenuAutoGenerator

    shared = parse_shared_properties(str(SCHEMA_DIR))
    aspects = parse_aspects_yaml(str(SCHEMA_DIR))
    generator = MenuAutoGenerator()
    menus = [
        generator.generate_object_list_menu(load_yaml_file(
            str(SCHEMA_DIR / '{0}.yaml'.format(bo)),
            shared_props=shared, aspects_defs=aspects))
        for bo in CONSIGNMENT_BOS
    ]
    assert [menu['menu_code'] for menu in menus] == \
        [MENU_CODES[bo] for bo in CONSIGNMENT_BOS]

    conn = _temp_db(tmp_path)
    generator.persist_to_db(conn, menus, force=True)
    generator.persist_to_db(conn, menus, force=True)
    count = conn.execute('SELECT COUNT(*) FROM menus').fetchone()[0]
    conn.close()
    assert count == len(CONSIGNMENT_BOS)
