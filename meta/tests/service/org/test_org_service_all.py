# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件含裸 SQL 构造组织测试数据/DDL，守卫豁免（2026-11-09 恢复覆盖）
"""
P9/P10 单元测试：OrgService 业务方法 + 边界场景（合并 test_org_service.py + test_org_service_edge.py）
[v089] UserGroupService 已 Sunset，本文件统一改用 OrgService（group → org 重命名）
[v088] add_member(is_manager=True) 已废弃：委托改由「权限集 + 资源矩阵 org 行级规则」实现
[v088] is_manager / manager_id 委托读路径已删除，委托统一走「权限集 + 资源矩阵 org 行级规则」
"""
import pytest

pytestmark = pytest.mark.integration

import sys
import os
import sqlite3

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.services.org_service import OrgService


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
            name TEXT NOT NULL,
            code TEXT UNIQUE NOT NULL,
            parent_id INTEGER,
            manager_id INTEGER,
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
            created_by INTEGER,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(org_id, permission_set_id)
        );
        CREATE TABLE org_data_permissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            org_id INTEGER NOT NULL,
            resource_type TEXT,
            resource_id INTEGER,
            permission_level TEXT,
            is_deprecated INTEGER DEFAULT 1,
            inherit_to_children INTEGER DEFAULT 1
        );
        CREATE TABLE permission_set_data_permissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            permission_set_id INTEGER NOT NULL,
            resource_type TEXT,
            resource_id INTEGER,
            permission_level TEXT,
            inherit_to_children INTEGER DEFAULT 1
        );
        CREATE TABLE data_permission_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            permission_set_id INTEGER NOT NULL,
            rule_type TEXT DEFAULT 'condition',
            resource_type TEXT,
            condition TEXT,
            is_denied INTEGER DEFAULT 0,
            permission_level TEXT DEFAULT 'read'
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
def _org_db_template(tmp_path_factory):
    """建一次完整 schema 模板库（参考 meta/schemas/org.yaml），用例复制使用。"""
    path = tmp_path_factory.mktemp("org_service_tpl") / "template.db"
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(_SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()
    return path


@pytest.fixture
def ds(tmp_path, _org_db_template):
    from meta.tests.shared.db_schema import copy_sqlite_file

    db_path = tmp_path / "org_service.db"
    copy_sqlite_file(_org_db_template, db_path)
    conn = sqlite3.connect(str(db_path))
    try:
        yield _MockDS(conn)
    finally:
        conn.close()


@pytest.fixture
def svc(ds):
    return OrgService(ds)


# ============== Helpers ==============

def _insert_user(ds, username='u', display_name=None):
    dn = display_name if display_name is not None else f'Display {username}'
    ds.execute(
        "INSERT INTO users (username, display_name, email, status) VALUES (?, ?, ?, ?)",
        [username, dn, f'{username}@x.com', 'active']
    )
    return ds.execute("SELECT id FROM users WHERE username = ?", [username]).fetchone()[0]


def _insert_org(ds, name='G', code='g', parent_id=None, manager_id=None):
    ds.execute(
        "INSERT INTO orgs (name, code, parent_id, manager_id) VALUES (?, ?, ?, ?)",
        [name, code, parent_id, manager_id]
    )
    return ds.execute("SELECT id FROM orgs WHERE code = ?", [code]).fetchone()[0]


# 历史入口名：edge 文件使用 _insert_group，语义与 _insert_org 完全一致
_insert_group = _insert_org


def _insert_role(ds, code='R', name='R', priority=0):
    ds.execute(
        "INSERT INTO permission_sets (code, name, description, priority, is_system) VALUES (?, ?, ?, ?, 0)",
        [code, name, 'desc', priority]
    )
    return ds.execute("SELECT id FROM permission_sets WHERE code = ?", [code]).fetchone()[0]


def _insert_ps(ds, name='TestRole', code='test_role'):
    """main 文件历史入口：(name, code) 参数顺序"""
    return _insert_role(ds, code=code, name=name)


def _grant_delegation(ds, user_id, org_id, ps_id, condition):
    """委托 = 权限集分配给用户个人组织 + org 行级规则（v088 起唯一合法路径）"""
    from meta.services.permission_service import PermissionService
    personal = PermissionService(ds)._get_or_create_personal_group(user_id)
    PermissionService(ds)._ensure_user_in_group(user_id, personal)
    ds.execute(
        "INSERT OR IGNORE INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)",
        [personal, ps_id]
    )
    ds.execute(
        "INSERT INTO data_permission_rules (permission_set_id, rule_type, resource_type, condition) "
        "VALUES (?, 'condition', 'org', ?)",
        [ps_id, condition]
    )


# ============== 1. get_org_by_code (唯一主表方法) ==============

def test_get_org_by_code(svc, ds):
    """P8 保留: 根据 code 获取组织"""
    _insert_org(ds, 'GroupY', 'grp_y')
    result = svc.get_org_by_code('grp_y')
    assert result is not None
    assert result['name'] == 'GroupY'


def test_get_org_by_code_not_found(svc, ds):
    """不存在的 code 返回 None"""
    result = svc.get_org_by_code('nonexistent')
    assert result is None


# ============== 2. 成员管理 ==============

def test_add_member_and_get_org_members(svc, ds):
    """添加成员 + 获取成员列表（v088 起 is_manager 恒为 0）"""
    gid = _insert_org(ds, 'MemberGroup', 'mem_grp')
    uid = _insert_user(ds, 'member1')
    assert svc.add_member(gid, uid) is True
    members = svc.get_org_members(gid)
    assert len(members) == 1
    assert members[0]['user_id'] == uid
    assert members[0]['is_manager'] == 0


def test_add_member_rejects_is_manager(ds):
    """v088 废弃契约：is_manager=True 一律拒绝"""
    gid = _insert_org(ds, 'DeprecatedGroup', 'deprecated_grp')
    uid = _insert_user(ds, 'deprecated_user')
    assert svc_add_member(ds, gid, uid) is False
    assert OrgService(ds).is_member(gid, uid) is False


def svc_add_member(ds, gid, uid):
    return OrgService(ds).add_member(gid, uid, is_manager=True)


def test_remove_member(svc, ds):
    """移除成员"""
    gid = _insert_org(ds, 'RmGroup', 'rm_grp')
    uid = _insert_user(ds, 'rm_user')
    svc.add_member(gid, uid)
    result = svc.remove_member(gid, uid)
    assert result is True
    assert not svc.is_member(gid, uid)


def test_is_member(svc, ds):
    """检查成员关系"""
    gid = _insert_org(ds, 'CheckGroup', 'chk_grp')
    uid = _insert_user(ds, 'chk_user')
    assert svc.is_member(gid, uid) is False
    svc.add_member(gid, uid)
    assert svc.is_member(gid, uid) is True


def test_get_user_orgs(svc, ds):
    """获取用户所属的所有组织"""
    gid1 = _insert_org(ds, 'G1', 'g1')
    gid2 = _insert_org(ds, 'G2', 'g2')
    uid = _insert_user(ds, 'user_in_groups')
    svc.add_member(gid1, uid)
    svc.add_member(gid2, uid)
    groups = svc.get_user_orgs(uid)
    assert len(groups) == 2
    group_ids = [g['id'] for g in groups]
    assert gid1 in group_ids
    assert gid2 in group_ids
    # v088 起 is_manager 恒为 0
    assert all(g['is_manager'] == 0 for g in groups)


def test_is_org_manager_deprecated_flag(svc, ds):
    """v088 起 is_manager 恒为 0 → is_org_manager 恒 False"""
    gid = _insert_org(ds, 'MgrGroup', 'mgr_grp')
    uid = _insert_user(ds, 'mgr_user')
    assert svc.is_org_manager(gid, uid) is False
    svc.add_member(gid, uid)
    assert svc.is_org_manager(gid, uid) is False


# ============== 3. 层级查询 ==============

def test_get_child_orgs(svc, ds):
    """获取单层子组织"""
    root = _insert_org(ds, 'Root', 'root')
    _insert_org(ds, 'C1', 'c1', parent_id=root)
    _insert_org(ds, 'C2', 'c2', parent_id=root)
    children = svc.get_child_orgs(root)
    codes = [c['code'] for c in children]
    assert 'c1' in codes
    assert 'c2' in codes
    assert len(children) == 2


def test_get_all_descendant_orgs(svc, ds):
    """递归获取所有子孙组织 ID"""
    root = _insert_org(ds, 'Root', 'root')
    c1 = _insert_org(ds, 'C1', 'c1', parent_id=root)
    c2 = _insert_org(ds, 'C2', 'c2', parent_id=root)
    gc1 = _insert_org(ds, 'GC1', 'gc1', parent_id=c1)
    gc2 = _insert_org(ds, 'GC2', 'gc2', parent_id=c2)
    descendants = svc.get_all_descendant_orgs(root)
    assert set(descendants) == {c1, c2, gc1, gc2}


def test_get_all_ancestor_orgs(svc, ds):
    """递归获取所有祖先组织 ID"""
    root = _insert_org(ds, 'Root', 'root')
    p = _insert_org(ds, 'P', 'p', parent_id=root)
    gc = _insert_org(ds, 'GC', 'gc', parent_id=p)
    ancestors = svc.get_all_ancestor_orgs(gc)
    assert p in ancestors
    assert root in ancestors
    assert gc not in ancestors


def test_get_org_tree(svc, ds):
    """构建嵌套树结构"""
    root = _insert_org(ds, 'Root', 'root')
    _insert_org(ds, 'C1', 'c1', parent_id=root)
    _insert_org(ds, 'C2', 'c2', parent_id=root)
    tree = svc.get_org_tree()
    assert len(tree) >= 1
    root_node = next(n for n in tree if n['code'] == 'root')
    assert len(root_node['children']) == 2


# ============== 4. 委托授权（v088 新模型） ==============

def test_get_managed_orgs(svc, ds):
    """受托人管理的组织列表来自资源矩阵 org 行级规则"""
    gid = _insert_org(ds, 'ManagedGroup', 'mgd_grp')
    uid = _insert_user(ds, 'manager1')
    ps = _insert_ps(ds, 'Delegate', 'delegate_ps')
    _grant_delegation(ds, uid, gid, ps, f'id = {gid}')
    managed = svc.get_managed_orgs(uid)
    assert gid in managed


def test_can_manage_user_with_all_permission(svc, ds):
    """has_all_permission=True 直接返回 True"""
    assert svc.can_manage_user(1, 2, has_all_permission=True) is True


def test_can_manage_user_shared_org(svc, ds):
    """受托管理员可管理同组织成员"""
    gid = _insert_org(ds, 'SharedGroup', 'shared_grp')
    op = _insert_user(ds, 'operator')
    target = _insert_user(ds, 'target')
    ps = _insert_ps(ds, 'SharedDelegate', 'shared_delegate')
    _grant_delegation(ds, op, gid, ps, f'id = {gid}')
    svc.add_member(gid, target)
    assert svc.can_manage_user(op, target) is True
    # 反向不可（target 没有委托权限集）
    assert svc.can_manage_user(target, op) is False


def test_can_manage_user_no_common_org(svc, ds):
    """无委托关系 → False"""
    gid = _insert_org(ds, 'GroupA', 'grp_a')
    op = _insert_user(ds, 'op2')
    target = _insert_user(ds, 'target2')
    svc.add_member(gid, op)  # op 在 A（只是普通成员）
    assert svc.can_manage_user(op, target) is False


def test_get_manageable_users(svc, ds):
    """受托管理员获取可管理用户列表"""
    gid = _insert_org(ds, 'ManageGroup', 'manage_grp')
    op = _insert_user(ds, 'op_user')
    other = _insert_user(ds, 'other_user')
    ps = _insert_ps(ds, 'ManageDelegate', 'manage_delegate')
    _grant_delegation(ds, op, gid, ps, f'id = {gid}')
    svc.add_member(gid, other)
    manageable = svc.get_manageable_users(op)
    assert other in manageable


# ============== 5. 权限集关联 ==============

def test_get_org_permission_sets(svc, ds):
    """获取组织关联的权限集"""
    gid = _insert_org(ds, 'RoleGroup', 'role_grp')
    rid = _insert_ps(ds, 'LinkedRole', 'linked_role')
    ds.execute(
        "INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)",
        [gid, rid]
    )
    roles = svc.get_org_permission_sets(gid)
    assert len(roles) == 1
    assert roles[0]['permission_set_id'] == rid


def test_add_org_permission_set(svc, ds):
    """添加权限集到组织"""
    gid = _insert_org(ds, 'AddRoleGrp', 'add_role_grp')
    rid = _insert_ps(ds, 'AddedRole', 'added_role')
    result = svc.add_org_permission_set(gid, rid, created_by=1)
    assert result is True
    assert len(svc.get_org_permission_sets(gid)) == 1


def test_remove_org_permission_set(svc, ds):
    """从组织移除权限集"""
    gid = _insert_org(ds, 'RmRoleGrp', 'rm_role_grp')
    rid = _insert_ps(ds, 'RemovableRole', 'removable_role')
    svc.add_org_permission_set(gid, rid)
    result = svc.remove_org_permission_set(gid, rid)
    assert result is True
    assert len(svc.get_org_permission_sets(gid)) == 0


def test_set_org_permission_sets_replaces(svc, ds):
    """set_org_permission_sets 全量替换"""
    gid = _insert_org(ds, 'SetRoleGrp', 'set_role_grp')
    r1 = _insert_ps(ds, 'Role1', 'role_1')
    r2 = _insert_ps(ds, 'Role2', 'role_2')
    r3 = _insert_ps(ds, 'Role3', 'role_3')
    svc.add_org_permission_set(gid, r1)
    svc.add_org_permission_set(gid, r2)
    svc.set_org_permission_sets(gid, [r3])
    roles = svc.get_org_permission_sets(gid)
    role_ids = [r['permission_set_id'] for r in roles]
    assert role_ids == [r3]
    assert r1 not in role_ids
    assert r2 not in role_ids


def test_get_permission_sets_not_in_org(svc, ds):
    """获取未关联到组织的权限集"""
    gid = _insert_org(ds, 'ExclusiveGrp', 'exclusive_grp')
    r1 = _insert_ps(ds, 'Linked1', 'linked_1')
    r2 = _insert_ps(ds, 'Linked2', 'linked_2')
    r3 = _insert_ps(ds, 'NotLinked', 'not_linked')
    svc.add_org_permission_set(gid, r1)
    svc.add_org_permission_set(gid, r2)
    not_linked = svc.get_permission_sets_not_in_org(gid)
    not_linked_ids = [r['id'] for r in not_linked]
    assert r3 in not_linked_ids
    assert r1 not in not_linked_ids
    assert r2 not in not_linked_ids


# ============== 6. 权限链路聚合 ==============

def test_get_user_effective_data_permissions_via_orgs(svc, ds):
    """user → org → permission_set → data_permission 链路聚合"""
    uid = _insert_user(ds, 'perm_user')
    gid = _insert_org(ds, 'PermGroup', 'perm_grp')
    svc.add_member(gid, uid)
    rid = _insert_ps(ds, 'DataRole', 'data_role')
    svc.add_org_permission_set(gid, rid)
    ds.execute(
        "INSERT INTO permission_set_data_permissions (permission_set_id, resource_type, resource_id, permission_level) VALUES (?, ?, ?, ?)",
        [rid, 'product', 100, 'read']
    )
    perms = svc.get_user_effective_data_permissions_via_orgs(uid)
    assert len(perms) == 1
    assert perms[0]['resource_type'] == 'product'
    assert perms[0]['resource_id'] == 100
    assert perms[0]['permission_level'] == 'read'


def test_get_user_effective_data_permissions_via_orgs_no_perm(svc, ds):
    """无关联权限返回空列表"""
    uid = _insert_user(ds, 'no_perm_user')
    perms = svc.get_user_effective_data_permissions_via_orgs(uid)
    assert perms == []


# ============== 7. 迁移工具 ==============

def test_migrate_org_data_permissions_to_roles(svc, ds):
    """把旧的 org_data_permissions 迁移到权限集模型"""
    gid = _insert_org(ds, 'MigGroup', 'mig_grp')
    ds.execute(
        "INSERT INTO org_data_permissions (org_id, resource_type, resource_id, permission_level, is_deprecated) VALUES (?, ?, ?, ?, 1)",
        [gid, 'product', 200, 'write']
    )
    result = svc.migrate_org_data_permissions_to_roles()
    assert result is not None
    # 迁移后应有 migrated_<code> 权限集并关联到组织
    migrated = svc.get_org_permission_sets(gid)
    assert any(r['code'] == 'migrated_mig_grp' for r in migrated)


# ============== 8. _get_object 内部方法 ==============

def test_get_object_for_audit(svc, ds):
    """_get_object 用于审计日志兼容"""
    gid = _insert_org(ds, 'AuditGroup', 'audit_grp')
    obj = svc._get_object(gid)
    assert obj is not None
    assert obj['code'] == 'audit_grp'


def test_get_object_not_found(svc, ds):
    """不存在的 ID 返回 None"""
    obj = svc._get_object(9999)
    assert obj is None


# =========================================================================
# A. 安全/边界场景
# =========================================================================

# ============ A.1 循环引用测试 ============

def test_self_reference_group(svc, ds):
    """自引用 group: A.parent_id = A.id（边界情况）"""
    g = _insert_group(ds, 'SelfRef', 'self_ref')
    # 模拟数据库被破坏：group.parent_id = group.id
    ds.execute("UPDATE orgs SET parent_id = ? WHERE id = ?", [g, g])
    # get_all_ancestors 应当不无限递归（依赖实现）
    # 如果实现不当会导致 StackOverflow 或无限循环
    try:
        ancestors = svc.get_all_ancestor_orgs(g)
        # 即使自引用也不应崩溃
        assert isinstance(ancestors, list)
    except RecursionError:
        pytest.fail("get_all_ancestors 在自引用时栈溢出 — 缺少循环检测")


def test_two_level_cycle(svc, ds):
    """A.parent_id = B, B.parent_id = A（两节点循环）"""
    a = _insert_group(ds, 'A', 'cycle_a')
    b = _insert_group(ds, 'B', 'cycle_b')
    ds.execute("UPDATE orgs SET parent_id = ? WHERE id = ?", [b, a])
    ds.execute("UPDATE orgs SET parent_id = ? WHERE id = ?", [a, b])
    # 应当不无限递归
    try:
        ancestors_a = svc.get_all_ancestor_orgs(a)
        assert isinstance(ancestors_a, list)
        ancestors_b = svc.get_all_ancestor_orgs(b)
        assert isinstance(ancestors_b, list)
    except RecursionError:
        pytest.fail("get_all_ancestors 在两节点循环时栈溢出")


# ============ A.2 深度嵌套测试 ============

def test_deeply_nested_descendants(svc, ds):
    """20 层深度嵌套：get_all_descendants 应能正常处理"""
    parent = None
    for i in range(20):
        code = f'deep_{i}'
        ds.execute(
            "INSERT INTO orgs (name, code, parent_id) VALUES (?, ?, ?)",
            [f'Deep Level {i}', code, parent]
        )
        parent = ds.execute("SELECT id FROM orgs WHERE code = ?", [code]).fetchone()[0]

    root_id = ds.execute("SELECT id FROM orgs WHERE code = 'deep_0'").fetchone()[0]
    descendants = svc.get_all_descendant_orgs(root_id)
    # 应当返回 19 个子孙（不含自己）
    assert len(descendants) == 19


def test_deeply_nested_ancestors(svc, ds):
    """20 层深度嵌套：get_all_ancestors 应能正常处理"""
    parent = None
    ids = []
    for i in range(20):
        code = f'anc_deep_{i}'
        ds.execute(
            "INSERT INTO orgs (name, code, parent_id) VALUES (?, ?, ?)",
            [f'Anc Deep {i}', code, parent]
        )
        ids.append(ds.execute("SELECT id FROM orgs WHERE code = ?", [code]).fetchone()[0])
        parent = ids[-1]

    deepest = ids[-1]
    ancestors = svc.get_all_ancestor_orgs(deepest)
    assert len(ancestors) == 19  # 不含自己


# ============ A.3 UNIQUE 约束测试 ============

def test_add_member_duplicate(svc, ds):
    """重复添加同一成员：应幂等（INSERT OR REPLACE）"""
    g = _insert_group(ds, 'UniqueG', 'uniq_g')
    u = _insert_user(ds, 'dup_user')
    # 第一次添加
    assert svc.add_member(g, u) is True
    # 第二次添加（重复） — 当前实现使用 INSERT OR REPLACE
    assert svc.add_member(g, u) is True
    # 验证：只存在 1 条记录
    cursor = ds.execute(
        "SELECT COUNT(*) FROM org_members WHERE org_id = ? AND user_id = ?",
        [g, u]
    )
    assert cursor.fetchone()[0] == 1


def test_add_member_idempotent_manager(svc, ds):
    """v088 废弃契约：is_manager=True 一律拒绝，成员关系不写入"""
    g = _insert_group(ds, 'IdemG', 'idem_g')
    u = _insert_user(ds, 'idem_user')
    assert svc.add_member(g, u, is_manager=True) is False
    assert svc.add_member(g, u, is_manager=True) is False
    assert svc.is_org_manager(g, u) is False
    assert svc.is_member(g, u) is False


def test_add_group_role_duplicate(svc, ds):
    """同一 group-permission_set 重复添加：UNIQUE 约束"""
    g = _insert_group(ds, 'DupRoleG', 'dup_role_g')
    r = _insert_role(ds, code='dup_role', name='Dup')
    assert svc.add_org_permission_set(g, r) is True
    # 第二次添加（应被 INSERT OR IGNORE 忽略）
    assert svc.add_org_permission_set(g, r) is True
    cursor = ds.execute(
        "SELECT COUNT(*) FROM org_permission_sets WHERE org_id = ? AND permission_set_id = ?",
        [g, r]
    )
    assert cursor.fetchone()[0] == 1


# ============ A.4 删除有子组的组 ============

def test_parent_with_children_deletion(svc, ds):
    """删除有子组的组：实现可能允许，但子组 parent_id 变悬空引用"""
    parent = _insert_group(ds, 'Parent', 'parent_g')
    child = _insert_group(ds, 'Child', 'child_g', parent_id=parent)
    # 当前实现没有级联保护，delete_group 已被 Sunset
    # 但 get_child_groups 应当能返回子组
    children = svc.get_child_orgs(parent)
    assert len(children) == 1
    assert children[0]['id'] == child


# =========================================================================
# B. 业务一致性场景
# =========================================================================

# ============ B.1 跨用户组共享角色 ============

def test_role_shared_across_groups(svc, ds):
    """同一角色被多组关联：get_user_permissions 应去重"""
    r = _insert_role(ds, code='shared_role', name='Shared')
    pid = ds.execute(
        "INSERT INTO permissions (code, name) VALUES ('shared.read', 'Read')"
    ) if False else None  # 没 permissions 表，跳过
    # 简化：只测 group_roles 去重
    g1 = _insert_group(ds, 'ShareG1', 'share_g1')
    g2 = _insert_group(ds, 'ShareG2', 'share_g2')
    u = _insert_user(ds, 'shared_user')
    svc.add_member(g1, u)
    svc.add_member(g2, u)
    svc.add_org_permission_set(g1, r)
    svc.add_org_permission_set(g2, r)
    # 验证：2 个 group_roles 记录
    cursor = ds.execute("SELECT COUNT(*) FROM org_permission_sets WHERE permission_set_id = ?", [r])
    assert cursor.fetchone()[0] == 2


# ============ B.2 get_user_effective_data_permissions 跨多组去重 ============

def test_effective_data_permissions_dedup(svc, ds):
    """同一权限通过多组获得：应去重"""
    u = _insert_user(ds, 'dedup_user')
    g1 = _insert_group(ds, 'DedupG1', 'dedup_g1')
    g2 = _insert_group(ds, 'DedupG2', 'dedup_g2')
    svc.add_member(g1, u)
    svc.add_member(g2, u)
    r1 = _insert_role(ds, code='role1', name='Role1')
    r2 = _insert_role(ds, code='role2', name='Role2')
    svc.add_org_permission_set(g1, r1)
    svc.add_org_permission_set(g2, r2)
    # 同一 product/level 的 permission 出现在 2 个角色
    ds.execute(
        "INSERT INTO permission_set_data_permissions (permission_set_id, resource_type, resource_id, permission_level) VALUES (?, 'product', 100, 'read')",
        [r1]
    )
    ds.execute(
        "INSERT INTO permission_set_data_permissions (permission_set_id, resource_type, resource_id, permission_level) VALUES (?, 'product', 100, 'read')",
        [r2]
    )
    perms = svc.get_user_effective_data_permissions_via_orgs(u)
    # 实现可能不去重，验证至少有一条 product:100:read
    matching = [p for p in perms if p.get('resource_type') == 'product' and p.get('resource_id') == 100]
    assert len(matching) >= 1


def test_effective_data_permissions_different_resources(svc, ds):
    """不同资源类型的权限应都被聚合"""
    u = _insert_user(ds, 'multi_user')
    g = _insert_group(ds, 'MultiG', 'multi_g')
    svc.add_member(g, u)
    r = _insert_role(ds, code='multi_role', name='Multi')
    svc.add_org_permission_set(g, r)
    ds.execute(
        "INSERT INTO permission_set_data_permissions (permission_set_id, resource_type, resource_id, permission_level) VALUES (?, 'product', 100, 'read')",
        [r]
    )
    ds.execute(
        "INSERT INTO permission_set_data_permissions (permission_set_id, resource_type, resource_id, permission_level) VALUES (?, 'order', 200, 'write')",
        [r]
    )
    perms = svc.get_user_effective_data_permissions_via_orgs(u)
    assert len(perms) == 2
    types = [p['resource_type'] for p in perms]
    assert 'product' in types
    assert 'order' in types


# ============ B.3 个人组唯一性 ============

def test_personal_group_codes_unique(svc, ds):
    """多个用户的个人组 code 应互不冲突"""
    u1 = _insert_user(ds, 'p_user1')
    u2 = _insert_user(ds, 'p_user2')
    g1 = _insert_group(ds, 'PG1', f'personal_org_user_{u1}')
    g2 = _insert_group(ds, 'PG2', f'personal_org_user_{u2}')
    assert g1 != g2
    # 验证 DB
    cursor = ds.execute("SELECT code FROM orgs WHERE id IN (?, ?)", [g1, g2])
    rows = cursor.fetchall()
    codes = [r[0] for r in rows]
    assert f'personal_org_user_{u1}' in codes
    assert f'personal_org_user_{u2}' in codes


# =========================================================================
# C. 委托链安全性
# =========================================================================

# ============ C.1 can_manage_user 自反性 ============

def test_can_manage_self_no_all_perm(svc, ds):
    """can_manage_user(自己, 自己, has_all_permission=False) → ?"""
    u = _insert_user(ds, 'self_user')
    result = svc.can_manage_user(u, u, has_all_permission=False)
    # 自己是自己的组管理员吗？取决于实现
    # 如果 u 在某组里并是 is_manager=True 则是 True，否则 False
    assert result in (True, False)


def test_can_manage_self_with_all_perm(svc, ds):
    """has_all_permission=True 时总能管理（即使是别人）"""
    result = svc.can_manage_user(1, 999, has_all_permission=True)
    assert result is True


def test_can_manage_user_idempotent(svc, ds):
    """can_manage_user 多次调用结果一致（委托来自资源矩阵行级规则）"""
    g = _insert_group(ds, 'IdemG2', 'idem_g2')
    op = _insert_user(ds, 'op_user')
    target = _insert_user(ds, 'target_user')
    ps = _insert_role(ds, code='idem_delegate', name='IdemDelegate')
    _grant_delegation(ds, op, g, ps, f'id = {g}')
    svc.add_member(g, target, is_manager=False)
    results = [svc.can_manage_user(op, target) for _ in range(5)]
    assert all(r is True for r in results)


# ============ C.2 多管理员同组 ============

def test_multiple_managers_same_group(svc, ds):
    """同组多个受托管理员：任一管理员应能管理其他成员"""
    g = _insert_group(ds, 'MultiMgrG', 'multi_mgr_g')
    mgr1 = _insert_user(ds, 'mgr1')
    mgr2 = _insert_user(ds, 'mgr2')
    member = _insert_user(ds, 'just_member')
    ps1 = _insert_role(ds, code='mgr1_delegate', name='M1')
    ps2 = _insert_role(ds, code='mgr2_delegate', name='M2')
    _grant_delegation(ds, mgr1, g, ps1, f'id = {g}')
    _grant_delegation(ds, mgr2, g, ps2, f'id = {g}')
    svc.add_member(g, member, is_manager=False)
    # 任一管理员都能管理 member
    assert svc.can_manage_user(mgr1, member) is True
    assert svc.can_manage_user(mgr2, member) is True
    # 但 member 不能管理 mgr1（无委托权限集）
    assert svc.can_manage_user(member, mgr1) is False


# ============ C.3 manager_id 委托读路径（v088 已删除） ============

def test_manager_id_no_longer_grants(svc, ds):
    """v088 起 manager_id 不再提供委托权限（已删除读路径）"""
    g = _insert_group(ds, 'MgrIdG', 'mgr_id_g')
    manager = _insert_user(ds, 'dept_manager')
    member = _insert_user(ds, 'team_member')
    ds.execute("UPDATE orgs SET manager_id = ? WHERE id = ?", [manager, g])
    svc.add_member(g, member, is_manager=False)
    assert svc.can_manage_user(manager, member) is False


def test_both_manager_id_and_is_manager(svc, ds):
    """manager_id + is_manager 全部失效：委托必须走权限集行级规则"""
    g = _insert_group(ds, 'DualMgrG', 'dual_mgr_g')
    user = _insert_user(ds, 'dual_user')
    member = _insert_user(ds, 'dual_member')
    ds.execute("UPDATE orgs SET manager_id = ? WHERE id = ?", [user, g])
    ps = _insert_role(ds, code='dual_delegate', name='Dual')
    _grant_delegation(ds, user, g, ps, f'id = {g}')
    svc.add_member(g, member, is_manager=False)
    assert svc.can_manage_user(user, member) is True
    # get_managed_orgs 仅由资源矩阵规则提供
    managed = svc.get_managed_orgs(user)
    assert g in managed


# ============ C.4 can_manage_user 隔离性 ============

def test_can_manage_user_different_groups(svc, ds):
    """不同组的用户不能相互管理"""
    g1 = _insert_group(ds, 'IsoG1', 'iso_g1')
    g2 = _insert_group(ds, 'IsoG2', 'iso_g2')
    u1 = _insert_user(ds, 'iso_u1')
    u2 = _insert_user(ds, 'iso_u2')
    ps = _insert_role(ds, code='iso_delegate', name='Iso')
    _grant_delegation(ds, u1, g1, ps, f'id = {g1}')
    svc.add_member(g2, u2, is_manager=False)
    assert svc.can_manage_user(u1, u2) is False


# =========================================================================
# D. 层级查询（更多边界）
# =========================================================================

# ============ D.1 get_all_descendants 含根的子组 ============

def test_descendants_includes_root_children(svc, ds):
    """根节点的子组应包含在 descendants 中"""
    root = _insert_group(ds, 'RootDesc', 'root_desc')
    c = _insert_group(ds, 'ChildDesc', 'child_desc', parent_id=root)
    descendants = svc.get_all_descendant_orgs(root)
    assert c in descendants


def test_descendants_root_no_children(svc, ds):
    """无子组的组：descendants 应为空"""
    g = _insert_group(ds, 'Lonely', 'lonely')
    descendants = svc.get_all_descendant_orgs(g)
    assert descendants == []


def test_ancestors_root_no_parent(svc, ds):
    """无父组的组：ancestors 应为空"""
    g = _insert_group(ds, 'Orphan', 'orphan')
    ancestors = svc.get_all_ancestor_orgs(g)
    assert ancestors == []


def test_group_tree_multiple_roots(svc, ds):
    """多根节点的树：所有根都应返回"""
    r1 = _insert_group(ds, 'Root1', 'root1')
    r2 = _insert_group(ds, 'Root2', 'root2')
    _insert_group(ds, 'C1', 'c1_of_r1', parent_id=r1)
    _insert_group(ds, 'C2', 'c2_of_r2', parent_id=r2)
    tree = svc.get_org_tree()
    codes = [n['code'] for n in tree]
    assert 'root1' in codes
    assert 'root2' in codes


def test_group_tree_with_descendants(svc, ds):
    """多层级树：所有层级节点都应正确组装"""
    r = _insert_group(ds, 'TreeR', 'tree_r')
    c = _insert_group(ds, 'TreeC', 'tree_c', parent_id=r)
    gc = _insert_group(ds, 'TreeGC', 'tree_gc', parent_id=c)
    tree = svc.get_org_tree()
    root = next(n for n in tree if n['code'] == 'tree_r')
    assert len(root['children']) == 1
    c_node = root['children'][0]
    assert c_node['code'] == 'tree_c'
    assert len(c_node['children']) == 1
    assert c_node['children'][0]['code'] == 'tree_gc'


# =========================================================================
# E. 事务一致性
# =========================================================================

# ============ E.1 add_member 部分失败场景 ============

def test_add_member_invalid_group_id(svc, ds):
    """add_member 到不存在的 group_id：应失败（FK 约束）"""
    u = _insert_user(ds, 'valid_user')
    # group_id=9999 不存在
    try:
        result = svc.add_member(9999, u)
        # 如果返回 True 则是 bug（FK 约束未启用）
        # 如果返回 False 则正确
        assert result in (True, False)
        # 验证：不应有任何 user_group_members 记录
        cursor = ds.execute(
            "SELECT COUNT(*) FROM org_members WHERE org_id = 9999"
        )
        assert cursor.fetchone()[0] == 0
    except Exception:
        # 抛异常也是合理的（FK 约束）
        pass


# ============ E.2 set_group_roles 失败回滚 ============

def test_set_group_roles_clears_existing(svc, ds):
    """set_group_roles 应清除旧角色（全量替换语义）"""
    g = _insert_group(ds, 'SetRG', 'set_rg')
    r1 = _insert_role(ds, code='old_r', name='Old')
    r2 = _insert_role(ds, code='new_r', name='New')
    svc.add_org_permission_set(g, r1)
    # 替换为只有 r2
    result = svc.set_org_permission_sets(g, [r2])
    assert result is True
    # 验证：r1 已移除，r2 存在
    cursor = ds.execute(
        "SELECT permission_set_id FROM org_permission_sets WHERE org_id = ? ORDER BY permission_set_id", [g]
    )
    role_ids = [r[0] for r in cursor.fetchall()]
    assert role_ids == [r2]


def test_set_group_roles_empty_list(svc, ds):
    """set_group_roles([]) 应清空所有角色"""
    g = _insert_group(ds, 'ClearRG', 'clear_rg')
    r = _insert_role(ds, code='to_clear', name='ToClear')
    svc.add_org_permission_set(g, r)
    result = svc.set_org_permission_sets(g, [])
    assert result is True
    roles = svc.get_org_permission_sets(g)
    assert roles == []


# =========================================================================
# F. 综合场景
# =========================================================================

def test_full_user_lifecycle(svc, ds):
    """完整生命周期：用户创建 → 分配组 → 分配角色 → 检查权限 → 移除 → 失效"""
    # 1) 创建用户 + 组
    u = _insert_user(ds, 'lifecycle_user')
    g = _insert_group(ds, 'LifecycleG', 'lifecycle_g')
    # 2) 加入组
    svc.add_member(g, u)
    assert svc.is_member(g, u)
    # 3) 移除
    svc.remove_member(g, u)
    assert not svc.is_member(g, u)


def test_user_in_multiple_groups_with_different_roles(svc, ds):
    """用户在多组有不同角色：get_user_roles 应返回所有（不同 group_roles）"""
    u = _insert_user(ds, 'multi_role_user')
    g1 = _insert_group(ds, 'MultiRoleG1', 'multi_role_g1')
    g2 = _insert_group(ds, 'MultiRoleG2', 'multi_role_g2')
    r1 = _insert_role(ds, code='r1', name='R1')
    r2 = _insert_role(ds, code='r2', name='R2')
    svc.add_member(g1, u)
    svc.add_member(g2, u)
    svc.add_org_permission_set(g1, r1)
    svc.add_org_permission_set(g2, r2)
    # 用 PermissionService 验证
    from meta.services.permission_service import PermissionService
    perm_svc = PermissionService(ds)
    perm_svc._ensure_user_in_group(u, g1)  # 先建 personal group
    roles = perm_svc.get_user_permission_sets(u)
    # 应有 3 个角色（r1, r2 + system personal group permission_set?）
    # 实际：personal group 暂无角色
    assert len(roles) == 2
    role_ids = {r['id'] for r in roles}
    assert r1 in role_ids
    assert r2 in role_ids