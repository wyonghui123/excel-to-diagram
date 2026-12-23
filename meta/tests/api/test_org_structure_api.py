# -*- coding: utf-8 -*-
"""[OM-UI-P0 2026-12-19] org_structure_api 只读 facade 契约测试。

隔离临时 SQLite（不含 tenant_id 列，租户守卫按旧库语义直通）+ 假 TokenService。
覆盖：legacy 树/历史 as_of 409、scope-resolve、角色/岗位/人员/调整单列表、
      组织/组织单元树与列表、汇总、实体版本历史、权限配置扩展字段。
"""
# ALLOW_RAW_SQL: 测试在 tmp_path 临时库自建最小表与种子。

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import json
import sqlite3

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api import org_structure_api
from meta.api.org_structure_api import org_structure_bp
from meta.services import auth_middleware as auth_mw


class _FakeTokenService:
    user = {}

    @classmethod
    def verify_token(cls, token):
        return dict(cls.user)


class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


@pytest.fixture(autouse=True)
def _patch_auth(monkeypatch):
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist)
    monkeypatch.setattr(auth_mw, '_extract_token', lambda: 'test-token')
    monkeypatch.setenv('APP_ENV', 'test')
    _FakeTokenService.user = {
        'user_id': 1, 'username': 'admin', 'party_id': 1, 'permissions': ['*'],
    }


SCHEMA = """
CREATE TABLE orgs (
  id INTEGER PRIMARY KEY, code TEXT, name TEXT, parent_id INTEGER,
  org_kind TEXT, org_subtype TEXT, org_type TEXT, status TEXT,
  manager_id INTEGER, updated_at TEXT, tenant_id INTEGER DEFAULT 1
);
CREATE TABLE org_unit (
  id INTEGER PRIMARY KEY, code TEXT, name TEXT, parent_id INTEGER,
  org_type TEXT, org_subtype TEXT, status TEXT, security_org_id INTEGER,
  manager_employee_id INTEGER, updated_at TEXT, tenant_id INTEGER DEFAULT 1
);
CREATE TABLE position (
  id INTEGER PRIMARY KEY, code TEXT, title TEXT, org_unit_id INTEGER,
  reports_to_position_id INTEGER, hiring_status TEXT, status TEXT,
  fte_capacity REAL, headcount_limit INTEGER, updated_at TEXT,
  tenant_id INTEGER DEFAULT 1
);
CREATE TABLE employment (
  id INTEGER PRIMARY KEY, employee_id INTEGER, status TEXT
);
CREATE TABLE employees (
  id INTEGER PRIMARY KEY, code TEXT, name TEXT, status TEXT
);
CREATE TABLE assignment (
  id INTEGER PRIMARY KEY, employment_id INTEGER, org_unit_id INTEGER,
  position_id INTEGER, assignment_type TEXT, is_primary INTEGER, status TEXT,
  effective_start_date TEXT, effective_end_date TEXT
);
CREATE TABLE org_role_assignments (
  id INTEGER PRIMARY KEY, org_entity TEXT, org_id INTEGER, role_code TEXT,
  assignee_type TEXT, assignee_id INTEGER, is_primary INTEGER,
  effective_from TEXT, effective_to TEXT, status TEXT,
  tenant_id INTEGER DEFAULT 1
);
CREATE TABLE org_adjustments (
  id INTEGER PRIMARY KEY, adjustment_no TEXT, title TEXT, effective_date TEXT,
  status TEXT, scope_entities TEXT, retry_count INTEGER, last_error TEXT,
  tenant_id INTEGER DEFAULT 1
);
CREATE TABLE org_adjustment_items (
  id INTEGER PRIMARY KEY, adjustment_id INTEGER, target_entity TEXT,
  target_id INTEGER, operation TEXT
);
CREATE TABLE org_entity_versions (
  id INTEGER PRIMARY KEY, org_entity TEXT, org_id INTEGER, version_no INTEGER,
  effective_from TEXT, effective_to TEXT, snapshot_json TEXT,
  change_reason TEXT, adjustment_id INTEGER
);
CREATE TABLE org_members (
  id INTEGER PRIMARY KEY, org_id INTEGER, user_id INTEGER, is_manager INTEGER
);
CREATE TABLE users (
  id INTEGER PRIMARY KEY, username TEXT, display_name TEXT, email TEXT
);
CREATE TABLE org_hierarchy_defs (
  id INTEGER PRIMARY KEY, code TEXT, name TEXT, purpose TEXT,
  scope_entity TEXT, is_default INTEGER, status TEXT
);
CREATE TABLE org_hierarchy_versions (
  id INTEGER PRIMARY KEY, hierarchy_id INTEGER, version_no INTEGER,
  status TEXT, effective_from TEXT, effective_to TEXT, change_note TEXT,
  published_at TEXT
);
CREATE TABLE org_hierarchy_nodes (
  id INTEGER PRIMARY KEY, version_id INTEGER, org_id INTEGER,
  parent_org_id INTEGER, tree_order INTEGER
);
CREATE TABLE org_hierarchy_closure (
  id INTEGER PRIMARY KEY, version_id INTEGER, ancestor_id INTEGER,
  descendant_id INTEGER, depth INTEGER
);
CREATE TABLE org_hierarchy_closures (
  id INTEGER PRIMARY KEY, version_id INTEGER, ancestor_entity TEXT,
  ancestor_id INTEGER, descendant_entity TEXT, descendant_id INTEGER,
  depth INTEGER
);
"""

SEED = """
INSERT INTO orgs (id, code, name, parent_id, org_kind, org_subtype, org_type, status, updated_at)
VALUES (1, 'HQ', '总部', NULL, 'legal_entity', 'company', 'group', 'active', '2026-12-01'),
       (2, 'RD', '研发部', 1, 'operating_unit', 'division', 'department', 'active', '2026-12-02'),
       (3, 'TEAM', '平台组', 2, 'team', 'team', 'team', 'active', '2026-12-03');

INSERT INTO org_unit (id, code, name, parent_id, org_type, status, security_org_id, manager_employee_id)
VALUES (10, 'U_RD', '研发中心', NULL, 'hcm_org', 'active', 2, 99),
       (11, 'U_PLAT', '平台部', 10, 'hcm_org', 'active', 2, 100);

INSERT INTO position (id, code, title, org_unit_id, reports_to_position_id, hiring_status, status)
VALUES (100, 'P_DEV', '开发工程师', 11, 101, 'filled', 'active'),
       (101, 'P_LEAD', '技术负责人', 10, NULL, 'filled', 'active'),
       (102, 'P_QA', '测试工程师', 11, 101, 'open', 'active');

INSERT INTO employees (id, code, name, status)
VALUES (201, 'E001', '张三', 'active'), (202, 'E002', '李四', 'active');

INSERT INTO employment (id, employee_id, status)
VALUES (301, 201, 'active'), (302, 202, 'active');

INSERT INTO assignment (id, employment_id, org_unit_id, position_id, assignment_type, is_primary, status, effective_start_date, effective_end_date)
VALUES (401, 301, 11, 100, 'primary', 1, 'active', '2026-01-01', NULL),
       (402, 302, 11, 102, 'primary', 1, 'active', '2026-01-01', NULL);

INSERT INTO org_role_assignments (id, org_entity, org_id, role_code, assignee_type, assignee_id, is_primary, effective_from, effective_to, status)
VALUES (501, 'org', 1, 'manager', 'employee', 202, 1, '2026-01-01', NULL, 'active'),
       (502, 'org', 2, 'manager', 'employee', 201, 1, '2026-01-01', NULL, 'active');

INSERT INTO org_adjustments (id, adjustment_no, title, effective_date, status, scope_entities)
VALUES (601, 'ADJ-001', '研发部拆分', '2026-06-01', 'published', '2');

INSERT INTO org_adjustment_items (id, adjustment_id, target_entity, target_id, operation)
VALUES (701, 601, 'org', 2, 'update');

INSERT INTO org_entity_versions (id, org_entity, org_id, version_no, effective_from, effective_to, snapshot_json, change_reason, adjustment_id)
VALUES (801, 'org', 2, 1, '2026-01-01', '2026-06-01',
        '{"name": "研发部(旧)", "code": "RD_OLD"}', '初始', NULL),
       (802, 'org', 2, 2, '2026-06-01', NULL,
        '{"name": "研发部", "code": "RD"}', '拆分', 601);

INSERT INTO org_members (id, org_id, user_id, is_manager) VALUES (901, 1, 1, 0);
"""


@pytest.fixture()
def world(tmp_path, monkeypatch):
    db_path = tmp_path / 'org_structure.db'
    conn = sqlite3.connect(str(db_path))
    conn.executescript(SCHEMA)
    conn.executescript(SEED)
    conn.commit()
    conn.close()
    monkeypatch.setenv('SQLITE_DB_PATH', str(db_path))
    monkeypatch.setenv('ORG_HIERARCHY_SOURCE_SECURITY', 'legacy')
    monkeypatch.setenv('ORG_HIERARCHY_SOURCE_MANAGEMENT', 'legacy')
    monkeypatch.delenv('ORG_HIERARCHY_SOURCE_DEFAULT', raising=False)
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(org_structure_bp)

    @app.before_request
    def _bind_tenant():
        from flask import g
        tid = _FakeTokenService.user.get('tenant_id')
        if tid is not None:
            g.tenant_id = int(tid)

    client = app.test_client()
    return client, db_path


def _ok(resp):
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body['success'] is True, body
    return body['data']


# ----------------------------------------------------------------------
# 树 / scope-resolve
# ----------------------------------------------------------------------

def test_legacy_security_tree_and_as_of_not_supported(world):
    client, _ = world
    data = _ok(client.get('/api/v1/org-structure/hierarchy/tree?view=security'))
    assert data['source_mode'] == 'legacy'
    assert data['total'] == 3
    nodes = {n['id']: n for n in data['nodes']}
    assert nodes[2]['parent_id'] == 1
    assert nodes[2]['depth'] == 1
    assert nodes[1]['child_count'] == 1
    assert nodes[2]['badges']['org_kind'] == 'operating_unit'

    # 搜索 / 根节点过滤
    searched = _ok(client.get('/api/v1/org-structure/hierarchy/tree?view=security&search=研发'))
    assert [n['id'] for n in searched['nodes']] == [2]
    rooted = _ok(client.get('/api/v1/org-structure/hierarchy/tree?view=security&root_id=2'))
    assert {n['id'] for n in rooted['nodes']} == {2, 3}

    # legacy 来源历史 as_of 拒绝
    resp = client.get('/api/v1/org-structure/hierarchy/tree?view=security&as_of=2026-01-01')
    assert resp.status_code == 409
    body = resp.get_json()
    assert body['success'] is False
    assert body.get('error_code') == 'as_of_not_supported'


def test_legacy_management_tree_uses_org_unit(world):
    client, _ = world
    data = _ok(client.get('/api/v1/org-structure/hierarchy/tree?view=management'))
    assert data['source_mode'] == 'legacy'
    assert [n['id'] for n in data['nodes']] == [10, 11]
    assert data['nodes'][1]['parent_id'] == 10


def test_legacy_other_purpose_returns_empty_with_reason(world):
    client, _ = world
    data = _ok(client.get('/api/v1/org-structure/hierarchy/tree?view=reporting'))
    assert data['nodes'] == []
    assert data['hierarchy'] is None
    assert data['empty_reason'] == 'not_switched'


def test_scope_resolve_legacy_security_descendants(world):
    client, _ = world
    resp = client.post('/api/v1/org-structure/hierarchy/scope-resolve', json={
        'view': 'security',
        'selected_node_ids': [2],
        'include_descendants': True,
        'targets': ['org', 'org_unit', 'position', 'employee',
                    'org_role_assignment', 'org_adjustment'],
    })
    data = _ok(resp)
    assert data['source_mode'] == 'legacy'
    assert data['empty'] is False
    assert data['targets']['org']['ids'] == [2, 3]
    assert data['targets']['org_unit']['ids'] == [10, 11]
    assert sorted(data['targets']['position']['ids']) == [100, 101, 102]
    assert data['targets']['employee']['ids'] == [201, 202]
    assert data['targets']['org_role_assignment']['ids'] == [502]
    assert data['targets']['org_adjustment']['ids'] == [601]

    empty = _ok(client.post('/api/v1/org-structure/hierarchy/scope-resolve', json={
        'view': 'security', 'selected_node_ids': [],
    }))
    assert empty['empty'] is True
    assert empty['targets']['org']['ids'] == []

    # legacy 历史 as_of 409
    resp = client.post('/api/v1/org-structure/hierarchy/scope-resolve', json={
        'view': 'security', 'selected_node_ids': [1], 'as_of': '2026-01-01',
    })
    assert resp.status_code == 409


def test_scope_resolve_position_view(world):
    client, _ = world
    data = _ok(client.post('/api/v1/org-structure/hierarchy/scope-resolve', json={
        'view': 'position_reports_to',
        'selected_node_ids': [101],
        'targets': ['position', 'org_unit', 'org'],
    }))
    assert data['targets']['position']['ids'] == [100, 101, 102]
    assert sorted(data['targets']['org_unit']['ids']) == [10, 11]
    assert data['targets']['org']['ids'] == [2]


# ----------------------------------------------------------------------
# 定义 / 版本 / 节点
# ----------------------------------------------------------------------

def test_hierarchy_defs_empty_cleanly(world):
    client, _ = world
    data = _ok(client.get('/api/v1/org-structure/hierarchy/defs'))
    assert data['items'] == []
    assert data['total'] == 0


def test_hierarchy_versions_requires_hierarchy_id(world):
    client, _ = world
    resp = client.get('/api/v1/org-structure/hierarchy/versions')
    assert resp.status_code == 400
    assert resp.get_json()['success'] is False


def test_hierarchy_versions_purpose_resolves_default(world):
    client, db_path = world
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO org_hierarchy_defs (id, code, name, purpose, scope_entity, "
        "is_default, status) VALUES (1, 'security_default', '安全层级', "
        "'security', 'org', 1, 'active')")
    conn.execute(
        "INSERT INTO org_hierarchy_versions (id, hierarchy_id, version_no, "
        "status, effective_from, effective_to, change_note, published_at) "
        "VALUES (11, 1, 1, 'published', '2026-01-01', NULL, '初始发布', "
        "'2026-01-01 09:00:00')")
    conn.commit()
    conn.close()

    data = _ok(client.get('/api/v1/org-structure/hierarchy/versions?purpose=security'))
    assert data['total'] == 1
    assert data['items'][0]['version_no'] == 1
    assert data['items'][0]['status'] == 'published'


# ----------------------------------------------------------------------
# 列表 / 树 / 汇总
# ----------------------------------------------------------------------

def test_org_units_tree_historical_hides_manager_projection(world):
    client, _ = world
    current = _ok(client.get('/api/v1/org-structure/org-units/tree'))
    nodes = {n['id']: n for n in current['nodes']}
    assert nodes[10]['manager_employee_id'] == 99
    assert nodes[10]['child_count'] == 1

    historical = _ok(client.get(
        '/api/v1/org-structure/org-units/tree?as_of=2026-01-01'))
    nodes_h = {n['id']: n for n in historical['nodes']}
    assert nodes_h[10]['manager_employee_id'] is None


def test_list_orgs_with_primary_manager_and_scope_filter(world):
    client, _ = world
    data = _ok(client.get('/api/v1/org-structure/orgs'))
    assert data['total'] == 3
    rows = {row['id']: row for row in data['items']}
    assert rows[1]['member_count'] == 1
    assert rows[1]['primary_manager']['assignee_id'] == 202
    assert rows[2]['primary_manager']['assignee_id'] == 201

    filtered = _ok(client.get('/api/v1/org-structure/orgs?id__in=2,3&search=研发'))
    assert [row['id'] for row in filtered['items']] == [2]

    sentinel = _ok(client.get('/api/v1/org-structure/orgs?id__in=-1'))
    assert sentinel['items'] == [] and sentinel['total'] == 0


def test_list_orgs_historical_overlays_version_snapshot(world):
    client, _ = world
    data = _ok(client.get('/api/v1/org-structure/orgs?as_of=2026-03-01&id__in=2'))
    row = data['items'][0]
    assert row['code'] == 'RD_OLD'
    assert row['name'] == '研发部(旧)'
    # 历史时点由 OrgRoleService.primary_manager(as_of) 求值：2026-01-01 起有效
    assert row['primary_manager']['assignee_id'] == 201


def test_list_org_units_and_scope_filter(world):
    client, _ = world
    data = _ok(client.get('/api/v1/org-structure/org-units?id__in=10,11'))
    assert data['total'] == 2
    rows = {row['id']: row for row in data['items']}
    # 角色分派示例中无 org_unit 角色 → primary_manager 为 None（不读投影冒充）
    assert rows[10]['primary_manager'] is None
    assert rows[11]['name'] == '平台部'


def test_list_positions_with_scope_filter_and_headcount(world):
    client, _ = world
    data = _ok(client.get('/api/v1/org-structure/positions?id__in=100,101,102'))
    assert data['total'] == 3
    rows = {row['id']: row for row in data['items']}
    assert rows[100]['headcount'] == 1
    assert rows[100]['org_unit_name'] == '平台部'
    assert rows[101]['headcount'] == 0
    assert rows[100]['vacancy_count'] == 0
    assert rows[101]['vacancy_count'] == 1

    scoped = _ok(client.get('/api/v1/org-structure/positions?org_unit_id__in=11'))
    assert sorted(row['id'] for row in scoped['items']) == [100, 102]


def test_list_employees_with_scope_filter(world):
    client, _ = world
    data = _ok(client.get('/api/v1/org-structure/employees?employee_id__in=201'))
    assert data['total'] == 1
    row = data['items'][0]
    assert row['employee_id'] == 201
    assert row['name'] == '张三'
    assert row['position_title'] == '开发工程师'
    assert row['is_primary'] is True

    # as_of 早于生效日 → 空
    early = _ok(client.get('/api/v1/org-structure/employees?as_of=2025-01-01'))
    assert early['items'] == []
    # security_org_id 经 org_unit 映射过滤（org 2 关联两个 org_unit）
    by_org = _ok(client.get('/api/v1/org-structure/employees?security_org_id=2'))
    assert by_org['total'] == 2
    none_org = _ok(client.get('/api/v1/org-structure/employees?security_org_id=3'))
    assert none_org['items'] == []


def test_list_roles_and_adjustments_with_as_of(world):
    client, _ = world
    roles = _ok(client.get('/api/v1/org-structure/roles?as_of=2026-12-19'))
    assert roles['total'] == 2
    assert roles['items'][0]['assignee_name']
    by_org = _ok(client.get('/api/v1/org-structure/roles?org_id=1'))
    assert [row['id'] for row in by_org['items']] == [501]
    assert by_org['items'][0]['org_name'] == '总部'

    adjustments = _ok(client.get('/api/v1/org-structure/adjustments'))
    assert adjustments['total'] == 1
    assert adjustments['items'][0]['adjustment_no'] == 'ADJ-001'
    scoped = _ok(client.get('/api/v1/org-structure/adjustments?org_ids=2'))
    assert scoped['total'] == 1
    scoped_single = _ok(client.get('/api/v1/org-structure/adjustments?org_id=2'))
    assert scoped_single['total'] == 1
    future = _ok(client.get('/api/v1/org-structure/adjustments?as_of=2026-01-01'))
    assert future['total'] == 0


def test_list_roles_include_history_and_status_filter(world):
    client, db_path = world
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO org_role_assignments (id, org_entity, org_id, role_code, "
        "assignee_type, assignee_id, is_primary, effective_from, effective_to, status) "
        "VALUES (503, 'org', 1, 'supervisor', 'employee', 201, 0, "
        "'2026-01-01', NULL, 'inactive')")
    conn.commit()
    conn.close()

    active_only = _ok(client.get('/api/v1/org-structure/roles?org_id=1'))
    assert [row['id'] for row in active_only['items']] == [501]
    with_history = _ok(client.get(
        '/api/v1/org-structure/roles?org_id=1&include_history=true'))
    assert {row['id'] for row in with_history['items']} == {501, 503}
    inactive = _ok(client.get(
        '/api/v1/org-structure/roles?org_id=1&status=inactive'))
    assert [row['id'] for row in inactive['items']] == [503]


def test_entity_versions_history(world):
    client, _ = world
    data = _ok(client.get(
        '/api/v1/org-structure/entity-versions?entity_type=org&entity_id=2'))
    assert data['total'] == 2
    snapshots = [item['snapshot'] for item in data['items']]
    assert snapshots[0]['code'] == 'RD_OLD'

    at_old = _ok(client.get(
        '/api/v1/org-structure/entity-versions?entity_type=org&entity_id=2&as_of=2026-03-01'))
    assert at_old['total'] == 1
    assert at_old['items'][0]['version_no'] == 1


def test_org_summary(world):
    client, _ = world
    data = _ok(client.get('/api/v1/org-structure/orgs/2/summary?as_of=2026-12-19'))
    assert data['org_unit_count'] == 2
    assert data['position_count'] == 3
    assert data['incumbent_count'] == 2
    assert data['open_position_count'] == 1
    assert data['primary_manager']['assignee_id'] == 201
    assert data['primary_manager_name'] == '张三'
    assert data['primary_manager_role_code'] == 'manager'
    assert data['parent_id'] == 1
    assert data['parent_name'] == '总部'
    assert data['security_parent_id'] == 1
    assert data['management_parent_id'] == 1
    assert data['management_parent_name'] == '总部'
    assert data['source_mode'] == 'legacy'
    assert data['hierarchy']['purpose'] == 'security'

    missing = client.get('/api/v1/org-structure/orgs/9999/summary')
    assert missing.status_code == 404


def test_runtime_config_reflects_enforced_flag(world, monkeypatch):
    client, _ = world
    monkeypatch.delenv('ORG_ADJUSTMENT_ENFORCED', raising=False)
    data = _ok(client.get('/api/v1/org-structure/runtime-config'))
    assert data['adjustment_enforced'] is False
    assert data['adjustment_read_only'] is False
    assert data['source_modes'] == {'security': 'legacy', 'management': 'legacy'}

    monkeypatch.setenv('ORG_ADJUSTMENT_ENFORCED', '1')
    enforced = _ok(client.get('/api/v1/org-structure/runtime-config'))
    assert enforced['adjustment_enforced'] is True


def test_hierarchy_tree_and_scope_resolve_new_source(world, monkeypatch):
    client, db_path = world
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO org_hierarchy_defs (id, code, name, purpose, scope_entity, "
        "is_default, status) VALUES (1, 'security_default', '安全层级', "
        "'security', 'org', 1, 'active')")
    conn.execute(
        "INSERT INTO org_hierarchy_versions (id, hierarchy_id, version_no, "
        "status, effective_from, effective_to, change_note, published_at) "
        "VALUES (11, 1, 1, 'published', '2026-01-01', NULL, '初始发布', "
        "'2026-01-01 09:00:00')")
    conn.execute(
        "INSERT INTO org_hierarchy_nodes (id, version_id, org_id, parent_org_id, "
        "tree_order) VALUES (1, 11, 1, NULL, 0), (2, 11, 2, 1, 0), "
        "(3, 11, 3, 2, 0)")
    conn.execute(
        "INSERT INTO org_hierarchy_closures (id, version_id, ancestor_entity, "
        "ancestor_id, descendant_entity, descendant_id, depth) VALUES "
        "(1, 11, 'org', 1, 'org', 1, 0), (2, 11, 'org', 1, 'org', 2, 1), "
        "(3, 11, 'org', 1, 'org', 3, 2), (4, 11, 'org', 2, 'org', 2, 0), "
        "(5, 11, 'org', 2, 'org', 3, 1), (6, 11, 'org', 3, 'org', 3, 0)")
    conn.commit()
    conn.close()
    monkeypatch.setenv('ORG_HIERARCHY_SOURCE_SECURITY', 'new')

    # 新来源允许历史时点，且返回层级/版本元数据与节点深度
    tree = _ok(client.get(
        '/api/v1/org-structure/hierarchy/tree?view=security&as_of=2026-06-01'))
    assert tree['source_mode'] == 'new'
    assert tree['hierarchy']['version_id'] == 11
    assert [n['id'] for n in tree['nodes']] == [1, 2, 3]
    assert [n['depth'] for n in tree['nodes']] == [0, 1, 2]
    assert tree['nodes'][0]['child_count'] == 1

    # root_id 裁剪 + 历史时点早于版本生效 → 空集而非 409
    subtree = _ok(client.get(
        '/api/v1/org-structure/hierarchy/tree?view=security&as_of=2026-06-01&root_id=2'))
    assert [n['id'] for n in subtree['nodes']] == [2, 3]
    pre = _ok(client.get(
        '/api/v1/org-structure/hierarchy/tree?view=security&as_of=2025-06-01'))
    assert pre['nodes'] == []

    # scope-resolve 走新来源闭包扩展（含自身，不返回 legacy 409）
    resolved = _ok(client.post('/api/v1/org-structure/hierarchy/scope-resolve', json={
        'view': 'security', 'selected_node_ids': [1],
        'include_descendants': True, 'as_of': '2026-06-01',
        'targets': ['org'],
    }))
    assert resolved['source_mode'] == 'new'
    assert resolved['targets']['org']['ids'] == [1, 2, 3]
    leaf = _ok(client.post('/api/v1/org-structure/hierarchy/scope-resolve', json={
        'view': 'security', 'selected_node_ids': [2],
        'include_descendants': True, 'as_of': '2026-06-01',
        'targets': ['org'],
    }))
    assert leaf['targets']['org']['ids'] == [2, 3]

    # 摘要新来源上级解析（ancestors 走新层级闭包）
    summary = _ok(client.get(
        '/api/v1/org-structure/orgs/2/summary?as_of=2026-06-01'))
    assert summary['source_mode'] == 'new'
    assert summary['security_parent_id'] == 1
    assert summary['security_parent_name'] == '总部'


# ----------------------------------------------------------------------
# 权限边界 / 跨租户
# ----------------------------------------------------------------------

def test_readonly_facade_requires_permission_403(world):
    client, _ = world
    # 只有 org:read 权限：角色分派/调整单/层级树等需要各自权限码 → 403
    _FakeTokenService.user = {
        'user_id': 2, 'username': 'viewer', 'party_id': 1, 'permissions': ['org:read'],
    }
    resp = client.get('/api/v1/org-structure/roles?org_entity=org&org_id=1')
    assert resp.status_code == 403, resp.get_data(as_text=True)
    resp = client.get('/api/v1/org-structure/adjustments')
    assert resp.status_code == 403, resp.get_data(as_text=True)
    resp = client.get('/api/v1/org-structure/hierarchy/tree?view=security')
    assert resp.status_code == 403, resp.get_data(as_text=True)
    # 有 org:read 的摘要仍可访问
    _ok(client.get('/api/v1/org-structure/orgs/1/summary'))


def test_cross_tenant_isolation_404_and_empty(world):
    client, db_path = world
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO orgs (id, code, name, parent_id, org_kind, org_subtype, org_type, status, updated_at, tenant_id) "
        "VALUES (101, 'T2HQ', '租户二总部', NULL, 'legal_entity', 'company', 'group', 'active', '2026-12-01', 2)")
    conn.commit()
    conn.close()

    _FakeTokenService.user = {
        'user_id': 3, 'username': 't2_admin', 'party_id': 2,
        'permissions': ['*'], 'tenant_id': 2,
    }
    # 租户二的用户看不到租户一的组织（404），只能看到自己的
    resp = client.get('/api/v1/org-structure/orgs/1/summary')
    assert resp.status_code == 404, resp.get_data(as_text=True)
    _ok(client.get('/api/v1/org-structure/orgs/101/summary'))
    # legacy 层级树按租户过滤，只返回租户二的组织
    tree = _ok(client.get('/api/v1/org-structure/hierarchy/tree?view=security'))
    assert [n['id'] for n in tree['nodes']] == [101]
    # 角色分派列表不泄漏租户一数据
    roles = _ok(client.get('/api/v1/org-structure/roles?org_entity=org&org_id=1'))
    assert roles['items'] == []

# --- P2 PG 兼容（批 73）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
