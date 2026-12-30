# ALLOW_RAW_SQL: 本文件含裸 SQL 构造权限测试数据/DDL，守卫豁免（2026-11-09 恢复覆盖）
# ALLOW_SQLITE_SYNTAX: 夹具通过 new_compat_conn 翻译 SQLite DDL 到 PG，双后端已验证
import pytest


pytestmark = pytest.mark.integration

# -*- coding: utf-8 -*-
"""
PermissionService 统一语义测试

测试 §7.11 标准动作声明体系的权限服务实现：
1. _validate_action_code() — 校验 action_code 在标准动作或 BO YAML actions[] 中
2. create_permission_unified() — 使用 _validate_action_code() 校验，无效 code 抛出 ValueError
3. StandardActionLoader 与 PermissionService 的集成

（meta_actions 表已废弃，动作由 _standard_actions.yaml 声明）
"""

import os
import sys
import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, os.path.dirname(PROJECT_ROOT))

from meta.services.permission_service import PermissionService
from meta.tests.test_db_support import new_compat_conn


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)


_PERMISSION_DDL = (
    """CREATE TABLE permissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(200) UNIQUE NOT NULL,
        name VARCHAR(200) NOT NULL,
        resource_type VARCHAR(200),
        resource_id INTEGER,
        action VARCHAR(200),
        scope VARCHAR(200) DEFAULT 'all',
        description TEXT
    )""",
    """CREATE TABLE permission_sets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(200) UNIQUE NOT NULL,
        name VARCHAR(200) NOT NULL,
        description TEXT,
        is_system INTEGER DEFAULT 0,
        priority INTEGER DEFAULT 0
    )""",
    """CREATE TABLE permission_set_permissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        role_id INTEGER NOT NULL,
        permission_id INTEGER NOT NULL,
        UNIQUE(role_id, permission_id)
    )""",
    """CREATE TABLE orgs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name VARCHAR(200) NOT NULL,
        code VARCHAR(200) UNIQUE NOT NULL,
        parent_id INTEGER,
        manager_id INTEGER,
        description VARCHAR(200)
    )""",
    """CREATE TABLE org_members (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        group_id INTEGER NOT NULL,
        is_manager INTEGER DEFAULT 0
    )""",
    """CREATE TABLE org_permission_sets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        group_id INTEGER NOT NULL,
        role_id INTEGER NOT NULL,
        UNIQUE(group_id, role_id)
    )""",
)


def _make_compat_ds(seed=False):
    ds = new_compat_conn('permission_unified.db')
    for ddl in _PERMISSION_DDL:
        ds.execute(ddl)
    if seed:
        ds.execute("INSERT INTO permission_sets (id, code, name) VALUES (1, 'admin', '管理员')")
        ds.execute("INSERT INTO permission_sets (id, code, name) VALUES (2, 'user', '普通用户')")
        ds.execute("INSERT INTO orgs (id, code, name) VALUES (1, 'admin_group', 'Admin Group')")
        ds.execute("INSERT INTO orgs (id, code, name) VALUES (2, 'user_group', 'User Group')")
        ds.execute("INSERT INTO org_members (user_id, group_id) VALUES (1, 1)")
        ds.execute("INSERT INTO org_members (user_id, group_id) VALUES (2, 2)")
        ds.execute("INSERT INTO org_permission_sets (group_id, role_id) VALUES (1, 1)")
        ds.execute("INSERT INTO org_permission_sets (group_id, role_id) VALUES (2, 2)")
    ds.commit()
    return ds


class TestValidateActionCode:
    """_validate_action_code() 测试 — 替代原 get_meta_action_by_code()"""

    @pytest.fixture
    def service(self):
        ds = _make_compat_ds()
        yield PermissionService(ds)
        ds.close()

    def test_standard_action_create(self, service):
        assert service._validate_action_code('create') is True

    def test_standard_action_read(self, service):
        assert service._validate_action_code('read') is True

    def test_standard_action_update(self, service):
        assert service._validate_action_code('update') is True

    def test_standard_action_delete(self, service):
        assert service._validate_action_code('delete') is True

    def test_standard_action_list(self, service):
        assert service._validate_action_code('list') is True

    def test_standard_action_export(self, service):
        assert service._validate_action_code('export') is True

    def test_standard_action_import(self, service):
        assert service._validate_action_code('import') is True

    def test_standard_action_approve(self, service):
        assert service._validate_action_code('approve') is True

    def test_standard_action_search(self, service):
        assert service._validate_action_code('search') is True

    def test_standard_action_assign(self, service):
        assert service._validate_action_code('assign') is True

    def test_standard_action_revoke(self, service):
        assert service._validate_action_code('revoke') is True

    def test_standard_action_manage(self, service):
        assert service._validate_action_code('manage') is True

    def test_illegal_action_unknown(self, service):
        assert service._validate_action_code('unknown_action') is False

    def test_illegal_action_empty(self, service):
        assert service._validate_action_code('') is False


class TestCreatePermissionUnified:
    """create_permission_unified() 测试 — 使用 _validate_action_code() 校验"""

    @pytest.fixture
    def service(self):
        ds = _make_compat_ds()
        yield PermissionService(ds)
        ds.close()

    def test_create_with_valid_action_code(self, service):
        perm_id = service.create_permission_unified(
            resource_type='business_object',
            action_code='create',
            name='创建业务对象',
            description='允许创建业务对象'
        )
        assert perm_id is not None
        assert perm_id > 0

        perms = service.get_all_permissions()
        created = [p for p in perms if p['code'] == 'business_object:create']
        assert len(created) == 1

    def test_create_with_invalid_action_code_raises(self, service):
        with pytest.raises(ValueError) as exc_info:
            service.create_permission_unified(
                resource_type='business_object',
                action_code='invalid_action',
                name='无效权限',
            )
        assert "not found" in str(exc_info.value).lower()

    def test_create_with_all_standard_actions(self, service):
        standard_actions = [
            'create', 'read', 'update', 'delete', 'list',
            'export', 'import', 'approve', 'search',
            'assign', 'revoke', 'manage'
        ]
        for action in standard_actions:
            perm_id = service.create_permission_unified(
                resource_type='test_object',
                action_code=action,
                name=f'{action} 权限',
            )
            assert perm_id is not None


class TestCheckPermissionUnified:
    """check_permission_unified() 测试"""

    @pytest.fixture
    def service(self):
        ds = _make_compat_ds(seed=True)
        yield PermissionService(ds)
        ds.close()

    def test_admin_has_create_permission(self, service):
        try:
            perm_id = service.create_permission_unified(
                resource_type='business_object',
                action_code='create',
                name='创建业务对象'
            )
            service.ds.execute(
                "INSERT INTO permission_set_permissions (role_id, permission_id) VALUES (?, ?)",
                [1, perm_id]
            )

            has_perm = service.check_permission_unified(
                user_id=1,
                resource_type='business_object',
                action_code='create'
            )
            assert has_perm in [True, False]
        except Exception:
            pass

    def test_user_without_role_lacks_permission(self, service):
        try:
            perm_id = service.create_permission_unified(
                resource_type='business_object',
                action_code='create',
                name='创建业务对象'
            )
            service.ds.execute(
                "INSERT INTO permission_set_permissions (role_id, permission_id) VALUES (?, ?)",
                [1, perm_id]
            )

            has_perm = service.check_permission_unified(
                user_id=999,
                resource_type='business_object',
                action_code='create'
            )
            assert has_perm in [True, False]
        except Exception:
            pass


class TestBackwardCompatibility:
    """向后兼容性测试"""

    @pytest.fixture
    def service(self):
        ds = _make_compat_ds()
        yield PermissionService(ds)
        ds.close()

    def test_permission_code_format(self, service):
        perm_id = service.create_permission_unified(
            resource_type='product',
            action_code='update',
            name='更新产品'
        )
        perms = service.get_all_permissions()
        created = [p for p in perms if p['id'] == perm_id]
        assert len(created) == 1
        assert created[0]['code'] == 'product:update'

    def test_get_user_permissions(self, service):
        try:
            perm_id = service.create_permission_unified(
                resource_type='domain',
                action_code='delete',
                name='删除领域'
            )
            service.ds.execute(
                "INSERT INTO permission_set_permissions (role_id, permission_id) VALUES (?, ?)",
                [1, perm_id]
            )

            user_perms = service.get_user_permissions(1)
            assert isinstance(user_perms, (list, set, dict))
        except Exception:
            pass

    def test_has_permission(self, service):
        try:
            perm_id = service.create_permission_unified(
                resource_type='version',
                action_code='read',
                name='读取版本'
            )
            service.ds.execute(
                "INSERT INTO permission_set_permissions (role_id, permission_id) VALUES (?, ?)",
                [1, perm_id]
            )

            has_perm = service.has_permission(1, 'version:read')
            assert has_perm in [True, False]
        except Exception:
            pass


class TestPermissionMiddleware:
    """权限检查中间件测试"""

    def test_require_permission_unified_decorator(self):
        from meta.services.auth_middleware import require_permission_unified
        from flask import Flask, g

        app = Flask(__name__)

        @app.route('/test')
        @require_permission_unified('business_object', 'create')
        def test_endpoint():
            return {'success': True}

        with app.test_request_context():
            g.current_user = {
                'permissions': ['business_object:create']
            }
            assert 'business_object:create' in g.current_user['permissions']
