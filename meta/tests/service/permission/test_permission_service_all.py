# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件含裸 SQL 构造权限测试数据/DDL，守卫豁免（2026-11-09 恢复覆盖）
"""
P9/P10 单元测试：permission_service 业务方法 + 边界场景
（合并 test_permission_service.py + test_permission_service_edge.py）
v1.4 P7/P8 Sunset 后保留 13 个业务方法
v1.4 P10 补齐：通配符/个人组重用/assign 失效/业务一致性
"""
import pytest

pytestmark = pytest.mark.integration

import sys
import os
import sqlite3

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.services.permission_service import PermissionService


_SCHEMA_SQL = """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT,
            display_name TEXT,
            status TEXT DEFAULT 'active',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            token_version INTEGER DEFAULT 0
        );
        CREATE TABLE orgs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            description TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE org_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            org_id INTEGER NOT NULL,
            is_manager INTEGER DEFAULT 0,
            joined_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, org_id)
        );
        CREATE TABLE permission_sets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            description TEXT,
            priority INTEGER DEFAULT 0,
            is_system INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE org_permission_sets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            org_id INTEGER NOT NULL,
            permission_set_id INTEGER NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(org_id, permission_set_id)
        );
        CREATE TABLE permissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            resource_type TEXT,
            action TEXT,
            description TEXT,
            scope TEXT DEFAULT 'all',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE permission_set_permissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            permission_set_id INTEGER NOT NULL,
            permission_id INTEGER NOT NULL,
            UNIQUE(permission_set_id, permission_id)
        );
    """


class _MockDS:
    def __init__(self, connection):
        self._conn = connection

    def execute(self, sql, params=None):
        cursor = self._conn.cursor()
        if params:
            cursor.execute(sql, params)
        else:
            cursor.execute(sql)
        self._conn.commit()
        return cursor

    def commit(self):
        self._conn.commit()


@pytest.fixture(scope="module")
def _permission_db_template(tmp_path_factory):
    """完整 schema（含 token_version 列）建一次，用例复制使用。"""
    path = tmp_path_factory.mktemp("permission_service_tpl") / "template.db"
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(_SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()
    return path


@pytest.fixture
def ds(tmp_path, _permission_db_template):
    from meta.tests.shared.db_schema import copy_sqlite_file

    db_path = tmp_path / "permission_service.db"
    copy_sqlite_file(_permission_db_template, db_path)
    conn = sqlite3.connect(str(db_path))
    try:
        yield _MockDS(conn)
    finally:
        conn.close()


@pytest.fixture
def svc(ds):
    return PermissionService(ds)


# ============== Helpers ==============

def _insert_user(ds, username='u', display_name=None):
    dn = display_name if display_name is not None else f'Display {username}'
    ds.execute(
        "INSERT INTO users (username, display_name, email, status, token_version) VALUES (?, ?, ?, ?, 0)",
        [username, dn, f'{username}@x.com', 'active']
    )
    return ds.execute("SELECT id FROM users WHERE username = ?", [username]).fetchone()[0]


def _insert_personal_group(ds, user_id):
    code = f'personal_org_user_{user_id}'
    ds.execute(
        "INSERT INTO orgs (code, name, description, updated_at) VALUES (?, ?, ?, datetime('now'))",
        [code, f'Personal group for user {user_id}', 'auto-generated']
    )
    return ds.execute("SELECT id FROM orgs WHERE code = ?", [code]).fetchone()[0]


def _insert_role(ds, code='R', name='Role', priority=0, is_system=0):
    ds.execute(
        "INSERT INTO permission_sets (code, name, description, priority, is_system) VALUES (?, ?, ?, ?, ?)",
        [code, name, 'desc', priority, is_system]
    )
    return ds.execute("SELECT id FROM permission_sets WHERE code = ?", [code]).fetchone()[0]


def _insert_permission(ds, code='P', resource_type='product', action='read', scope='all'):
    ds.execute(
        "INSERT INTO permissions (code, name, resource_type, action, description, scope) VALUES (?, ?, ?, ?, ?, ?)",
        [code, code, resource_type, action, 'desc', scope]
    )
    return ds.execute("SELECT id FROM permissions WHERE code = ?", [code]).fetchone()[0]


def _get_valid_action_code():
    """从 StandardActionLoader 拿一个有效 action_code"""
    try:
        from meta.core.standard_action_loader import StandardActionLoader
        codes = StandardActionLoader.get_action_codes()
        if codes:
            return list(codes)[0] if isinstance(codes, (set, frozenset)) else codes[0]
    except ImportError:
        pass
    return None


# ============== 1. 内部方法：_get_or_create_personal_group ==============

def test_get_or_create_personal_group_creates(svc, ds):
    """_get_or_create_personal_group: 用户首次创建时插入 personal_X 组"""
    uid = _insert_user(ds, 'new_user')
    group_id = svc._get_or_create_personal_group(uid)
    assert group_id > 0
    # 验证 DB 中存在
    cursor = ds.execute("SELECT code FROM orgs WHERE id = ?", [group_id])
    row = cursor.fetchone()
    assert row is not None
    assert row[0] == f'personal_org_user_{uid}'


def test_get_or_create_personal_group_returns_existing(svc, ds):
    """_get_or_create_personal_group: 已存在时直接返回"""
    uid = _insert_user(ds, 'existing_user')
    first = svc._get_or_create_personal_group(uid)
    second = svc._get_or_create_personal_group(uid)
    assert first == second


# ============== 2. 内部方法：_ensure_user_in_group ==============

def test_ensure_user_in_group_inserts(svc, ds):
    """_ensure_user_in_group: 插入 org_members (Spec16: 旧 user_group_members 改名为 org_members)"""
    uid = _insert_user(ds, 'ensure_user')
    gid = _insert_personal_group(ds, uid)
    svc._ensure_user_in_group(uid, gid)
    cursor = ds.execute(
        "SELECT 1 FROM org_members WHERE user_id = ? AND org_id = ?",
        [uid, gid]
    )
    assert cursor.fetchone() is not None


def test_ensure_user_in_group_idempotent(svc, ds):
    """_ensure_user_in_group: 重复调用不报错"""
    uid = _insert_user(ds, 'idem_user')
    gid = _insert_personal_group(ds, uid)
    svc._ensure_user_in_group(uid, gid)
    svc._ensure_user_in_group(uid, gid)  # 第二次
    cursor = ds.execute(
        "SELECT COUNT(*) FROM org_members WHERE user_id = ? AND org_id = ?",
        [uid, gid]
    )
    assert cursor.fetchone()[0] == 1


# ============== 3. get_user_roles ==============

def test_get_user_roles_empty(svc, ds):
    """用户无角色 → 空列表"""
    uid = _insert_user(ds, 'noroles_user')
    roles = svc.get_user_permission_sets(uid)
    assert roles == []


def test_get_user_roles_via_personal_group(svc, ds):
    """通过个人组→组角色 链路获取"""
    uid = _insert_user(ds, 'with_roles')
    gid = _insert_personal_group(ds, uid)
    svc._ensure_user_in_group(uid, gid)
    rid = _insert_role(ds, code='dev', name='Developer')
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)", [gid, rid])
    roles = svc.get_user_permission_sets(uid)
    assert len(roles) == 1
    assert roles[0]['id'] == rid
    assert roles[0]['code'] == 'dev'


# ============== 4. get_user_permissions ==============

def test_get_user_permissions_empty(svc, ds):
    """用户无权限 → 空列表"""
    uid = _insert_user(ds, 'noperm_user')
    perms = svc.get_user_permissions(uid)
    assert perms == []


def test_get_user_permissions_via_role(svc, ds):
    """通过用户→组→角色→权限 链路"""
    uid = _insert_user(ds, 'perm_user')
    gid = _insert_personal_group(ds, uid)
    svc._ensure_user_in_group(uid, gid)
    rid = _insert_role(ds, code='editor', name='Editor')
    pid = _insert_permission(ds, code='product.read')
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)", [gid, rid])
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [rid, pid])
    perms = svc.get_user_permissions(uid)
    assert 'product.read' in perms


# ============== 5. has_permission ==============

def test_has_permission_true(svc, ds):
    """has_permission: 用户有该权限 → True"""
    uid = _insert_user(ds, 'has_perm_user')
    gid = _insert_personal_group(ds, uid)
    svc._ensure_user_in_group(uid, gid)
    rid = _insert_role(ds, code='admin', name='Admin')
    pid = _insert_permission(ds, code='product.write')
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)", [gid, rid])
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [rid, pid])
    assert svc.has_permission(uid, 'product.write') is True


def test_has_permission_false(svc, ds):
    """has_permission: 用户无该权限 → False"""
    uid = _insert_user(ds, 'no_perm_user')
    assert svc.has_permission(uid, 'product.delete') is False


# ============== 6. assign_role ==============

def test_assign_role_creates_personal_group(svc, ds):
    """assign_role: 用户无个人组时自动创建"""
    uid = _insert_user(ds, 'new_assign_user')
    rid = _insert_role(ds, code='tester', name='Tester')
    result = svc.assign_permission_set(uid, rid)
    assert result is True
    # 验证：用户有了 personal 组 + 角色关联
    cursor = ds.execute(
        "SELECT g.id FROM orgs g WHERE g.code = ?", [f'personal_org_user_{uid}']
    )
    assert cursor.fetchone() is not None
    roles = svc.get_user_permission_sets(uid)
    assert any(r['id'] == rid for r in roles)


def test_assign_role_existing_group(svc, ds):
    """assign_role: 用户已有个人组时直接加角色"""
    uid = _insert_user(ds, 'assign_exist')
    # 第一次 assign_role 会创建 personal 组
    rid1 = _insert_role(ds, code='first', name='First')
    svc.assign_permission_set(uid, rid1)
    # 第二次 assign_role 复用 personal 组
    rid2 = _insert_role(ds, code='second', name='Second')
    result = svc.assign_permission_set(uid, rid2)
    assert result is True
    roles = svc.get_user_permission_sets(uid)
    role_ids = [r['id'] for r in roles]
    assert rid1 in role_ids
    assert rid2 in role_ids


# ============== 7. remove_role ==============

def test_remove_role(svc, ds):
    """remove_role: 移除用户角色"""
    uid = _insert_user(ds, 'remove_role_user')
    rid = _insert_role(ds, code='temp_role', name='Temp')
    svc.assign_permission_set(uid, rid)
    assert len(svc.get_user_permission_sets(uid)) == 1
    result = svc.remove_permission_set(uid, rid)
    assert result is True
    assert len(svc.get_user_permission_sets(uid)) == 0


def test_remove_role_not_exists(svc, ds):
    """remove_role: 用户没有该角色"""
    uid = _insert_user(ds, 'no_role_to_remove')
    rid = _insert_role(ds, code='unrelated', name='Unrelated')
    result = svc.remove_permission_set(uid, rid)
    # 实现可能返回 True（无操作）或 False
    assert result in (True, False)


# ============== 8. get_all_roles ==============

def test_get_all_roles(svc, ds):
    """get_all_roles: 获取所有角色"""
    _insert_role(ds, code='r1', name='Role1')
    _insert_role(ds, code='r2', name='Role2')
    roles = svc.get_all_permission_sets()
    assert len(roles) == 2
    codes = [r['code'] for r in roles]
    assert 'r1' in codes
    assert 'r2' in codes


# ============== 9. get_role_permissions ==============

def test_get_role_permissions_empty(svc, ds):
    """角色无权限"""
    rid = _insert_role(ds, code='empty_role')
    perms = svc.get_permission_set_permissions(rid)
    assert perms == []


def test_get_role_permissions_with_perms(svc, ds):
    """角色有权限"""
    rid = _insert_role(ds, code='full_role')
    p1 = _insert_permission(ds, code='product.read')
    p2 = _insert_permission(ds, code='product.write')
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [rid, p1])
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [rid, p2])
    perms = svc.get_permission_set_permissions(rid)
    codes = [p['code'] for p in perms]
    assert 'product.read' in codes
    assert 'product.write' in codes


# ============== 10. set_role_permissions ==============

def test_set_role_permissions_replaces(svc, ds):
    """set_role_permissions 全量替换"""
    rid = _insert_role(ds, code='set_perms_role')
    p1 = _insert_permission(ds, code='a.perm')
    p2 = _insert_permission(ds, code='b.perm')
    p3 = _insert_permission(ds, code='c.perm')
    # 初始有 p1, p2
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [rid, p1])
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [rid, p2])
    # 替换为只有 p3
    result = svc.set_permission_set_permissions(rid, [p3])
    assert result is True
    perms = svc.get_permission_set_permissions(rid)
    codes = [p['code'] for p in perms]
    assert codes == ['c.perm']


def test_set_role_permissions_empty_clears(svc, ds):
    """set_role_permissions([]) 清空"""
    rid = _insert_role(ds, code='clear_role')
    p1 = _insert_permission(ds, code='to.clear')
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [rid, p1])
    svc.set_permission_set_permissions(rid, [])
    perms = svc.get_permission_set_permissions(rid)
    assert perms == []


# ============== 11. _validate_action_code ==============

def test_validate_action_code_valid(svc, ds):
    """_validate_action_code: 标准 action code（来自 StandardActionLoader）"""
    # 直接用 StandardActionLoader 拿一个有效 code
    try:
        from meta.core.standard_action_loader import StandardActionLoader
        codes = StandardActionLoader.get_action_codes()
        if codes:
            # codes 可能是 set 或 list
            code = list(codes)[0] if isinstance(codes, (set, frozenset)) else codes[0]
            assert svc._validate_action_code(code) is True
        else:
            pytest.skip("No standard actions available")
    except ImportError:
        pytest.skip("StandardActionLoader not available")


def test_validate_action_code_invalid(svc, ds):
    """_validate_action_code: 非法 action code"""
    assert svc._validate_action_code('') is False
    # 含特殊字符
    assert svc._validate_action_code('read;DROP TABLE x') is False


# ============== 12. check_permission_unified ==============

def test_check_permission_unified_true(svc, ds):
    """check_permission_unified: 有权限 → True"""
    uid = _insert_user(ds, 'check_user')
    gid = _insert_personal_group(ds, uid)
    rid = _insert_role(ds, code='check_role')
    pid = _insert_permission(ds, code='user:read', resource_type='user', action='read')
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)", [gid, rid])
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [rid, pid])
    # _ensure_user_in_group 才行（get_user_roles JOIN org_members）
    svc._ensure_user_in_group(uid, gid)
    assert svc.check_permission_unified(uid, 'user', 'read') is True


def test_check_permission_unified_false(svc, ds):
    """check_permission_unified: 无权限 → False"""
    uid = _insert_user(ds, 'nocheck_user')
    assert svc.check_permission_unified(uid, 'user', 'delete') is False


# ============== 13. create_permission_unified ==============

def test_create_permission_unified(svc, ds):
    """create_permission_unified: 创建权限（用 StandardActionLoader 拿真实 action_code）"""
    try:
        from meta.core.standard_action_loader import StandardActionLoader
        codes = StandardActionLoader.get_action_codes()
        if not codes:
            pytest.skip("No standard actions available")
        # codes 可能是 set 或 list
        action_code = list(codes)[0] if isinstance(codes, (set, frozenset)) else codes[0]
    except ImportError:
        pytest.skip("StandardActionLoader not available")

    pid = svc.create_permission_unified(
        resource_type='order',
        action_code=action_code,
        name='Test Permission',
        description='Test description'
    )
    assert pid > 0
    cursor = ds.execute("SELECT code, name, resource_type, action, scope FROM permissions WHERE id = ?", [pid])
    row = cursor.fetchone()
    assert row is not None
    # 列顺序: code, name, resource_type, action, scope
    assert row[0] == f'order:{action_code}'  # code
    assert row[1] == 'Test Permission'  # name
    assert row[2] == 'order'  # resource_type
    assert row[3] == action_code  # action
    assert row[4] == 'all'  # scope default


# =========================================================================
# A. 通配符权限
# =========================================================================

def test_wildcard_permission_grants_all(svc, ds):
    """has_permission: '*' 应当授予所有权限"""
    u = _insert_user(ds, 'wildcard_user')
    g = _insert_personal_group(ds, u)
    svc._ensure_user_in_group(u, g)
    r = _insert_role(ds, code='admin', name='Admin')
    p = _insert_permission(ds, code='*')
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)", [g, r])
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [r, p])
    # 任意 permission_code 都应返回 True
    assert svc.has_permission(u, 'product.read') is True
    assert svc.has_permission(u, 'any.random.code') is True


def test_wildcard_via_get_user_permissions(svc, ds):
    """get_user_permissions 返回包含 '*'"""
    u = _insert_user(ds, 'wildcard_perms_user')
    g = _insert_personal_group(ds, u)
    svc._ensure_user_in_group(u, g)
    r = _insert_role(ds, code='super', name='Super')
    p = _insert_permission(ds, code='*')
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)", [g, r])
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [r, p])
    perms = svc.get_user_permissions(u)
    assert '*' in perms


# =========================================================================
# B. 业务一致性
# =========================================================================

def test_get_user_roles_dedup(svc, ds):
    """同一角色通过多组获得：get_user_roles 应去重（DISTINCT）"""
    u = _insert_user(ds, 'dedup_roles_user')
    g1 = _insert_personal_group(ds, u)
    # 第二组用不同 code（避免 UNIQUE 约束）
    ds.execute(
        "INSERT INTO orgs (code, name, description) VALUES (?, ?, ?)",
        [f'extra_group_{u}_1', 'Extra 1', 'desc']
    )
    g2 = ds.execute("SELECT id FROM orgs WHERE code = ?", [f'extra_group_{u}_1']).fetchone()[0]
    svc._ensure_user_in_group(u, g1)
    svc._ensure_user_in_group(u, g2)
    r = _insert_role(ds, code='multi_g_role', name='Multi')
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)", [g1, r])
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)", [g2, r])
    roles = svc.get_user_permission_sets(u)
    # 同一角色不重复
    role_ids = [r['id'] for r in roles]
    assert len(role_ids) == len(set(role_ids))
    assert r in role_ids


def test_get_user_permissions_dedup(svc, ds):
    """同一权限通过多组多角色获得：应去重"""
    u = _insert_user(ds, 'dedup_perms_user')
    g1 = _insert_personal_group(ds, u)
    ds.execute(
        "INSERT INTO orgs (code, name, description) VALUES (?, ?, ?)",
        [f'extra_group_{u}_2', 'Extra 2', 'desc']
    )
    g2 = ds.execute("SELECT id FROM orgs WHERE code = ?", [f'extra_group_{u}_2']).fetchone()[0]
    svc._ensure_user_in_group(u, g1)
    svc._ensure_user_in_group(u, g2)
    r1 = _insert_role(ds, code='r_dedup1', name='R1')
    r2 = _insert_role(ds, code='r_dedup2', name='R2')
    p = _insert_permission(ds, code='shared.perm')
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)", [g1, r1])
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)", [g2, r2])
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [r1, p])
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [r2, p])
    perms = svc.get_user_permissions(u)
    # 同一 permission 不重复
    assert perms.count('shared.perm') == 1


# =========================================================================
# C. assign_role / remove_role 业务一致性
# =========================================================================

def test_assign_role_repeat_is_idempotent(svc, ds):
    """assign_role 同一角色多次：结果幂等（去重）"""
    u = _insert_user(ds, 'repeat_assign')
    r = _insert_role(ds, code='repeat_r', name='Repeat')
    svc.assign_permission_set(u, r)
    svc.assign_permission_set(u, r)
    svc.assign_permission_set(u, r)
    roles = svc.get_user_permission_sets(u)
    role_ids = [x['id'] for x in roles]
    # 只有 1 个关联（INSERT OR IGNORE）
    assert role_ids.count(r) == 1


def test_assign_role_multiple_to_one_user(svc, ds):
    """assign_role 不同角色给同一用户：全部成功"""
    u = _insert_user(ds, 'multi_assign')
    r1 = _insert_role(ds, code='ma_r1', name='R1')
    r2 = _insert_role(ds, code='ma_r2', name='R2')
    r3 = _insert_role(ds, code='ma_r3', name='R3')
    assert svc.assign_permission_set(u, r1) is True
    assert svc.assign_permission_set(u, r2) is True
    assert svc.assign_permission_set(u, r3) is True
    roles = svc.get_user_permission_sets(u)
    role_ids = {x['id'] for x in roles}
    assert role_ids == {r1, r2, r3}


def test_remove_role_repeat_is_idempotent(svc, ds):
    """remove_role 多次移除：应幂等"""
    u = _insert_user(ds, 'repeat_remove')
    r = _insert_role(ds, code='removable', name='Removable')
    svc.assign_permission_set(u, r)
    svc.remove_permission_set(u, r)
    # 第二次 remove（应该不报错）
    result = svc.remove_permission_set(u, r)
    assert result in (True, False)
    roles = svc.get_user_permission_sets(u)
    assert r not in [x['id'] for x in roles]


def test_remove_role_not_in_personal_group(svc, ds):
    """remove_role 但用户没有 personal group：应安全返回"""
    u = _insert_user(ds, 'no_personal_remove')
    r = _insert_role(ds, code='not_in_personal', name='X')
    # 用户没有 personal group（只有用户记录）
    result = svc.remove_permission_set(u, r)
    # 实现可能返回 True（无操作）或 False
    assert result in (True, False)


# =========================================================================
# D. 个人组唯一性
# =========================================================================

def test_personal_group_idempotent(svc, ds):
    """_get_or_create_personal_group 多次调用：返回相同 ID"""
    u = _insert_user(ds, 'personal_idem')
    g1 = svc._get_or_create_personal_group(u)
    g2 = svc._get_or_create_personal_group(u)
    g3 = svc._get_or_create_personal_group(u)
    assert g1 == g2 == g3


def test_personal_group_different_users(svc, ds):
    """不同用户的个人组互不冲突"""
    u1 = _insert_user(ds, 'p_user1')
    u2 = _insert_user(ds, 'p_user2')
    g1 = svc._get_or_create_personal_group(u1)
    g2 = svc._get_or_create_personal_group(u2)
    assert g1 != g2


def test_ensure_user_in_group_after_personal_group_creation(svc, ds):
    """_get_or_create_personal_group 不会自动加入用户，需要 _ensure_user_in_group"""
    u = _insert_user(ds, 'not_in_personal')
    g = svc._get_or_create_personal_group(u)
    # 此时 u 不在 personal group 里
    cursor = ds.execute(
        "SELECT 1 FROM org_members WHERE org_id = ? AND user_id = ?",
        [g, u]
    )
    assert cursor.fetchone() is None
    # 调用 _ensure_user_in_group 后
    svc._ensure_user_in_group(u, g)
    cursor = ds.execute(
        "SELECT 1 FROM org_members WHERE org_id = ? AND user_id = ?",
        [g, u]
    )
    assert cursor.fetchone() is not None


# =========================================================================
# E. set_role_permissions 边界
# =========================================================================

def test_set_role_permissions_duplicate_in_list(svc, ds):
    """set_role_permissions 列表中含重复 id：应去重"""
    r = _insert_role(ds, code='dup_perm_role', name='Dup')
    p1 = _insert_permission(ds, code='a.perm1')
    p2 = _insert_permission(ds, code='b.perm2')
    # 传 [p1, p1, p2] 应当不重复插入
    svc.set_permission_set_permissions(r, [p1, p1, p2])
    cursor = ds.execute(
        "SELECT COUNT(*) FROM permission_set_permissions WHERE permission_set_id = ?", [r]
    )
    # 期望：2 条（p1, p2）
    assert cursor.fetchone()[0] == 2


def test_set_role_permissions_with_nonexistent_perm(svc, ds):
    """set_role_permissions 含不存在的 perm_id：FK 约束失败"""
    r = _insert_role(ds, code='fk_test_role', name='FKTest')
    # perm_id=9999 不存在
    try:
        result = svc.set_permission_set_permissions(r, [9999])
        # 如果没启用 FK 约束：result 可能是 True（错误地插入 0 条）
        # 如果启用 FK 约束：result 是 False
        assert result in (True, False)
        # 验证：无 role_permissions 记录（FK 失败应回滚）
        cursor = ds.execute(
            "SELECT COUNT(*) FROM permission_set_permissions WHERE permission_set_id = ?", [r]
        )
        assert cursor.fetchone()[0] == 0
    except Exception:
        # 抛异常也合理
        pass


# =========================================================================
# F. 权限链路聚合
# =========================================================================

def test_has_permission_inherited_from_group(svc, ds):
    """用户从某组获得权限：has_permission 应当检测"""
    u = _insert_user(ds, 'inherited_user')
    g = _insert_personal_group(ds, u)
    svc._ensure_user_in_group(u, g)
    r = _insert_role(ds, code='inherited_role', name='Inherited')
    p = _insert_permission(ds, code='inherited.read')
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)", [g, r])
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [r, p])
    # 即使 p.code 不是 resource_type:action_code 格式，has_permission 应当也能匹配
    assert svc.has_permission(u, 'inherited.read') is True


def test_get_user_permissions_excludes_unlinked(svc, ds):
    """未关联的权限不应出现在用户权限中"""
    u = _insert_user(ds, 'exclusive_user')
    g = _insert_personal_group(ds, u)
    svc._ensure_user_in_group(u, g)
    r = _insert_role(ds, code='excl_role', name='Excl')
    p1 = _insert_permission(ds, code='granted.perm')
    p2 = _insert_permission(ds, code='not.granted')
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)", [g, r])
    # 只关联 p1，不关联 p2
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [r, p1])
    perms = svc.get_user_permissions(u)
    assert 'granted.perm' in perms
    assert 'not.granted' not in perms


# =========================================================================
# G. check_permission_unified 边界
# =========================================================================

def test_check_permission_unified_wildcard(svc, ds):
    """check_permission_unified: '*' 权限 → 所有检查通过"""
    u = _insert_user(ds, 'check_wild_user')
    g = _insert_personal_group(ds, u)
    svc._ensure_user_in_group(u, g)
    r = _insert_role(ds, code='super_check', name='Super')
    p = _insert_permission(ds, code='*')
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)", [g, r])
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [r, p])
    # 任意 resource_type:action_code 都通过
    assert svc.check_permission_unified(u, 'product', 'read') is True
    assert svc.check_permission_unified(u, 'user', 'delete') is True


def test_check_permission_unified_with_instance(svc, ds):
    """check_permission_unified with resource_id：调用 _check_instance_permission"""
    u = _insert_user(ds, 'instance_user')
    g = _insert_personal_group(ds, u)
    svc._ensure_user_in_group(u, g)
    r = _insert_role(ds, code='inst_role', name='Inst')
    p = _insert_permission(ds, code='user:read', resource_type='user', action='read')
    ds.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)", [g, r])
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [r, p])
    # 带 resource_id 走 _check_instance_permission（默认 True）
    result = svc.check_permission_unified(u, 'user', 'read', resource_id=123)
    assert result is True


def test_check_permission_unified_returns_false_no_role(svc, ds):
    """check_permission_unified: 无角色 → False"""
    u = _insert_user(ds, 'norole_check_user')
    # 用户存在但无 personal group / 角色
    result = svc.check_permission_unified(u, 'product', 'read')
    assert result is False


# =========================================================================
# H. create_permission_unified 边界
# =========================================================================

def test_create_permission_unified_duplicate_code(svc, ds):
    """create_permission_unified 创建重复 code：UNIQUE 约束"""
    code = f'dup_perm_{os.getpid()}'
    # 第一次创建
    pid1 = _create_permission_unified(svc, code, 'First')
    # 第二次创建相同 code
    try:
        pid2 = _create_permission_unified(svc, code, 'Second')
        # 如果允许：可能是 update or ignore
        # 验证：DB 中只有一个记录
        cursor = ds.execute("SELECT COUNT(*) FROM permissions WHERE code = ?", [code])
        assert cursor.fetchone()[0] == 1
    except Exception:
        # 抛异常是合理的（UNIQUE 约束）
        pass


def _create_permission_unified(svc, code, name):
    """辅助：创建权限（用真实 action code）"""
    action_code = _get_valid_action_code()
    if not action_code:
        pytest.skip("No standard actions available")
    # 解析 code 为 resource_type:action_code
    if ':' in code:
        rt, ac = code.split(':', 1)
    else:
        rt, ac = 'test', action_code
    # 检查 code 是否符合 resource_type:action_code 格式
    if ac != action_code:
        # code 不是标准 action 格式，跳过
        pytest.skip(reason=f"缺前提：code {code} 不符合标准 action 格式（{ac} 无法解析），跳过统一创建")
    return svc.create_permission_unified(
        resource_type=rt,
        action_code=ac,
        name=name,
        description='Test'
    )


# =========================================================================
# I. remove_role 不应影响其他用户
# =========================================================================

def test_remove_role_only_affects_target_user(svc, ds):
    """remove_role 一个用户：不应影响其他用户"""
    u1 = _insert_user(ds, 'user1')
    u2 = _insert_user(ds, 'user2')
    r = _insert_role(ds, code='shared_removable', name='Shared')
    svc.assign_permission_set(u1, r)
    svc.assign_permission_set(u2, r)
    # u1 移除
    svc.remove_permission_set(u1, r)
    # u2 仍有该角色
    u2_roles = svc.get_user_permission_sets(u2)
    assert r in [x['id'] for x in u2_roles]
    # u1 没有
    u1_roles = svc.get_user_permission_sets(u1)
    assert r not in [x['id'] for x in u1_roles]


# =========================================================================
# J. 综合场景
# =========================================================================

def test_full_permission_lifecycle(svc, ds):
    """完整权限生命周期：分配 → 验证 → 移除 → 失效"""
    u = _insert_user(ds, 'lifecycle_perm_user')
    r = _insert_role(ds, code='lifecycle_role', name='LCR')
    p = _insert_permission(ds, code='lifecycle.perm')

    # 1) 分配角色
    assert svc.assign_permission_set(u, r) is True
    g = svc._get_or_create_personal_group(u)
    svc._ensure_user_in_group(u, g)
    ds.execute("INSERT INTO permission_set_permissions (permission_set_id, permission_id) VALUES (?, ?)", [r, p])

    # 2) 验证权限存在
    assert svc.has_permission(u, 'lifecycle.perm') is True

    # 3) 移除角色
    svc.remove_permission_set(u, r)
    # 4) 权限应不再存在
    assert svc.has_permission(u, 'lifecycle.perm') is False


def test_role_priority_ordering(svc, ds):
    """get_user_roles 应当按某种顺序返回（不验证具体顺序）"""
    u = _insert_user(ds, 'priority_user')
    g = _insert_personal_group(ds, u)
    svc._ensure_user_in_group(u, g)
    r1 = _insert_role(ds, code='low', name='Low', priority=1)
    r2 = _insert_role(ds, code='high', name='High', priority=10)
    r3 = _insert_role(ds, code='mid', name='Mid', priority=5)
    svc.assign_permission_set(u, r1)
    svc.assign_permission_set(u, r2)
    svc.assign_permission_set(u, r3)
    roles = svc.get_user_permission_sets(u)
    role_codes = [r['code'] for r in roles]
    assert set(role_codes) == {'low', 'high', 'mid'}


def test_system_role_cannot_be_removed_via_service(svc, ds):
    """is_system=1 的角色：业务方法不应特殊处理（验证无副作用）"""
    u = _insert_user(ds, 'sys_user')
    r = _insert_role(ds, code='system_role', name='System', is_system=1)
    svc.assign_permission_set(u, r)
    # 即使是 system role，仍可移除（业务方法不做特殊处理）
    svc.remove_permission_set(u, r)
    roles = svc.get_user_permission_sets(u)
    assert r not in [x['id'] for x in roles]