# -*- coding: utf-8 -*-
"""通用任务取人器测试（M5-2 / spec §9.5）

覆盖：user / role / group / org(descendants) / position / job_level /
manager / manager_chain（levels + min_job_level + top_worker_id）/
position_hierarchy / expression / initiator_choice；空池原因；
汇报线一次批量拉取（无 N+1）；建任务写入 assign_explain / stage_no。
"""

import json
import os
import re
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.core import task_assignee_resolver as resolver
from meta.services.approval_task_service import ApprovalTaskService

_SCHEMA = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY, username TEXT UNIQUE, status TEXT DEFAULT 'active'
);
CREATE TABLE permission_sets (id INTEGER PRIMARY KEY, code TEXT UNIQUE);
CREATE TABLE user_permission_sets (
    id INTEGER PRIMARY KEY, user_id INTEGER, permission_set_id INTEGER
);
CREATE TABLE orgs (
    id INTEGER PRIMARY KEY, code TEXT, parent_id INTEGER, status TEXT DEFAULT 'active'
);
CREATE TABLE org_members (id INTEGER PRIMARY KEY, org_id INTEGER, user_id INTEGER,
    is_manager INTEGER DEFAULT 0);
CREATE TABLE employees (
    id INTEGER PRIMARY KEY, user_id INTEGER, manager_employee_id INTEGER,
    job_grade TEXT, position TEXT, org_id INTEGER, status TEXT DEFAULT 'active'
);
"""

_TASK_SCHEMA = """
CREATE TABLE purchase_orders (
    id INTEGER PRIMARY KEY, order_no TEXT, org_id INTEGER, document_type_id INTEGER,
    status TEXT, approval_status TEXT, gross_amount REAL
);
CREATE TABLE tasks (
    id TEXT PRIMARY KEY, code TEXT UNIQUE, title TEXT NOT NULL, type TEXT NOT NULL,
    status TEXT NOT NULL, priority TEXT, app_id TEXT, executor_type TEXT NOT NULL,
    assign_policy TEXT, executor_candidates TEXT, executor_config TEXT,
    inputs TEXT, doc_ref TEXT, doc_ref_type TEXT, doc_ref_id TEXT,
    created_by TEXT, created_at TEXT, attempt INTEGER, stage_no INTEGER
);
"""


class _DS:
    def __init__(self, conn):
        self.conn = conn
        self.queries = []

    def query(self, sql, params=None):
        self.queries.append(sql)
        cur = self.conn.execute(sql, list(params or []))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, list(params or []))


@pytest.fixture
def conn():
    connection = _p2_mem_conn()
    connection.executescript(_SCHEMA)
    _seed(connection)
    yield connection
    connection.close()


@pytest.fixture
def ds(conn):
    return _DS(conn)


def _seed(connection):
    users = [(1, 'alice'), (2, 'bob'), (3, 'carol'), (4, 'dave'), (5, 'erin')]
    connection.executemany('INSERT INTO users (id, username) VALUES (?, ?)', users)
    connection.executemany(
        'INSERT INTO orgs (id, code, parent_id) VALUES (?, ?, ?)',
        [(1, 'HQ', None), (2, 'SALES', 1), (3, 'SALES_EAST', 2), (4, 'HR', 1)])
    connection.executemany(
        'INSERT INTO org_members (id, org_id, user_id, is_manager) '
        'VALUES (?, ?, ?, ?)',
        [(1, 1, 1, 1), (2, 2, 2, 0), (3, 3, 3, 0), (4, 4, 4, 0)])
    connection.executemany(
        'INSERT INTO permission_sets (id, code) VALUES (?, ?)',
        [(10, 'APPROVER'), (11, 'MANAGER')])
    connection.executemany(
        'INSERT INTO user_permission_sets (id, user_id, permission_set_id) '
        'VALUES (?, ?, ?)', [(1, 1, 10), (2, 2, 11)])
    # e1 alice → e2 bob → e3 carol → e4 dave（到顶）；e5 erin 挂在 bob 下
    connection.executemany(
        'INSERT INTO employees (id, user_id, manager_employee_id, job_grade, '
        'position, org_id) VALUES (?, ?, ?, ?, ?, ?)',
        [(1, 1, 2, '5', 'Clerk', 1), (2, 2, 3, '7', 'Buyer', 2),
         (3, 3, 4, '9', 'Manager', 3), (4, 4, None, '10', 'Director', 1),
         (5, 5, 2, '6', 'Buyer', 2)])


def _ctx(ds, initiator='alice'):
    return {'data_source': ds, 'initiator': initiator,
            'record_id': 1, 'object_type': 'purchase_order'}


def _step(approver_type, ref=None, routing=None):
    return {'approver_type': approver_type, 'approver_ref': ref,
            'routing_json': json.dumps(routing) if routing else None}


# ───────────────────────── 基础算子 ─────────────────────────

def test_user_type_keeps_literal_refs(ds):
    result = resolver.resolve(_step('user', 'alice,bob'), _ctx(ds))
    assert result.candidates == ['alice', 'bob']
    assert result.reason is None
    assert result.source == 'approver_ref'


def test_user_type_empty_pool_reason(ds):
    result = resolver.resolve(_step('user', ''), _ctx(ds))
    assert result.candidates == []
    assert result.reason == resolver.REASON_NO_MEMBER


def test_role_expands_via_permission_sets(ds):
    result = resolver.resolve(_step('role', 'APPROVER'), _ctx(ds))
    assert result.candidates == ['alice']
    assert result.source == 'user_permission_sets'


def test_unknown_role_reports_no_such_role(ds):
    result = resolver.resolve(_step('role', 'NOPE'), _ctx(ds))
    assert result.candidates == []
    assert result.reason == resolver.REASON_NO_SUCH_ROLE


def test_role_without_ref_reports_no_member(ds):
    """[M5] 缺 approver_ref：不得把 explain 当候选人返回（空池 + 原因）。"""
    result = resolver.resolve(_step('role', ''), _ctx(ds))
    assert result.candidates == []
    assert result.source == 'user_permission_sets'
    assert result.reason == resolver.REASON_NO_MEMBER
    assert result.explain[0]['field'] == 'approver_ref'


def test_group_uses_org_members(ds):
    result = resolver.resolve(_step('group', 'SALES'), _ctx(ds))
    assert result.candidates == ['bob']


def test_org_self_scope_excludes_children(ds):
    result = resolver.resolve(_step('org', 'SALES'), _ctx(ds))
    assert result.candidates == ['bob']


def test_org_descendants_scope(ds):
    result = resolver.resolve(
        _step('org', 'SALES', {'org_scope': 'descendants'}), _ctx(ds))
    assert result.candidates == ['bob', 'carol']


def test_position_matches_employee_position(ds):
    result = resolver.resolve(_step('position', 'Buyer'), _ctx(ds))
    assert result.candidates == ['bob', 'erin']


def test_job_level_exact_and_min(ds):
    assert resolver.resolve(_step('job_level', '9'), _ctx(ds)).candidates == ['carol']
    result = resolver.resolve(_step('job_level', None, {'min_job_level': 9}), _ctx(ds))
    assert result.candidates == ['carol', 'dave']


def test_manager_one_hop(ds):
    result = resolver.resolve(_step('manager'), _ctx(ds))
    assert result.candidates == ['bob']
    assert result.reason is None


def test_missing_manager_reason(ds):
    result = resolver.resolve(_step('manager'), _ctx(ds, initiator='nobody'))
    assert result.candidates == []
    assert result.reason == resolver.REASON_MISSING_MANAGER


# ───────────────────────── 汇报线 ─────────────────────────

def test_manager_chain_levels(ds):
    assert resolver.resolve(
        _step('manager_chain', None, {'levels': 2}), _ctx(ds)
    ).candidates == ['bob', 'carol']


def test_manager_chain_to_top_when_levels_zero(ds):
    result = resolver.resolve(
        _step('manager_chain', None, {'levels': 0}), _ctx(ds))
    assert result.candidates == ['bob', 'carol', 'dave']


def test_manager_chain_min_job_level_skips_low_grades(ds):
    result = resolver.resolve(
        _step('manager_chain', None, {'levels': 0, 'min_job_level': 9}), _ctx(ds))
    assert result.candidates == ['carol', 'dave']


def test_manager_chain_top_worker_sentinel(ds):
    result = resolver.resolve(
        _step('manager_chain', None, {'levels': 0, 'top_worker_id': 3}), _ctx(ds))
    assert result.candidates == ['bob', 'carol']


def test_manager_chain_include_requester(ds):
    result = resolver.resolve(
        _step('manager_chain', None, {'levels': 1, 'include': ['requester']}),
        _ctx(ds))
    assert result.candidates == ['alice', 'bob']


def test_manager_chain_has_no_n_plus_one(ds):
    """一次批量拉 employee + user：查询条数与链条长度无关。"""
    result = resolver.resolve(
        _step('manager_chain', None, {'levels': 0}), _ctx(ds))
    assert len(result.candidates) == 3
    assert len(ds.queries) <= 4, ds.queries


def test_position_hierarchy_keeps_matched_position(ds):
    result = resolver.resolve(
        _step('position_hierarchy', 'Buyer', {'levels': 0}), _ctx(ds))
    assert result.candidates == ['bob']


# ───────────────────────── 链起点（start_with / approval_chain_of） ─────────────────────────

def test_manager_chain_start_with_self(ds):
    result = resolver.resolve(
        _step('manager_chain', None, {'levels': 0, 'start_with': 'self'}),
        _ctx(ds))
    assert result.candidates == ['alice', 'bob', 'carol', 'dave']


def test_manager_chain_start_with_named_user(ds):
    result = resolver.resolve(
        _step('manager_chain', None, {'levels': 0, 'start_with': 'carol'}),
        _ctx(ds))
    assert result.candidates == ['carol', 'dave']


def test_manager_chain_start_with_unknown_user_reports_missing(ds):
    result = resolver.resolve(
        _step('manager_chain', None, {'levels': 0, 'start_with': 'nobody'}),
        _ctx(ds))
    assert result.candidates == []
    assert result.reason == resolver.REASON_MISSING_MANAGER


def test_manager_chain_approval_chain_of_org(ds):
    """从发起人所在组织的负责人（org_members.is_manager=1）起链。"""
    result = resolver.resolve(
        _step('manager_chain', None, {'levels': 0, 'approval_chain_of': 'org'}),
        _ctx(ds))
    assert result.candidates == ['alice', 'bob', 'carol', 'dave']


def test_position_hierarchy_start_with_position(ds):
    """起点换成该岗位的全部持有人（含本人），再上溯。"""
    result = resolver.resolve(
        _step('position_hierarchy', 'Buyer', {'levels': 0, 'start_with': 'position'}),
        _ctx(ds))
    assert result.candidates == ['bob', 'erin']


# ───────────────────────── 表达式 / 自选 ─────────────────────────

def test_expression_uses_rule_predicate(ds):
    result = resolver.resolve(
        _step('expression', None,
              {'expression': {'field': 'position', 'operator': 'eq',
                              'value_text': 'Buyer'}}),
        _ctx(ds))
    assert result.candidates == ['bob', 'erin']
    assert any(item['field'] == 'position' for item in result.explain)


def test_initiator_choice_reads_ctx(ds):
    ctx = dict(_ctx(ds), approver_selection=['carol'])
    result = resolver.resolve(_step('initiator_choice'), ctx)
    assert result.candidates == ['carol']


def test_unsupported_type_reports_reason(ds):
    result = resolver.resolve(_step('teleporter', 'x'), _ctx(ds))
    assert result.reason == resolver.REASON_UNSUPPORTED


# ───────────────────────── 接入建任务 ─────────────────────────

def _build_task_db():
    connection = _p2_mem_conn()
    connection.executescript(_SCHEMA + _TASK_SCHEMA)
    _seed(connection)
    connection.execute(
        'INSERT INTO purchase_orders (id, order_no, org_id, document_type_id, '
        "status, approval_status, gross_amount) VALUES (1, 'PO-1', 1, 1, "
        "'draft', 'not_required', 12000.0)")
    return connection


def test_create_task_writes_assign_explain_and_stage():
    connection = _build_task_db()
    service = ApprovalTaskService(_DS(connection))
    snapshot = {
        'policy_code': 'PO_ROLE', 'task_type': 'approval', 'amount': 12000.0,
        'steps': [{'step_no': 1, 'stage_no': 2, 'approver_type': 'role',
                   'approver_ref': 'APPROVER', 'approve_mode': 'any',
                   'action_type': 'approve', 'routing_json': None,
                   'sla_hours': None,
                   'min_amount': None, 'max_amount': None}],
    }
    task_id = service.create_task('purchase_order', 1,
                                  policy_snapshot=snapshot, actor='alice')
    assert task_id

    row = connection.execute(
        'SELECT executor_candidates, executor_config, stage_no FROM tasks '
        'WHERE id = ?', [task_id]).fetchone()
    assert json.loads(row[0]) == ['alice']
    config = json.loads(row[1])
    assert config['assign_source'] == 'user_permission_sets'
    assert config['assign_explain']
    assert 'assign_reason' not in config
    assert row[2] == 2
    connection.close()


def test_create_task_empty_pool_records_reason():
    connection = _build_task_db()
    service = ApprovalTaskService(_DS(connection))
    snapshot = {
        'policy_code': 'PO_EMPTY', 'task_type': 'approval',
        'steps': [{'step_no': 1, 'stage_no': 1, 'approver_type': 'role',
                   'approver_ref': 'NOPE', 'approve_mode': 'any',
                   'action_type': 'approve', 'routing_json': None,
                   'sla_hours': None, 'min_amount': None, 'max_amount': None}],
    }
    task_id = service.create_task('purchase_order', 1,
                                  policy_snapshot=snapshot, actor='alice')
    assert task_id
    row = connection.execute(
        'SELECT executor_candidates, executor_config FROM tasks WHERE id = ?',
        [task_id]).fetchone()
    assert json.loads(row[0]) == []
    assert json.loads(row[1])['assign_reason'] == resolver.REASON_NO_SUCH_ROLE
    connection.close()


def test_create_task_writes_stage_quorum_and_completion_mode():
    """首阶段会签聚合 + quorum 落 executor_config（spec §9.4）。"""
    connection = _build_task_db()
    service = ApprovalTaskService(_DS(connection))
    snapshot = {
        'policy_code': 'PO_QUORUM', 'task_type': 'approval',
        'steps': [{'step_no': 1, 'stage_no': 1, 'approver_type': 'role',
                   'approver_ref': 'APPROVER', 'approve_mode': 'all',
                   'action_type': 'approve',
                   'routing_json': json.dumps({'quorum': {'required': 2}}),
                   'sla_hours': None, 'min_amount': None, 'max_amount': None}],
    }
    task_id = service.create_task('purchase_order', 1,
                                  policy_snapshot=snapshot, actor='alice')
    assert task_id
    row = connection.execute(
        'SELECT executor_config FROM tasks WHERE id = ?', [task_id]).fetchone()
    config = json.loads(row[0])
    assert config['completion_mode'] == 'all'
    assert config['quorum_required'] == 2
    connection.close()


# ───────────────────────── 元模型改名（表名/列名 SSOT） ─────────────────────────

_RENAMED_SCHEMA = """
CREATE TABLE people (
    id INTEGER PRIMARY KEY, username TEXT UNIQUE, status TEXT DEFAULT 'active'
);
CREATE TABLE perm_sets (id INTEGER PRIMARY KEY, code TEXT UNIQUE);
CREATE TABLE user_permission_sets (
    id INTEGER PRIMARY KEY, user_id INTEGER, permission_set_id INTEGER
);
CREATE TABLE units (
    id INTEGER PRIMARY KEY, code TEXT, parent_id INTEGER, status TEXT DEFAULT 'active'
);
CREATE TABLE unit_members (
    id INTEGER PRIMARY KEY, unit_id INTEGER, person_id INTEGER,
    is_manager INTEGER DEFAULT 0
);
CREATE TABLE staff_records (
    id INTEGER PRIMARY KEY, person_id INTEGER, manager_employee_id INTEGER,
    job_grade TEXT, position TEXT, unit_id INTEGER, status TEXT DEFAULT 'active'
);
"""


def _seed_renamed(connection):
    connection.executemany(
        'INSERT INTO people (id, username) VALUES (?, ?)',
        [(1, 'alice'), (2, 'bob'), (3, 'carol'), (4, 'dave'), (5, 'erin')])
    connection.executemany(
        'INSERT INTO units (id, code, parent_id) VALUES (?, ?, ?)',
        [(1, 'HQ', None), (2, 'SALES', 1), (3, 'SALES_EAST', 2), (4, 'HR', 1)])
    connection.executemany(
        'INSERT INTO unit_members (id, unit_id, person_id, is_manager) '
        'VALUES (?, ?, ?, ?)',
        [(1, 1, 1, 1), (2, 2, 2, 0), (3, 3, 3, 0), (4, 4, 4, 0)])
    connection.executemany(
        'INSERT INTO perm_sets (id, code) VALUES (?, ?)',
        [(10, 'APPROVER'), (11, 'MANAGER')])
    connection.executemany(
        'INSERT INTO user_permission_sets (id, user_id, permission_set_id) '
        'VALUES (?, ?, ?)', [(1, 1, 10), (2, 2, 11)])
    connection.executemany(
        'INSERT INTO staff_records (id, person_id, manager_employee_id, '
        'job_grade, position, unit_id) VALUES (?, ?, ?, ?, ?, ?)',
        [(1, 1, 2, '5', 'Clerk', 1), (2, 2, 3, '7', 'Buyer', 2),
         (3, 3, 4, '9', 'Manager', 3), (4, 4, None, '10', 'Director', 1),
         (5, 5, 2, '6', 'Buyer', 2)])


@pytest.fixture
def renamed_ds():
    """把 5 个 BO 的表名/列名换成另一套（people/units/...），验证 SQL 走元模型。"""
    from meta.core.models import FieldType, MetaField, MetaObject, registry
    from meta.core.metadata_resolver import MetadataResolver

    saved = dict(registry._objects)
    MetadataResolver.clear_cache()

    def _field(field_id, db_column):
        return MetaField(id=field_id, name=field_id,
                         field_type=FieldType.STRING, db_column=db_column)

    registry._objects.update({
        'user': MetaObject(id='user', name='User', table_name='people',
                           fields=[_field('username', 'username'),
                                   _field('status', 'status')]),
        'permission_set': MetaObject(
            id='permission_set', name='PermissionSet', table_name='perm_sets',
            fields=[_field('code', 'code')]),
        'org': MetaObject(id='org', name='Org', table_name='units',
                          fields=[_field('code', 'code'),
                                  _field('parent_id', 'parent_id')]),
        'org_member': MetaObject(
            id='org_member', name='OrgMember', table_name='unit_members',
            fields=[_field('org_id', 'unit_id'),
                    _field('user_id', 'person_id'),
                    _field('is_manager', 'is_manager')]),
        'employee': MetaObject(
            id='employee', name='Employee', table_name='staff_records',
            fields=[_field('user_id', 'person_id'),
                    _field('org_id', 'unit_id'),
                    _field('manager_employee_id', 'manager_employee_id'),
                    _field('job_grade', 'job_grade'),
                    _field('position', 'position'),
                    _field('status', 'status')]),
    })

    connection = _p2_mem_conn()
    connection.executescript(_RENAMED_SCHEMA)
    _seed_renamed(connection)
    data_source = _DS(connection)
    yield data_source
    connection.close()
    registry._objects = saved
    MetadataResolver.clear_cache()


def test_renamed_tables_are_resolved_from_metamodel(renamed_ds):
    """BO 表改名后 role/group/org/position/job_level 仍按元模型命中。"""
    assert resolver.resolve(
        _step('role', 'APPROVER'), _ctx(renamed_ds)).candidates == ['alice']
    assert resolver.resolve(
        _step('group', 'SALES'), _ctx(renamed_ds)).candidates == ['bob']
    assert resolver.resolve(
        _step('org', 'SALES', {'org_scope': 'descendants'}),
        _ctx(renamed_ds)).candidates == ['bob', 'carol']
    assert resolver.resolve(
        _step('position', 'Buyer'), _ctx(renamed_ds)).candidates == ['bob', 'erin']
    assert resolver.resolve(
        _step('job_level', '9'), _ctx(renamed_ds)).candidates == ['carol']


def test_renamed_tables_sql_has_no_hardcoded_bo_names(renamed_ds):
    """SQL 不得出现旧表名/旧列名（user_permission_sets 为平台内核表，允许）。"""
    resolver.resolve(_step('role', 'APPROVER'), _ctx(renamed_ds))
    resolver.resolve(_step('group', 'SALES'), _ctx(renamed_ds))
    resolver.resolve(_step('org', 'SALES', {'org_scope': 'descendants'}),
                     _ctx(renamed_ds))
    resolver.resolve(_step('position', 'Buyer'), _ctx(renamed_ds))
    resolver.resolve(_step('job_level', '9'), _ctx(renamed_ds))
    resolver.resolve(_step('manager_chain', None, {'levels': 0}),
                     _ctx(renamed_ds))

    sql = '\n'.join(renamed_ds.queries)
    for legacy in ('users', 'orgs', 'org_members', 'employees',
                   'permission_sets'):
        assert not re.search(r'\b' + legacy + r'\b', sql), sql