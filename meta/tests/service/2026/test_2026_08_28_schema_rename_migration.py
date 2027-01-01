# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件含裸 SQL 构造迁移测试数据/DDL，守卫豁免（2026-11-09 恢复覆盖）
"""
[Phase 1] DB schema rename migration 验证测试

覆盖:
- v070: roles 系列 6 张表 → permission_set_* / user_permission_sets
- v072: user_groups 系列 4 张表 → org* + 新增 org_type / org_scope 列
- v073: org_functions 新表 + administrative 默认职能回填
- downgrade 可逆

说明:
- 旧版本此测试直接复制主库再跑迁移；主库已是终态（无旧表），
  迁移会全部跳过，测试失去意义。现改为按旧版 schema 现场建库。
"""
import pytest

from meta.migrations import _migration_schema as _ms
from meta.migrations import v070__rename_roles_to_permission_sets as v070
from meta.migrations import v072__rename_user_groups_to_orgs as v072
from meta.migrations import v073__create_org_functions as v073
from meta.tests import test_db_support as _tds


LEGACY_DDL = """
CREATE TABLE roles (id INTEGER PRIMARY KEY, code TEXT, name TEXT);
CREATE TABLE role_permissions (role_id INTEGER, permission_id INTEGER);
CREATE TABLE role_data_permissions (role_id INTEGER, data_scope TEXT);
CREATE TABLE role_dimension_scopes (role_id INTEGER, dimension_type TEXT);
CREATE TABLE role_menu_permissions (role_id INTEGER, menu_code TEXT);
CREATE TABLE user_roles (user_id INTEGER, role_id INTEGER);
CREATE TABLE user_groups (id INTEGER PRIMARY KEY, code TEXT, name TEXT);
CREATE TABLE user_group_members (group_id INTEGER, user_id INTEGER);
CREATE TABLE group_roles (group_id INTEGER, role_id INTEGER);
CREATE TABLE group_data_permissions (group_id INTEGER, data_scope TEXT);
"""

LEGACY_DATA = """
INSERT INTO roles (id, code, name) VALUES (1, 'admin', '管理员');
INSERT INTO roles (id, code, name) VALUES (2, 'viewer', '只读');
INSERT INTO user_roles (user_id, role_id) VALUES (1, 1);
INSERT INTO user_roles (user_id, role_id) VALUES (2, 2);
INSERT INTO role_permissions (role_id, permission_id) VALUES (1, 10);
INSERT INTO role_permissions (role_id, permission_id) VALUES (1, 11);
INSERT INTO role_permissions (role_id, permission_id) VALUES (2, 10);
INSERT INTO user_groups (id, code, name) VALUES (1, 'dept_a', '研发部');
INSERT INTO user_groups (id, code, name) VALUES (2, 'team_b', '测试组');
INSERT INTO user_group_members (group_id, user_id) VALUES (1, 1);
INSERT INTO group_roles (group_id, role_id) VALUES (1, 1);
"""


@pytest.fixture
def fresh_db(tmp_path):
    """旧版 schema 的临时 DB（双后端兼容连接）"""
    conn = _tds.new_compat_conn('legacy_schema_rename.db', tmp_path=tmp_path)
    conn.executescript(LEGACY_DDL)
    conn.executescript(LEGACY_DATA)
    conn.commit()
    return conn


def _has_any(conn, names):
    return any(_ms.has_table(conn, name) for name in names)


def test_rename_roles_to_permission_sets(fresh_db):
    """6 张 role 旧表 RENAME 成功"""
    conn = fresh_db
    assert v070.migrate_conn(conn) is True

    for new_name in ['permission_sets', 'permission_set_permissions',
                     'permission_set_data_permissions',
                     'permission_set_dimension_scopes',
                     'permission_set_menu_permissions',
                     'user_permission_sets']:
        assert _ms.has_table(conn, new_name), f"New table {new_name} missing"

    for old_name in ['roles', 'role_permissions', 'role_data_permissions',
                     'role_dimension_scopes', 'role_menu_permissions',
                     'user_roles']:
        assert not _ms.has_table(conn, old_name), \
            f"Old table {old_name} should be renamed"


def test_data_preserved_after_rename(fresh_db):
    """RENAME 不丢数据"""
    conn = fresh_db
    old_count = conn.execute("SELECT COUNT(*) FROM roles").fetchone()[0]
    old_users_count = conn.execute("SELECT COUNT(*) FROM user_roles").fetchone()[0]
    old_perm_count = conn.execute("SELECT COUNT(*) FROM role_permissions").fetchone()[0]

    assert v070.migrate_conn(conn) is True

    new_count = conn.execute("SELECT COUNT(*) FROM permission_sets").fetchone()[0]
    new_users_count = conn.execute(
        "SELECT COUNT(*) FROM user_permission_sets"
    ).fetchone()[0]
    new_perm_count = conn.execute(
        "SELECT COUNT(*) FROM permission_set_permissions"
    ).fetchone()[0]

    assert new_count == old_count
    assert new_users_count == old_users_count
    assert new_perm_count == old_perm_count


def test_rename_user_groups_to_orgs(fresh_db):
    """user_groups 系列 RENAME + 新增 org_type / org_scope 列"""
    conn = fresh_db
    assert v072.migrate_conn(conn) is True

    assert _ms.has_table(conn, 'orgs')
    assert _ms.has_table(conn, 'org_members')
    assert _ms.has_table(conn, 'org_permission_sets')
    assert _ms.has_table(conn, 'org_data_permissions')
    assert not _has_any(conn, [
        'user_groups', 'user_group_members', 'group_roles',
        'group_data_permissions'])

    cols = set(_ms.table_columns(conn, 'orgs'))
    assert 'org_type' in cols
    assert 'org_scope' in cols


def test_org_functions_table_created(fresh_db):
    """org_functions 表 + administrative 默认职能回填"""
    conn = fresh_db
    assert v072.migrate_conn(conn) is True
    assert v073.migrate_conn(conn) is True

    assert _ms.has_table(conn, 'org_functions')

    cols = set(_ms.table_columns(conn, 'org_functions'))
    admin_rows = conn.execute(
        "SELECT COUNT(*) FROM org_functions "
        "WHERE function_type = 'administrative' AND is_primary = 1"
    ).fetchone()[0]
    org_count = conn.execute("SELECT COUNT(*) FROM orgs").fetchone()[0]

    assert {'id', 'org_id', 'function_type', 'is_primary',
            'effective_from', 'effective_to'}.issubset(cols)
    assert admin_rows == org_count


def test_down_migration_reversible(fresh_db):
    """downgrade 可逆（恢复 roles）"""
    conn = fresh_db
    assert v070.migrate_conn(conn) is True
    assert v070.downgrade_conn(conn) is True
    assert _ms.has_table(conn, 'roles')
    assert not _ms.has_table(conn, 'permission_sets')
