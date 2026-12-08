# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件需要构造任务/文书表 DDL 并直查授权与审计表，属接口级集成夹具
"""L4 PII 揭示申请 / 审批 / 授权消费测试（子规格 D-PII-06 / §6.2 / §13）。

覆盖:
  1. 申请：成功建审批任务、幂等复用、审计 requested；
  2. 申请拒绝：非 L4 / 非敏感文书 / 缺原因 / 无权限；
  3. 审批：申请人自批 → 四眼拒绝；他人批准 → 签发一次性 grant；驳回 → failed；
  4. 揭示：持 grant 成功且只用一次、过期 / 他人 / 错字段均拒绝；
  5. v465 迁移幂等播种两个权限码。
"""
import json
import sqlite3
from datetime import datetime, timedelta

import pytest
from flask import Flask

import meta.services.auth_middleware as auth_mw
from meta.api import pii_reveal_api
from meta.api.pii_reveal_api import pii_reveal_bp
from meta.core.sql_adapters import SQLiteAdapter

AUTH = {'Authorization': 'Bearer test-token',
        'Content-Type': 'application/json'}

APPLICANT = {'user_id': 7, 'username': 'applicant', 'permissions': ['*']}
APPROVER = {'user_id': 8, 'username': 'approver', 'permissions': ['*']}
OTHER = {'user_id': 9, 'username': 'other', 'permissions': ['*']}

PERM_DDL = (
    'CREATE TABLE IF NOT EXISTS permissions ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT,'
    'code TEXT UNIQUE,'
    'name TEXT,'
    'resource_type TEXT,'
    'action TEXT)'
)
TASKS_DDL = (
    'CREATE TABLE IF NOT EXISTS tasks ('
    'id TEXT PRIMARY KEY,'
    'tenant_id INTEGER NOT NULL DEFAULT 1,'
    'title TEXT,'
    'type TEXT,'
    'status TEXT,'
    'priority TEXT,'
    'app_id TEXT,'
    'executor_type TEXT,'
    'assign_policy TEXT,'
    'executor_candidates TEXT,'
    'executor_config TEXT,'
    'inputs TEXT,'
    'outputs TEXT,'
    'doc_ref TEXT,'
    'doc_ref_type TEXT,'
    'doc_ref_id TEXT,'
    'created_by TEXT,'
    'created_at TEXT,'
    'finished_at TEXT,'
    'fail_reason TEXT,'
    'executor_assignee TEXT,'
    'stage_no INTEGER,'
    'sla TEXT,'
    'due_at TEXT,'
    'updated_at TEXT)'
)
DOCUMENT_DDL = (
    'CREATE TABLE IF NOT EXISTS person_documents ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT,'
    'tenant_id INTEGER NOT NULL DEFAULT 1,'
    'person_id INTEGER,'
    'document_type_code TEXT,'
    'document_ref TEXT,'
    'document_no TEXT,'
    'is_sensitive INTEGER NOT NULL DEFAULT 0)'
)
# [P2-①] 审批策略唯一真源的最小结构：策略 / 条件 / 步骤（空表 = 无策略回退）
POLICY_DDL = (
    'CREATE TABLE IF NOT EXISTS approval_policies ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT,'
    'code TEXT,'
    'name TEXT,'
    'version INTEGER,'
    'scope_bo TEXT,'
    'trigger_action TEXT,'
    'status TEXT,'
    'priority INTEGER,'
    'effective_from TEXT,'
    'effective_to TEXT,'
    'task_type TEXT,'
    'hit_policy TEXT)'
)
POLICY_CONDITION_DDL = (
    'CREATE TABLE IF NOT EXISTS approval_policy_conditions ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT,'
    'policy_id INTEGER,'
    'group_no INTEGER,'
    'field_id TEXT,'
    'operator TEXT,'
    'value_number REAL,'
    'value_text TEXT,'
    'value_json TEXT)'
)
POLICY_STEP_DDL = (
    'CREATE TABLE IF NOT EXISTS approval_policy_steps ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT,'
    'policy_id INTEGER,'
    'step_no INTEGER,'
    'stage_no INTEGER,'
    'approver_type TEXT,'
    'approver_ref TEXT,'
    'min_amount REAL,'
    'max_amount REAL,'
    'approve_mode TEXT,'
    'action_type TEXT,'
    'routing_json TEXT,'
    'sla_hours REAL)'
)
# [P2-②] 控制参数最小结构（定义默认值 + 全局零维取值）
PARAM_DEF_DDL = (
    'CREATE TABLE IF NOT EXISTS control_parameter_defs ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT,'
    'code TEXT UNIQUE,'
    'name TEXT,'
    'domain TEXT,'
    'value_type TEXT,'
    'target_bo TEXT,'
    'default_value TEXT,'
    'status TEXT,'
    'description TEXT,'
    'created_at TEXT)'
)
PARAM_VALUE_DDL = (
    'CREATE TABLE IF NOT EXISTS control_parameter_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT,'
    'control_parameter_id INTEGER,'
    'value TEXT,'
    'status TEXT,'
    'specificity_rank INTEGER)'
)


class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


class _FakeTokenService:
    user = dict(APPLICANT)

    @classmethod
    def verify_token(cls, token):
        return dict(cls.user)


@pytest.fixture(autouse=True)
def _patch_auth(monkeypatch):
    _FakeTokenService.user = dict(APPLICANT)
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist)
    monkeypatch.setenv('APP_ENV', 'test')


@pytest.fixture()
def ds(tmp_path):
    from meta.core.table_name_validator import register_table_name
    from meta.migrations.v464__access_audit_log import migrate as migrate_v464
    from meta.migrations.v465__pii_reveal_request import migrate as migrate_v465
    from meta.migrations.v470__pii_policy_parameters import migrate as migrate_v470

    register_table_name('tasks')
    register_table_name('person_documents')
    register_table_name('approval_policies')
    register_table_name('approval_policy_conditions')
    register_table_name('approval_policy_steps')

    db_path = tmp_path / 'pii_reveal_request.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(PERM_DDL)
        conn.execute(TASKS_DDL)
        conn.execute(DOCUMENT_DDL)
        conn.execute(POLICY_DDL)
        conn.execute(POLICY_CONDITION_DDL)
        conn.execute(POLICY_STEP_DDL)
        conn.execute(PARAM_DEF_DDL)
        conn.execute(PARAM_VALUE_DDL)
        conn.commit()
    finally:
        conn.close()
    assert migrate_v464(str(db_path)) is True
    assert migrate_v465(str(db_path)) is True
    assert migrate_v470(str(db_path)) is True

    adapter = SQLiteAdapter()
    adapter.connect(path=str(db_path))
    yield adapter
    adapter.disconnect()


@pytest.fixture()
def client(ds):
    app = Flask(__name__)
    app.config['TESTING'] = True
    pii_reveal_api.init_pii_reveal_api(ds)
    app.register_blueprint(pii_reveal_bp)
    return app.test_client()


def _insert_document(ds, sensitive=1, ref='docs/health/2026.pdf',
                     no='HC-2026-001'):
    return ds.insert('person_documents', {
        'tenant_id': 1,
        'person_id': 1,
        'document_type_code': 'health_check',
        'document_ref': ref,
        'document_no': no,
        'is_sensitive': sensitive,
    })


def _insert_policy(ds, steps=None, *, scope_bo='person_document',
                   trigger_action='pii_reveal'):
    """插入一条 active 策略及其步骤；步骤缺省 = 指定成员 approver。"""
    policy_id = ds.insert('approval_policies', {
        'code': 'PII_REVEAL_TEST',
        'name': 'PII 揭示审批',
        'version': 1,
        'scope_bo': scope_bo,
        'trigger_action': trigger_action,
        'status': 'active',
        'priority': 100,
        'effective_from': (datetime.now() - timedelta(days=1)).isoformat(),
        'effective_to': None,
        'task_type': 'approval',
        'hit_policy': 'first',
    })
    for index, step in enumerate(steps or [{}], start=1):
        row = {
            'policy_id': policy_id,
            'step_no': index,
            'stage_no': 1,
            'approver_type': 'user',
            'approver_ref': 'approver',
            'approve_mode': 'any',
            'action_type': 'approve',
            'sla_hours': None,
        }
        row.update(step)
        ds.insert('approval_policy_steps', row)
    return policy_id


def _request_body(record_id, field='document_no'):
    return {
        'object_type': 'person_document',
        'record_id': record_id,
        'field': field,
        'purpose_code': 'compliance_review',
        'reason': '监管抽查需要核对体检结论',
    }


def _create_request(client, ds):
    doc_id = _insert_document(ds)
    resp = client.post('/api/v2/person/pii/reveal-requests',
                       json=_request_body(doc_id), headers=AUTH)
    assert resp.status_code == 200, resp.get_json()
    return doc_id, resp.get_json()['data']


def _approve(client, task_id):
    _FakeTokenService.user = dict(APPROVER)
    return client.post(
        '/api/v2/person/pii/reveal-requests/%s/decision' % task_id,
        json={'decision': 'approve', 'comment': '同意'}, headers=AUTH)


def _reveal(client, doc_id, field='document_no', token=None):
    body = {
        'object_type': 'person_document',
        'record_id': doc_id,
        'field': field,
        'purpose_code': 'compliance_review',
        'reason': '监管抽查',
    }
    if token:
        body['grant_token'] = token
    return client.post('/api/v2/person/pii/reveal', json=body, headers=AUTH)


def _audit_rows(ds):
    return ds.query('SELECT result, deny_reason FROM access_audit_logs '
                    'ORDER BY id')


def _task(ds, task_id):
    rows = ds.query('SELECT * FROM tasks WHERE id = ?', (str(task_id),))
    return rows[0] if rows else None


def test_v465_seeds_permissions(ds):
    rows = ds.query('SELECT code FROM permissions')
    codes = {row['code'] for row in rows}
    assert 'person_pii:reveal_request' in codes
    assert 'person_pii:reveal_approve' in codes


def test_create_request_creates_waiting_approval_task(client, ds):
    doc_id, data = _create_request(client, ds)
    assert data['created'] is True
    assert data['status'] == 'waiting_approval'

    task = _task(ds, data['task_id'])
    assert task['type'] == 'approval'
    assert task['status'] == 'waiting_approval'
    assert task['doc_ref_type'] == 'person_pii_reveal_request'
    assert task['created_by'] == '7'
    inputs = json.loads(task['inputs'])
    assert inputs['record_id'] == doc_id
    assert inputs['field'] == 'document_no'

    rows = _audit_rows(ds)
    assert rows[-1]['result'] == 'denied'
    assert rows[-1]['deny_reason'] == 'requested'


def test_create_request_is_idempotent_for_open_request(client, ds):
    doc_id, first = _create_request(client, ds)
    resp = client.post('/api/v2/person/pii/reveal-requests',
                       json=_request_body(doc_id), headers=AUTH)
    assert resp.status_code == 200
    second = resp.get_json()['data']
    assert second['task_id'] == first['task_id']
    assert second['created'] is False


def test_create_request_rejects_non_l4_object(client, ds):
    doc_id = _insert_document(ds)
    body = _request_body(doc_id)
    body['object_type'] = 'person_bank_account'
    body['field'] = 'account_no'
    resp = client.post('/api/v2/person/pii/reveal-requests',
                       json=body, headers=AUTH)
    assert resp.status_code == 400
    assert resp.get_json()['error_code'] == 'PII_NOT_L4'


def test_create_request_rejects_non_sensitive_document(client, ds):
    doc_id = _insert_document(ds, sensitive=0)
    resp = client.post('/api/v2/person/pii/reveal-requests',
                       json=_request_body(doc_id), headers=AUTH)
    assert resp.status_code == 403
    assert resp.get_json()['error_code'] == 'PII_NOT_SENSITIVE'


def test_create_request_requires_reason(client, ds):
    doc_id = _insert_document(ds)
    body = _request_body(doc_id)
    body.pop('reason')
    resp = client.post('/api/v2/person/pii/reveal-requests',
                       json=body, headers=AUTH)
    assert resp.status_code == 400
    assert resp.get_json()['error_code'] == 'PII_REASON_REQUIRED'


def test_create_request_requires_permission(client, ds):
    doc_id = _insert_document(ds)
    _FakeTokenService.user = {'user_id': 7, 'username': 'applicant',
                              'permissions': ['task.view']}
    resp = client.post('/api/v2/person/pii/reveal-requests',
                       json=_request_body(doc_id), headers=AUTH)
    assert resp.status_code == 403
    assert resp.get_json()['error_code'] == 'PII_FORBIDDEN'


def test_applicant_cannot_approve_own_request(client, ds):
    _doc_id, data = _create_request(client, ds)
    _FakeTokenService.user = dict(APPLICANT)
    resp = client.post(
        '/api/v2/person/pii/reveal-requests/%s/decision' % data['task_id'],
        json={'decision': 'approve'}, headers=AUTH)
    assert resp.status_code == 403
    assert resp.get_json()['error_code'] == 'PII_FOUR_EYES_REQUIRED'
    assert _task(ds, data['task_id'])['status'] == 'waiting_approval'
    assert ds.query('SELECT * FROM pii_reveal_grants') == []


def test_approver_issues_single_use_grant_and_reveal_succeeds(client, ds):
    doc_id, data = _create_request(client, ds)
    resp = _approve(client, data['task_id'])
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()['data']
    assert body['status'] == 'done'
    assert body['grant_token']
    assert body['expires_in'] == 300
    assert _task(ds, data['task_id'])['status'] == 'done'

    grants = ds.query('SELECT * FROM pii_reveal_grants')
    assert len(grants) == 1
    assert str(grants[0]['user_id']) == '7'
    assert grants[0]['used_at'] is None

    _FakeTokenService.user = dict(APPLICANT)
    first = _reveal(client, doc_id, token=body['grant_token'])
    assert first.status_code == 200, first.get_json()
    assert first.get_json()['data']['value'] == 'HC-2026-001'
    assert first.headers['Cache-Control'] == 'no-store'

    second = _reveal(client, doc_id, token=body['grant_token'])
    assert second.status_code == 403
    assert second.get_json()['error_code'] == 'PII_GRANT_USED'

    rows = _audit_rows(ds)
    assert {'result': 'success', 'deny_reason': 'approved'} in rows
    assert rows[-1]['deny_reason'] == 'PII_GRANT_USED'


def test_grant_ttl_comes_from_parameter(client, ds):
    ds.execute(
        'UPDATE control_parameter_defs SET default_value = ? WHERE code = ?',
        ('60', 'pii_reveal_grant_ttl_seconds'))
    ds.commit()
    _doc_id, data = _create_request(client, ds)

    resp = _approve(client, data['task_id'])
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()['data']['expires_in'] == 60


def test_grant_ttl_missing_fails_closed(client, ds):
    ds.execute('DELETE FROM control_parameter_defs WHERE code = ?',
               ('pii_reveal_grant_ttl_seconds',))
    ds.commit()
    _doc_id, data = _create_request(client, ds)

    resp = _approve(client, data['task_id'])
    assert resp.status_code == 503
    assert resp.get_json()['error_code'] == 'PII_POLICY_UNAVAILABLE'
    # 参数不可用不得签发授权，也不得推进任务状态
    assert _task(ds, data['task_id'])['status'] == 'waiting_approval'
    assert ds.query('SELECT * FROM pii_reveal_grants') == []


def test_reject_marks_task_failed_without_grant(client, ds):
    _doc_id, data = _create_request(client, ds)
    _FakeTokenService.user = dict(APPROVER)
    resp = client.post(
        '/api/v2/person/pii/reveal-requests/%s/decision' % data['task_id'],
        json={'decision': 'reject', 'comment': '理由不足'}, headers=AUTH)
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()['data']['status'] == 'failed'
    assert _task(ds, data['task_id'])['status'] == 'failed'
    assert ds.query('SELECT * FROM pii_reveal_grants') == []
    assert _audit_rows(ds)[-1]['deny_reason'] == 'rejected'


def test_expired_grant_is_rejected(client, ds):
    doc_id, data = _create_request(client, ds)
    grant = _approve(client, data['task_id']).get_json()['data']
    past = (datetime.now() - timedelta(minutes=10)).isoformat()
    ds.execute('UPDATE pii_reveal_grants SET expires_at = ?', (past,))

    _FakeTokenService.user = dict(APPLICANT)
    resp = _reveal(client, doc_id, token=grant['grant_token'])
    assert resp.status_code == 403
    assert resp.get_json()['error_code'] == 'PII_GRANT_EXPIRED'
    assert _audit_rows(ds)[-1]['deny_reason'] == 'PII_GRANT_EXPIRED'


def test_grant_bound_to_applicant_only(client, ds):
    doc_id, data = _create_request(client, ds)
    grant = _approve(client, data['task_id']).get_json()['data']

    _FakeTokenService.user = dict(OTHER)
    resp = _reveal(client, doc_id, token=grant['grant_token'])
    assert resp.status_code == 403
    assert resp.get_json()['error_code'] == 'PII_GRANT_FORBIDDEN'
    assert _task(ds, data['task_id'])['status'] == 'done'


def test_grant_bound_to_field(client, ds):
    doc_id, data = _create_request(client, ds)
    grant = _approve(client, data['task_id']).get_json()['data']

    _FakeTokenService.user = dict(APPLICANT)
    resp = _reveal(client, doc_id, field='document_ref',
                   token=grant['grant_token'])
    assert resp.status_code == 403
    assert resp.get_json()['error_code'] == 'PII_GRANT_FORBIDDEN'

    grants = ds.query('SELECT * FROM pii_reveal_grants')
    assert grants[0]['used_at'] is None


def test_reveal_without_grant_still_requires_grant(client, ds):
    doc_id = _insert_document(ds)
    _FakeTokenService.user = dict(APPLICANT)
    resp = _reveal(client, doc_id)
    assert resp.status_code == 403
    assert resp.get_json()['error_code'] == 'PII_GRANT_REQUIRED'


# ─────────────────────────────────────────────────────────────────────────────
# [P2-①] 审批策略接入：候选池 / SLA / fail-closed / 无策略回退
# ─────────────────────────────────────────────────────────────────────────────

def test_policy_match_sets_candidates_sla_and_snapshot(client, ds):
    _insert_policy(ds, [{'approver_ref': 'approver', 'sla_hours': 24}])
    doc_id, data = _create_request(client, ds)
    assert data['created'] is True

    task = _task(ds, data['task_id'])
    assert json.loads(task['executor_candidates']) == ['approver']
    assert task['executor_assignee'] == 'approver'
    assert task['stage_no'] == 1
    assert task['due_at']
    assert json.loads(task['sla'])['target_seconds'] == 24 * 3600

    inputs = json.loads(task['inputs'])
    assert inputs['policy_snapshot']['policy_code'] == 'PII_REVEAL_TEST'
    assert inputs['policy_snapshot']['trigger_action'] == 'pii_reveal'

    config = json.loads(task['executor_config'])
    assert config['action_type'] == 'approve'
    assert config['completion_mode'] == 'any'


def test_policy_candidate_pool_gates_decision(client, ds):
    _insert_policy(ds, [{'approver_ref': 'approver'}])
    doc_id, data = _create_request(client, ds)

    # 持审批权限但不在候选池 → 拒绝
    _FakeTokenService.user = dict(OTHER)
    denied = client.post(
        '/api/v2/person/pii/reveal-requests/%s/decision' % data['task_id'],
        json={'decision': 'approve'}, headers=AUTH)
    assert denied.status_code == 403
    assert denied.get_json()['error_code'] == 'PII_FORBIDDEN'
    assert _task(ds, data['task_id'])['status'] == 'waiting_approval'

    # 候选池内审批人 → 通过并签发 grant
    approved = _approve(client, data['task_id'])
    assert approved.status_code == 200, approved.get_json()
    assert approved.get_json()['data']['grant_token']
    assert _task(ds, data['task_id'])['status'] == 'done'
    outputs = json.loads(_task(ds, data['task_id'])['outputs'])
    assert outputs['policy_snapshot']['policy_code'] == 'PII_REVEAL_TEST'


def test_policy_empty_candidate_pool_fails_closed(client, ds):
    _insert_policy(ds, [{'approver_ref': ''}])
    doc_id = _insert_document(ds)
    resp = client.post('/api/v2/person/pii/reveal-requests',
                       json=_request_body(doc_id), headers=AUTH)
    assert resp.status_code == 409
    assert resp.get_json()['error_code'] == 'PII_NO_APPROVER'
    assert ds.query('SELECT * FROM tasks') == []
    assert _audit_rows(ds)[-1]['deny_reason'] == 'PII_NO_APPROVER'


def test_policy_multi_stage_is_unsupported(client, ds):
    _insert_policy(ds, [
        {'stage_no': 1, 'approver_ref': 'approver'},
        {'stage_no': 2, 'approver_ref': 'approver'},
    ])
    doc_id = _insert_document(ds)
    resp = client.post('/api/v2/person/pii/reveal-requests',
                       json=_request_body(doc_id), headers=AUTH)
    assert resp.status_code == 409
    assert resp.get_json()['error_code'] == 'PII_POLICY_UNSUPPORTED'
    assert ds.query('SELECT * FROM tasks') == []


def test_policy_meeting_mode_is_unsupported(client, ds):
    _insert_policy(ds, [{'approver_ref': 'approver', 'approve_mode': 'all'}])
    doc_id = _insert_document(ds)
    resp = client.post('/api/v2/person/pii/reveal-requests',
                       json=_request_body(doc_id), headers=AUTH)
    assert resp.status_code == 409
    assert resp.get_json()['error_code'] == 'PII_POLICY_UNSUPPORTED'


def test_no_policy_falls_back_to_claim_semantics(client, ds):
    doc_id, data = _create_request(client, ds)
    task = _task(ds, data['task_id'])
    assert json.loads(task['executor_candidates']) == []
    assert task['due_at'] is None
    assert 'policy_snapshot' not in json.loads(task['inputs'])

    # 无策略回退：审批人只受权限码 + 四眼约束
    approved = _approve(client, data['task_id'])
    assert approved.status_code == 200, approved.get_json()
    assert approved.get_json()['data']['grant_token']


def test_same_record_different_fields_create_separate_tasks(client, ds):
    _insert_policy(ds, [{'approver_ref': 'approver'}])
    doc_id = _insert_document(ds)
    first = client.post('/api/v2/person/pii/reveal-requests',
                        json=_request_body(doc_id, 'document_no'),
                        headers=AUTH).get_json()['data']
    second = client.post('/api/v2/person/pii/reveal-requests',
                         json=_request_body(doc_id, 'document_ref'),
                         headers=AUTH).get_json()['data']
    assert first['task_id'] != second['task_id']
    assert len(ds.query('SELECT id FROM tasks')) == 2