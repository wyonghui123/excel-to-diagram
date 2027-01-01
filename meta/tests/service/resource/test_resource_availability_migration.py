# -*- coding: utf-8 -*-
"""v180 资源可用性例外迁移测试（建表 / 枚举 / 权限 / 菜单 / 幂等 / 回滚）

依据: docs/specs/spec-unified-resource-model-2026-11-01-v1.0.md
      §FR-005 产能与可用性 / §9.3 数据模型表 / §9.5 实施顺序

口径:
  用最小基础设施表（menus / menu_permissions / permissions / permission_sets /
  permission_set_permissions / enum_types / enum_values）在临时库重放 migrate ——
  验证 1 表 + 2 索引 + 2 组枚举（7 值）+ 4 权限 + 1 菜单挂主数据，
  复跑只 SKIP；回滚删表 / 菜单 / 权限。
  不写真实开发库；本文件不含裸 SQL DML（播种经 factories）。
"""
import os
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

from meta.migrations import _migration_schema as _ms  # noqa: E402
from meta.migrations.v180__resource_availability import (  # noqa: E402
    AVAILABILITY_TABLE,
    ENUM_SEEDS,
    INDEXES,
    MENUS,
    PARENT_MENU,
    PERMISSIONS,
    TABLES,
    UNIQUE_KEYS,
    migrate_conn,
    rollback_conn,
    verify_conn,
)
from meta.tests import test_db_support as _tds  # noqa: E402
from meta.tests.factories._pricing_p2_helpers import seed_row  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
SCHEMA_DIR = os.path.join(ROOT, "meta", "schemas")

# bo_id -> 该对象 yaml 中所有枚举字段的 (field_id, enum_type_id)
ENUM_FIELDS_BY_BO = {
    'resource_availability': [('availability_type', 'availability_type'),
                              ('source', 'availability_source')],
}

INFRA_DDL = (
    """
CREATE TABLE menus (
    id INTEGER PRIMARY KEY,
    menu_code VARCHAR(200) UNIQUE NOT NULL,
    menu_name VARCHAR(200) NOT NULL,
    menu_path VARCHAR(200),
    page_type VARCHAR(200) NOT NULL DEFAULT 'object_list',
    object_types TEXT,
    primary_object_type VARCHAR(200),
    bo_bindings TEXT,
    required_permissions TEXT,
    required_any_permission INTEGER DEFAULT 0,
    data_permission_hint TEXT,
    page_config TEXT,
    parent_menu VARCHAR(200),
    icon VARCHAR(200),
    color VARCHAR(200),
    description VARCHAR(200),
    sort_order INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    show_in_sidebar INTEGER DEFAULT 1,
    auto_generated INTEGER DEFAULT 0
)
""",
    """
CREATE TABLE menu_permissions (
    menu_code VARCHAR(200) UNIQUE NOT NULL,
    menu_name VARCHAR(200) NOT NULL,
    menu_path VARCHAR(200) NOT NULL,
    required_permissions TEXT,
    required_any_permission INTEGER DEFAULT 0,
    parent_menu VARCHAR(200),
    icon VARCHAR(200),
    sort_order INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    data_permission_hint TEXT,
    created_at DATETIME,
    updated_at DATETIME
)
""",
    """
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY,
    code VARCHAR(200) UNIQUE NOT NULL,
    name VARCHAR(200) NOT NULL,
    resource_type VARCHAR(200),
    action VARCHAR(200)
)
""",
    """
CREATE TABLE permission_sets (
    id INTEGER PRIMARY KEY,
    code VARCHAR(200) UNIQUE NOT NULL,
    name VARCHAR(200) NOT NULL,
    description TEXT,
    is_active INTEGER DEFAULT 1,
    is_system INTEGER DEFAULT 0
)
""",
    """
CREATE TABLE permission_set_permissions (
    id INTEGER PRIMARY KEY,
    permission_set_id INTEGER NOT NULL,
    permission_id INTEGER NOT NULL,
    granted INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME
)
""",
    """
CREATE TABLE enum_types (
    id VARCHAR(200) PRIMARY KEY,
    name VARCHAR(200) NOT NULL,
    category VARCHAR(200) NOT NULL,
    mutability VARCHAR(200) NOT NULL,
    dimension_schema TEXT,
    description TEXT,
    created_at DATETIME
)
""",
    """
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY,
    enum_type_id VARCHAR(200) NOT NULL,
    code VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    name_en VARCHAR(200),
    dimensions TEXT,
    sort_order INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    is_system INTEGER DEFAULT 0,
    parent_code VARCHAR(200),
    metadata TEXT,
    created_at DATETIME
)
""",
)


def _make_db(tmp_path: Path):
    conn = _tds.new_compat_conn('resource_availability.db', tmp_path=tmp_path)
    try:
        for ddl in INFRA_DDL:
            conn.execute(ddl)
        seed_row(conn, 'menus', menu_code=PARENT_MENU, menu_name='主数据',
                 menu_path='', page_type='multi_object_hub', is_active=1,
                 show_in_sidebar=1)
        seed_row(conn, 'permission_sets', code='admin', name='管理员', is_active=1)
        seed_row(conn, 'permission_sets', code='default', name='默认权限集',
                 is_active=1)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return conn


def _scalar(conn, sql: str, params=()):
    return conn.execute(sql, params).fetchone()


def _table_names(conn) -> set:
    names = set()
    for table in [AVAILABILITY_TABLE] + [
            t for t in ('menus', 'menu_permissions', 'permissions',
                        'permission_sets', 'permission_set_permissions',
                        'enum_types', 'enum_values')]:
        if _ms.has_table(conn, table):
            names.add(table)
    return names


def _index_names(conn) -> set:
    return set(_ms.all_index_names(conn))


def _load_raw(bo_id):
    with open(os.path.join(SCHEMA_DIR, bo_id + '.yaml'), 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


def _field(schema, field_id):
    for f in schema.get('fields') or []:
        if f.get('id') == field_id:
            return f
    return None


def test_fresh_creates_table_indexes_enums_permissions_menu(tmp_path):
    conn = _make_db(tmp_path)
    assert migrate_conn(conn) is True

    names = _table_names(conn)
    assert AVAILABILITY_TABLE in names
    assert len(TABLES) == 1

    index_names = _index_names(conn)
    for name, _table, _sql in INDEXES:
        assert name in index_names, '缺索引 {0}'.format(name)
    assert len(INDEXES) == 2
    assert UNIQUE_KEYS == ()

    assert _scalar(conn, 'SELECT COUNT(*) FROM enum_types')[0] == len(ENUM_SEEDS)
    assert len(ENUM_SEEDS) == 2
    expected_values = sum(len(seed[3]) for seed in ENUM_SEEDS)
    assert expected_values == 7
    assert _scalar(conn, 'SELECT COUNT(*) FROM enum_values')[0] == expected_values

    assert _scalar(conn, 'SELECT COUNT(*) FROM permissions')[0] == len(PERMISSIONS)
    assert len(PERMISSIONS) == 4
    for code, _name, _rtype, _action in PERMISSIONS:
        assert _scalar(conn, 'SELECT 1 FROM permissions WHERE code=?', (code,))

    for set_code in ('admin', 'default'):
        set_row = _scalar(
            conn, 'SELECT id FROM permission_sets WHERE code=?', (set_code,))
        assert set_row, '缺权限集 {0}'.format(set_code)
        assert _scalar(
            conn, 'SELECT COUNT(*) FROM permission_set_permissions '
                'WHERE permission_set_id=?', (set_row[0],)
        )[0] == len(PERMISSIONS)

    assert _scalar(conn, 'SELECT COUNT(*) FROM menus WHERE parent_menu=?',
                   (PARENT_MENU,))[0] == len(MENUS)
    assert len(MENUS) == 1
    assert _scalar(conn, 'SELECT COUNT(*) FROM menu_permissions')[0] == len(MENUS)
    assert verify_conn(conn) is True


def test_menu_fields_and_ordering(tmp_path):
    conn = _make_db(tmp_path)
    assert migrate_conn(conn) is True

    rows = conn.execute(
        'SELECT menu_code, menu_path, sort_order, show_in_sidebar, '
        'page_type, primary_object_type FROM menus WHERE parent_menu=?',
        (PARENT_MENU,)).fetchall()

    assert len(rows) == 1
    row = rows[0]
    assert row[0] == 'resource-availability-list'
    assert row[1] == '/master-data/resource-availability'
    assert row[2] == 101
    assert row[3] == 0
    assert row[4] == 'object_list'
    assert row[5] == 'resource_availability'
    assert _scalar(conn, 'SELECT is_active FROM menus WHERE menu_code=?',
                   ('resource-availability-list',))[0] == 1


def test_enum_seeds_match_schema_declarations():
    """type id 与 schema 的 enum_type_id 一字不差，取值顺序与 enum_values 一致。"""
    seeds = {seed[0]: [v[0] for v in seed[3]] for seed in ENUM_SEEDS}
    assert set(seeds) == {t for _bo, fields in ENUM_FIELDS_BY_BO.items()
                          for _fid, t in fields}
    for bo_id, fields in ENUM_FIELDS_BY_BO.items():
        schema = _load_raw(bo_id)
        for field_id, type_id in fields:
            field = _field(schema, field_id)
            assert field is not None, '{0}.{1} 缺失'.format(bo_id, field_id)
            assert field['value_help']['source']['enum_type_id'] == type_id
            assert [v['value'] for v in field['enum_values']] == seeds[type_id], \
                '{0} 取值与枚举种子不一致'.format(type_id)


def test_permission_codes_two_segment(tmp_path):
    conn = _make_db(tmp_path)
    assert migrate_conn(conn) is True
    for action in ('read', 'create', 'update', 'delete'):
        code = 'resource_availability:resource_availability_{0}'.format(action)
        assert _scalar(conn, 'SELECT action, resource_type FROM permissions '
                             'WHERE code=?', (code,)) == (action, 'resource_availability')


def test_rerun_is_idempotent(tmp_path):
    conn = _make_db(tmp_path)
    assert migrate_conn(conn) is True

    def snapshot():
        return (
            _scalar(conn, 'SELECT COUNT(*) FROM menus')[0],
            _scalar(conn, 'SELECT COUNT(*) FROM menu_permissions')[0],
            _scalar(conn, 'SELECT COUNT(*) FROM permissions')[0],
            _scalar(conn, 'SELECT COUNT(*) FROM permission_set_permissions')[0],
            _scalar(conn, 'SELECT COUNT(*) FROM enum_types')[0],
            _scalar(conn, 'SELECT COUNT(*) FROM enum_values')[0],
            len(_index_names(conn)),
            len(_table_names(conn)),
        )

    before = snapshot()
    assert migrate_conn(conn) is True
    assert snapshot() == before
    assert verify_conn(conn) is True


def test_rollback_drops_table_menu_permissions(tmp_path):
    conn = _make_db(tmp_path)
    assert migrate_conn(conn) is True

    assert rollback_conn(conn) is True

    assert AVAILABILITY_TABLE not in _table_names(conn)
    assert _scalar(conn, 'SELECT 1 FROM menus WHERE menu_code=?',
                   ('resource-availability-list',)) is None
    assert _scalar(conn, 'SELECT COUNT(*) FROM menu_permissions')[0] == 0
    assert _scalar(conn, 'SELECT COUNT(*) FROM permissions')[0] == 0
    assert _scalar(conn, 'SELECT COUNT(*) FROM permission_set_permissions')[0] == 0
    # 枚举种子保留（可能已被其他对象引用）
    assert _scalar(conn, 'SELECT COUNT(*) FROM enum_types')[0] == len(ENUM_SEEDS)
    assert verify_conn(conn) is False
