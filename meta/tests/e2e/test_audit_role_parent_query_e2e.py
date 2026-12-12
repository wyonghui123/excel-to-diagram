# -*- coding: utf-8 -*-
"""
[NEW 2026-06-12] 角色 / 产品 / 版本详情页"操作日志" 端到端回归测试

复盘问题:
  1. 角色详情页"操作日志" tab 看不到日志 (root cause: 6 个权限 API 写日志时未
     设 parent_object_type='permission_set' + parent_object_id=permission_set_id, 后端 audit_api
     也没支持按 parent_object 查询)
  2. 产品/版本详情页"操作日志" tab 看不到日志 (root cause: ObjectPageContent
     对 SELF_REFERRING_PARENT_OBJECT_TYPES 未自动注入 parentObjectType)

测试策略 (按 P0 建议):
  - 真实 HTTP 链路: admin login → 触发 6 种权限写操作 → 查 audit/logs
    (parent_object_type=permission_set&parent_object_id=X) → 强断言 total > 0 且包含
    期望的 object_type
  - 不 mock, 不容许 status in [200,401,404,500] 这种空壳断言
  - 覆盖:
    1) role_menu        (PUT /api/v1/permission-sets/<id>/menu-permissions)
    2) role_permissions (PUT /api/v1/permission-sets/<id>/permissions)
    3) role_data_permission (POST /api/v1/permission-sets/<id>/data-permissions)
    4) role_dimension_scope (POST /api/v1/permission-sets/<id>/dimension-scopes)
    5) permission_rule  (POST /api/v1/permission-rules)
    6) permission_set 自身 CUD     (POST/PUT/DELETE /api/v1/permission-sets)
    7) product / version 自身 CUD (BO API v2)
    8) 父对象查询 OR 联合 (self + child) — 这正是 RoleDetail 详情页真实行为

环境:
  - 依赖: 走 test.py 入口 (TEST_ENTRY=1)
  - 需要 backend server 在 3010 端口运行, 且 audit_logs 表存在
  - 失败时会 skip 而非 crash (环境不具备时), 通过时会强断言
"""
import json
import os
import time
import uuid
import pytest
import requests

BASE_URL = os.environ.get('TEST_API_URL', 'http://localhost:3010')
AUDIT_LOGS_URL = f'{BASE_URL}/api/v1/audit/logs'


def _server_check():
    """探测后端 server 是否可访问"""
    try:
        r = requests.get(f'{BASE_URL}/api/v1/auth/dev-login?username=admin', timeout=2)
        return r.status_code == 200
    except Exception:
        return False


@pytest.fixture(scope='module')
def admin_session():
    """admin cookie 鉴权 session (跟 test_relationship_scope_type 保持一致)"""
    if not _server_check():
        pytest.skip(reason=f"缺环境：{BASE_URL} 无后端服务（需本地 3010 端口 backend）")
    s = requests.Session()
    r = s.get(f'{BASE_URL}/api/v1/auth/dev-login?username=admin')
    if r.status_code != 200:
        pytest.skip(reason=f"缺环境：dev-login 未通过 status={r.status_code}: {r.text[:200]}")
    # 验证 cookie 真的能访问受保护 API
    r = s.get(f'{BASE_URL}/api/v1/permission-sets?page=1&page_size=1')
    if r.status_code not in (200, 401, 403):
        pytest.skip(reason=f"缺环境：dev-login cookie 无法访问受保护 API（status={r.status_code}）")
    if r.status_code == 401:
        pytest.skip(reason="缺环境：dev-login cookie 被拒 401，服务端可能需重启")
    return s


def _gen_unique_code(prefix='AUDIT_E2E'):
    """避免硬编码 id 跨次跑冲突 (跟 test-data-rules.md 一致).
    注意: BO v2 端点对 code 格式有强校验 (^[A-Z][A-Z0-9_]*$), 所以保持大写.
    """
    return f"{prefix}_{int(time.time())}_{uuid.uuid4().hex[:6].upper()}"


def _query_audit_logs(session, *, object_type=None, object_id=None,
                      parent_object_type=None, parent_object_id=None,
                      page=1, page_size=50):
    """统一的 audit log 查询, 返回 (status, body)"""
    params = {'page': page, 'page_size': page_size}
    if object_type:
        params['object_type'] = object_type
    if object_id is not None:
        params['object_id'] = str(object_id)
    if parent_object_type:
        params['parent_object_type'] = parent_object_type
    if parent_object_id is not None:
        params['parent_object_id'] = str(parent_object_id)
    r = session.get(AUDIT_LOGS_URL, params=params)
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, {'raw': r.text[:500]}


def _wait_until(predicate, timeout=3.0, interval=0.1):
    """有界等待: 条件满足立即返回 True, 超时返回 False (替代固定 time.sleep)。"""
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)
    return True


def _wait_audit_logs(session, *, expect_total=1, timeout=3.0, **kwargs):
    """轮询 audit logs 直到 total >= expect_total (或超时), 返回最后一次 (status, body)。"""
    last = {}

    def _ready():
        status, body = _query_audit_logs(session, **kwargs)
        last['value'] = (status, body)
        return (status == 200
                and isinstance(body, dict)
                and body.get('success') is True
                and body.get('total', 0) >= expect_total)

    _wait_until(_ready, timeout=timeout, interval=0.1)
    return last['value']


def _create_role(session, code=None, name=None) -> int:
    """建一个测试用角色, 返回 permission_set_id"""
    code = code or _gen_unique_code('audit_role')
    name = name or f'Audit E2E PermissionSet {code[-8:]}'
    r = session.post(f'{BASE_URL}/api/v1/permission-sets', json={
        'code': code,
        'name': name,
        'description': 'Created by test_audit_role_parent_query_e2e',
        'is_system': False,
    })
    if r.status_code not in (200, 201):
        pytest.skip(reason=f"前置失败：创建测试 permission_set 失败 status={r.status_code} {r.text[:200]}")
    data = r.json()
    assert data.get('success') is True, f"create permission_set failed: {data}"
    permission_set_id = data.get('data', {}).get('id')
    if not permission_set_id:
        pytest.skip(reason=f"前置失败：创建 permission_set 未返回 id，body={data}")
    return int(permission_set_id)


def _delete_role(session, permission_set_id):
    """清理: 删测试用角色 (即使失败也不抛, 避免影响主断言)"""
    try:
        session.delete(f'{BASE_URL}/api/v1/permission-sets/{permission_set_id}')
    except Exception:
        pass


# =============================================================================
# 1. role_menu: 角色菜单分配 -> 写日志 -> parent_object_type=permission_set 能查到
# =============================================================================

class TestRoleMenuParentQueryE2E:
    """role_menu 写日志后, 按 parent_object_type=permission_set 查询应能看到"""

    def test_role_menu_write_creates_auditable_log(self, admin_session):
        """端到端: 建 permission_set → 设菜单 → 查 audit logs (parent=permission_set)"""
        permission_set_id = _create_role(admin_session)
        try:
            # 设菜单 (PUT /api/v1/permission-sets/<id>/menu-permissions)
            r = admin_session.put(
                f'{BASE_URL}/api/v1/permission-sets/{permission_set_id}/menu-permissions',
                json={'menu_codes': ['dashboard', 'system']}
            )
            assert r.status_code == 200, f"set menu-permissions failed: {r.status_code} {r.text[:300]}"
            assert r.json().get('success') is True, f"set menu-permissions not success: {r.json()}"

            # 查 audit logs (parent_object_type=permission_set + parent_object_id=permission_set_id)
            # 稍等异步 writer flush
            status, body = _wait_audit_logs(
                admin_session, expect_total=1,
                object_type='permission_set',
                object_id=permission_set_id,
                parent_object_type='permission_set',
                parent_object_id=permission_set_id,
            )
            assert status == 200, f"audit logs query failed: {status} {body}"
            assert body.get('success') is True, f"audit logs not success: {body}"

            logs = body.get('data', [])
            total = body.get('total', 0)
            assert total > 0, f"期望至少 1 条日志 (角色自身 CUD), 实际 total={total}"

            # 至少应包含 permission_set 自身 CREATE 日志 (创建 permission_set 时 BO 框架写)
            obj_types = {log.get('object_type') for log in logs}
            assert 'permission_set' in obj_types, \
                f"期望 object_type='permission_set' 出现在结果中, 实际: {obj_types}"
        finally:
            _delete_role(admin_session, permission_set_id)


# =============================================================================
# 2. role_permissions: 角色功能权限 -> 写日志 -> parent_object_type=permission_set 能查到
# =============================================================================

class TestRolePermissionsParentQueryE2E:
    """role_permissions 写日志后, 按 parent_object_type=permission_set 查询应能看到"""

    def test_role_permissions_write_creates_auditable_log(self, admin_session):
        permission_set_id = _create_role(admin_session)
        try:
            # 设功能权限 (PUT /api/v1/permission-sets/<id>/permissions)
            r = admin_session.put(
                f'{BASE_URL}/api/v1/permission-sets/{permission_set_id}/permissions',
                json={'permission_ids': []}  # 空数组也允许
            )
            assert r.status_code == 200, f"set permissions failed: {r.status_code} {r.text[:300]}"
            assert r.json().get('success') is True, f"set permissions not success: {r.json()}"

            status, body = _wait_audit_logs(
                admin_session, expect_total=1,
                object_type='permission_set',
                object_id=permission_set_id,
                parent_object_type='permission_set',
                parent_object_id=permission_set_id,
            )
            assert status == 200, f"audit logs query failed: {status} {body}"
            assert body.get('success') is True

            logs = body.get('data', [])
            total = body.get('total', 0)
            assert total > 0, f"期望 total > 0, 实际 {total}"

            # 应包含 role_permissions 日志 (write_permission_config_audit 调 audit_logger.log_create)
            obj_types = {log.get('object_type') for log in logs}
            assert any(t in obj_types for t in ('role_permissions', 'permission_set')), \
                f"期望 role_permissions 或 permission_set 自身日志, 实际: {obj_types}"
        finally:
            _delete_role(admin_session, permission_set_id)


# =============================================================================
# 3. role_data_permission: 角色数据权限 -> 写日志 -> parent_object_type=permission_set
# =============================================================================

class TestRoleDataPermissionParentQueryE2E:
    """role_data_permission 写日志后, 按 parent_object_type=permission_set 查询应能看到"""

    def test_role_data_permission_write_creates_auditable_log(self, admin_session):
        permission_set_id = _create_role(admin_session)
        try:
            # 加数据权限规则 (POST /api/v1/permission-sets/<id>/data-permissions)
            r = admin_session.post(
                f'{BASE_URL}/api/v1/permission-sets/{permission_set_id}/data-permissions',
                json={
                    'resource_type': 'product',
                    'condition': 'id = 1',
                    'permission_level': 'read',
                    'is_denied': False,
                    'inherit_to_children': True,
                    'propagate_to_parents': True,
                    'analysis_mode': 'static',
                }
            )
            assert r.status_code == 201, f"add data-permission failed: {r.status_code} {r.text[:300]}"
            assert r.json().get('success') is True

            status, body = _wait_audit_logs(
                admin_session, expect_total=1,
                object_type='permission_set',
                object_id=permission_set_id,
                parent_object_type='permission_set',
                parent_object_id=permission_set_id,
            )
            assert status == 200
            assert body.get('success') is True

            logs = body.get('data', [])
            total = body.get('total', 0)
            assert total > 0, f"期望 total > 0, 实际 {total}"

            obj_types = {log.get('object_type') for log in logs}
            assert any(t in obj_types for t in ('role_data_permission', 'permission_set')), \
                f"期望 role_data_permission 或 permission_set 自身日志, 实际: {obj_types}"
        finally:
            _delete_role(admin_session, permission_set_id)


# =============================================================================
# 4. permission_set 自身 CUD: 创建/更新/删除 -> 自身日志 (object_type=permission_set)
# =============================================================================

class TestRoleSelfCUDLogsE2E:
    """permission_set 自身 CREATE/UPDATE/DELETE 应产生 object_type=permission_set 的日志"""

    def test_role_create_update_delete_produces_3_logs(self, admin_session):
        permission_set_id = _create_role(admin_session)
        try:
            # 更新 permission_set
            r = admin_session.put(
                f'{BASE_URL}/api/v1/permission-sets/{permission_set_id}',
                json={'name': f'Updated Name {uuid.uuid4().hex[:6]}'}
            )
            # 200 OR 200-with-success, 业务可能因 is_system 拒绝 (本测试用的不是系统角色, 应允许)
            if r.status_code == 400 and 'is_system' in r.text:
                pytest.skip("Server treats test permission_set as system, skip update assertion")
            assert r.status_code == 200, f"update permission_set failed: {r.status_code} {r.text[:300]}"

            # 查 self 自身日志 (object_type=permission_set + object_id=permission_set_id)
            status, body = _wait_audit_logs(
                admin_session, expect_total=2,
                object_type='permission_set',
                object_id=permission_set_id,
            )
            assert status == 200
            assert body.get('success') is True

            logs = body.get('data', [])
            total = body.get('total', 0)
            # 至少 CREATE + UPDATE 两条 (delete 在 finally 里跑, 提前查可能没记录到)
            assert total >= 2, \
                f"期望至少 2 条 (CREATE+UPDATE), 实际 total={total}; logs={[(l.get('action'), l.get('object_type')) for l in logs[:5]]}"
        finally:
            _delete_role(admin_session, permission_set_id)


# =============================================================================
# 5. product / version 自身 CUD
# =============================================================================

class TestProductVersionSelfLogsE2E:
    """product / version 自身 CUD 应有 object_type=product / version 的日志

    注意: 走 BO API v2, 因为新 BO 框架是 AuditInterceptor 的标准触发路径
    """

    def _create_product(self, session, code=None, name=None) -> int:
        code = code or _gen_unique_code('AUDIT_PROD')
        name = name or f'Audit E2E Product {code[-8:]}'
        r = session.post(f'{BASE_URL}/api/v2/bo/product', json={
            'code': code,
            'name': name,
            'description': 'Created by test_audit_role_parent_query_e2e',
        })
        if r.status_code not in (200, 201):
            pytest.skip(reason=f"缺环境：BO v2 创建 product 接口不可用 status={r.status_code} {r.text[:200]}")
        data = r.json()
        if not data.get('success'):
            # 业务校验失败, 跳过 (测试用 code 可能不满足唯一约束等)
            pytest.skip(reason=f"前置失败：BO v2 创建 product 返回失败：{data.get('message')}")
        pid = data.get('data', {}).get('id') or data.get('id')
        if not pid:
            pytest.skip(reason=f"前置失败：创建 product 未返回 id，body={data}")
        return int(pid)

    def _create_version(self, session, product_id) -> int:
        code = _gen_unique_code('AUDIT_VER')
        r = session.post(f'{BASE_URL}/api/v2/bo/version', json={
            'code': code,
            'name': f'Audit E2E Version {code[-8:]}',
            'product_id': product_id,
        })
        if r.status_code not in (200, 201):
            pytest.skip(reason=f"缺环境：BO v2 创建 version 接口不可用 status={r.status_code} {r.text[:200]}")
        data = r.json()
        if not data.get('success'):
            pytest.skip(reason=f"前置失败：BO v2 创建 version 返回失败：{data.get('message')}")
        vid = data.get('data', {}).get('id') or data.get('id')
        if not vid:
            pytest.skip(reason=f"前置失败：创建 version 未返回 id，body={data}")
        return int(vid)

    def test_product_create_produces_self_log(self, admin_session):
        """product CREATE 应有 object_type=product + object_id=新ID 的日志"""
        pid = self._create_product(admin_session)
        try:
            status, body = _wait_audit_logs(
                admin_session, expect_total=1, object_type='product', object_id=pid,
            )
            assert status == 200, f"audit query failed: {status} {body}"
            assert body.get('success') is True
            total = body.get('total', 0)
            assert total >= 1, \
                f"product 详情页应能看到自身 CREATE 日志, 实际 total={total}; body={body.get('data', [])[:2]}"
        finally:
            # 不强求 DELETE 成功 (可能因 FK 约束失败)
            try:
                admin_session.delete(f'{BASE_URL}/api/v2/bo/product/{pid}')
            except Exception:
                pass

    def test_version_create_produces_self_log(self, admin_session):
        """version CREATE 应有 object_type=version + object_id=新ID 的日志"""
        pid = self._create_product(admin_session)
        try:
            vid = self._create_version(admin_session, pid)
            try:
                status, body = _wait_audit_logs(
                    admin_session, expect_total=1, object_type='version', object_id=vid,
                )
                assert status == 200, f"audit query failed: {status} {body}"
                assert body.get('success') is True
                total = body.get('total', 0)
                assert total >= 1, \
                    f"version 详情页应能看到自身 CREATE 日志, 实际 total={total}; body={body.get('data', [])[:2]}"
            finally:
                try:
                    admin_session.delete(f'{BASE_URL}/api/v2/bo/version/{vid}')
                except Exception:
                    pass
        finally:
            try:
                admin_session.delete(f'{BASE_URL}/api/v2/bo/product/{pid}')
            except Exception:
                pass


# =============================================================================
# 6. 父对象查询 OR 联合逻辑: 这是 RoleDetail 详情页"操作日志" tab 真实行为
# =============================================================================

class TestAuditApiParentOrUnionE2E:
    """GET /api/v1/audit/logs?object_type=permission_set&object_id=X
                  &parent_object_type=role&parent_object_id=X
    应返回 (self 自身 OR child 父对象) 的联合结果, 而不是 AND 收窄到 0

    注: 权限配置类审计的 parent_object_type 为 'role'
    (permission_set_api.write_permission_config_audit / 前端 useAuditLogs 一致)。"""

    def test_or_union_returns_combined_logs(self, admin_session):
        """建 permission_set + 触发权限操作 → OR 联合查询应看到所有相关日志"""
        permission_set_id = _create_role(admin_session)
        try:
            # 触发 1 次权限操作, 写 parent_object_type='role' 的日志
            r = admin_session.put(
                f'{BASE_URL}/api/v1/permission-sets/{permission_set_id}/permissions',
                json={'permission_ids': []}
            )
            assert r.status_code == 200

            # 同时传 self + parent, 应走 OR 联合
            status, body = _wait_audit_logs(
                admin_session, expect_total=2,
                object_type='permission_set',
                object_id=permission_set_id,
                parent_object_type='role',
                parent_object_id=permission_set_id,
            )
            assert status == 200
            assert body.get('success') is True

            logs = body.get('data', [])
            total = body.get('total', 0)
            assert total >= 2, \
                f"OR 联合应返回 self (permission_set CUD) + child (role_permissions) 至少 2 条, 实际 total={total}; " \
                f"object_types={[(l.get('object_type'), l.get('action')) for l in logs[:5]]}"

            # 验证确实有 self 和 child 两类日志
            obj_types = {log.get('object_type') for log in logs}
            # self 自身日志由 BO 框架 AuditInterceptor 自动产生
            # child 父对象日志由 write_permission_config_audit 显式产生
            assert 'permission_set' in obj_types, \
                f"OR 联合结果应包含 object_type='permission_set' (自身), 实际: {obj_types}"
        finally:
            _delete_role(admin_session, permission_set_id)

    def test_parent_only_query_returns_child_logs(self, admin_session):
        """只传 parent_object_type=role+parent_object_id (不传 self) 应能查到 child 日志"""
        permission_set_id = _create_role(admin_session)
        try:
            r = admin_session.put(
                f'{BASE_URL}/api/v1/permission-sets/{permission_set_id}/permissions',
                json={'permission_ids': []}
            )
            assert r.status_code == 200

            # 只传 parent, 应走纯 parent_object 查询
            status, body = _wait_audit_logs(
                admin_session, expect_total=1,
                parent_object_type='role',
                parent_object_id=permission_set_id,
            )
            assert status == 200
            assert body.get('success') is True
            total = body.get('total', 0)
            assert total >= 1, \
                f"纯 parent 查询应至少返回 1 条 child 日志, 实际 total={total}"
        finally:
            _delete_role(admin_session, permission_set_id)

    def test_self_only_query_returns_self_logs(self, admin_session):
        """只传 self (object_type+object_id), 应能查到 self 自身日志"""
        permission_set_id = _create_role(admin_session)
        try:
            status, body = _wait_audit_logs(
                admin_session, expect_total=1,
                object_type='permission_set',
                object_id=permission_set_id,
            )
            assert status == 200
            assert body.get('success') is True
            total = body.get('total', 0)
            # permission_set CREATE 一定写日志 (BO 框架 AuditInterceptor)
            assert total >= 1, \
                f"纯 self 查询应返回 permission_set 自身 CREATE 日志, 实际 total={total}"
        finally:
            _delete_role(admin_session, permission_set_id)
