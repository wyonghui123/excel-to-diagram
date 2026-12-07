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

    register_table_name('tasks')
    register_table_name('person_documents')

    db_path = tmp_path / 'pii_reveal_request.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(PERM_DDL)
        conn.execute(TASKS_DDL)
        conn.execute(DOCUMENT_DDL)
        conn.commit()
    finally:
        conn.close()
    assert migrate_v464(str(db_path)) is True
    assert migrate_v465(str(db_path)) is True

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