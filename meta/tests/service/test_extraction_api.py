# -*- coding: utf-8 -*-
"""抽取 API（M2 T2-3 / T2-4）：路由 + 权限 + 最小业务写。"""

import sqlite3

import pytest
from flask import Flask

from meta.api.extraction_api import extraction_bp
from meta.core.datasource import get_data_source
from meta.migrations import v269__platform_attachment as v269
from meta.migrations import v430__document_extraction as v430
from meta.services import attachment_service
from meta.services.document_extraction import constants as C
from meta.services.document_extraction import queue
from meta.services.token_blacklist_service import token_blacklist_service
from meta.services.token_service import TokenService

ENUM_DDL = (
    'CREATE TABLE IF NOT EXISTS enum_types ('
    'id VARCHAR(200) PRIMARY KEY, name VARCHAR(200) NOT NULL, '
    "category VARCHAR(200) NOT NULL CHECK (category IN ('system', 'business')), "
    'mutability VARCHAR(200) NOT NULL, description TEXT, created_at DATETIME);'
    'CREATE TABLE IF NOT EXISTS enum_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id VARCHAR(200) NOT NULL, '
    'code VARCHAR(200) NOT NULL, name VARCHAR(200) NOT NULL, '
    'sort_order INTEGER DEFAULT 0, is_system INTEGER DEFAULT 0, '
    'is_active INTEGER DEFAULT 1, created_at DATETIME);'
)

AUTH = {'Authorization': 'Bearer test-token'}


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / 'extraction_api.db'
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(ENUM_DDL)
        conn.commit()
    finally:
        conn.close()
    assert v269.migrate(path) is True
    assert v430.migrate(path) is True

    ds = get_data_source('sqlite', database=str(path))
    attachment_service.init_attachment_service(ds)

    current = {'user': {'user_id': 1, 'username': 'tester'}}
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: dict(current['user'])))
    monkeypatch.setattr(token_blacklist_service, 'is_blacklisted',
                        lambda token: False)

    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(extraction_bp)
    return app, ds, current


def _attach(ds, *, uploaded_by='tester', sha='b' * 64, category='invoice_image'):
    return ds.insert('attachments', {
        'original_file_name': 'invoice.xml',
        'mime_type': 'application/xml',
        'size_bytes': 10,
        'sha256': sha,
        'storage_key': '',
        'category': category,
        'status': 'active',
        'uploaded_by': uploaded_by,
        'uploaded_at': '2026-12-02 00:00:00',
    })


def test_enqueue_202_then_200(env):
    app, ds, _ = env
    attachment_id = _attach(ds)
    client = app.test_client()

    first = client.post('/api/v1/attachments/%d/extractions' % attachment_id,
                        headers=AUTH, json={})
    assert first.status_code == 202
    data = first.get_json()['data']
    assert data['created'] is True
    assert data['status'] == C.STATUS_QUEUED
    assert data['extraction_id'] == data['id']

    second = client.post('/api/v1/attachments/%d/extractions' % attachment_id,
                         headers=AUTH, json={})
    assert second.status_code == 200
    assert second.get_json()['data']['id'] == data['id']


def test_enqueue_rejects_non_invoice(env):
    app, ds, _ = env
    attachment_id = _attach(ds, category='other')
    resp = app.test_client().post(
        '/api/v1/attachments/%d/extractions' % attachment_id,
        headers=AUTH, json={})
    assert resp.status_code == 400
    assert resp.get_json()['code'] == 'extraction_not_eligible'


def test_list_detail_cancel(env):
    app, ds, _ = env
    attachment_id = _attach(ds)
    client = app.test_client()
    extraction_id = client.post(
        '/api/v1/attachments/%d/extractions' % attachment_id,
        headers=AUTH, json={}).get_json()['data']['id']

    listed = client.get(
        '/api/v1/attachments/%d/extractions' % attachment_id, headers=AUTH)
    assert listed.status_code == 200
    assert len(listed.get_json()['data']['items']) == 1

    detail = client.get('/api/v1/extractions/%d' % extraction_id, headers=AUTH)
    body = detail.get_json()['data']
    assert body['precheck'] is None
    assert body['extraction']['id'] == extraction_id

    cancelled = client.post('/api/v1/extractions/%d/cancel' % extraction_id,
                            headers=AUTH, json={})
    assert cancelled.status_code == 200
    assert cancelled.get_json()['data']['status'] == C.STATUS_CANCELLED


def test_fields_and_patch(env):
    app, ds, _ = env
    attachment_id = _attach(ds)
    client = app.test_client()
    extraction_id = client.post(
        '/api/v1/attachments/%d/extractions' % attachment_id,
        headers=AUTH, json={}).get_json()['data']['id']

    row = queue.claim_next(ds)
    queue.finish_success(ds, row, {
        'channel': C.CHANNEL_XML,
        'fields': [{'key': 'invoice_number', 'line_no': 0,
                    'value': '123', 'value_type': C.VALUE_TYPE_STRING,
                    'confidence': 1.0}],
    })

    fields = client.get('/api/v1/extractions/%d/fields' % extraction_id,
                        headers=AUTH).get_json()['data']['items']
    assert len(fields) == 1

    patched = client.patch(
        '/api/v1/extractions/%d/fields/%d' % (extraction_id, fields[0]['id']),
        headers=AUTH, json={'field_value': '456'})
    assert patched.status_code == 200
    assert patched.get_json()['data']['field_value'] == '456'
    assert patched.get_json()['data']['corrected_by'] == 'tester'


def test_verification_and_import(env):
    app, ds, _ = env
    attachment_id = _attach(ds)
    client = app.test_client()
    extraction_id = client.post(
        '/api/v1/attachments/%d/extractions' % attachment_id,
        headers=AUTH, json={}).get_json()['data']['id']

    verified = client.post('/api/v1/extractions/%d/verification' % extraction_id,
                           headers=AUTH,
                           json={'verify_status': C.VERIFY_VERIFIED})
    assert verified.status_code == 200
    assert verified.get_json()['data']['verify_status'] == C.VERIFY_VERIFIED

    imported = client.post('/api/v1/extractions/verification/import', headers=AUTH,
                           json={'rows': [{'extraction_id': extraction_id,
                                           'verify_status': C.VERIFY_VERIFIED},
                                          {'extraction_id': 99999}]})
    body = imported.get_json()['data']
    assert body['succeeded'] == 1
    assert body['failed'] == 1
    assert body['items'][1]['code'] == 'extraction_not_found'


def test_forbidden_does_not_write(env):
    app, ds, current = env
    attachment_id = _attach(ds, uploaded_by='tester')
    client = app.test_client()

    ok_resp = client.post('/api/v1/attachments/%d/extractions' % attachment_id,
                          headers=AUTH, json={})
    assert ok_resp.status_code == 202

    current['user'] = {'user_id': 2, 'username': 'other'}
    denied = client.post('/api/v1/attachments/%d/extractions' % attachment_id,
                         headers=AUTH, json={})
    assert denied.status_code == 403
    assert len(queue.list_for_attachment(ds, attachment_id, 1)) == 1


def test_draft_stub_requires_verification(env):
    app, ds, _ = env
    attachment_id = _attach(ds)
    client = app.test_client()
    extraction_id = client.post(
        '/api/v1/attachments/%d/extractions' % attachment_id,
        headers=AUTH, json={}).get_json()['data']['id']

    resp = client.post('/api/v1/extractions/%d/draft' % extraction_id,
                       headers=AUTH, json={})
    assert resp.status_code == 409
    assert resp.get_json()['code'] == C.ERROR_NOT_READY


def test_deleted_attachment_extractions_are_inaccessible(env):
    """FR-DE-012：附件删除后，其抽取记录不可再通过 API 访问。"""
    app, ds, _ = env
    attachment_id = _attach(ds, uploaded_by='tester')
    client = app.test_client()
    created = client.post('/api/v1/attachments/%d/extractions' % attachment_id,
                          headers=AUTH, json={})
    assert created.status_code == 202
    extraction_id = created.get_json()['data']['id']

    ds.update('attachments', attachment_id, {'status': 'deleted'})

    listed = client.get('/api/v1/attachments/%d/extractions' % attachment_id,
                        headers=AUTH)
    assert listed.status_code == 404
    detail = client.get('/api/v1/extractions/%d' % extraction_id, headers=AUTH)
    assert detail.status_code == 404