# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具 DDL 保留 SQLite 建表语法，兼容连接在 PG 模式自动翻译
# ALLOW_RAW_SQL: 本文件需要构造人员/任务表 DDL 并直查令牌与审计表，属接口级集成夹具
"""L3 PII 导出闸门接口测试（子规格 D-PII-09 / §8）。

覆盖:
  1. v467 迁移播种 ``person_pii:export``；
  2. L4 字段硬阻断（403）且写 denied 审计；
  3. 无导出权限 / 用途码 / 原因 / 格式 / 字段 / 过滤条件校验；
  4. L3 申请 → 四眼审批 → 24h 一次性下载；
  5. 水印首行（user_id/user/exported_at/purpose_code/request_id/expires_at）；
  6. 审计 action=export 含行数与 SHA-256；二次下载 409、过期 410、他人 403；
  7. xlsx 元数据 sheet、租户隔离、驳回不签发令牌。
"""
import io

import pytest
from flask import Flask

import meta.services.auth_middleware as auth_mw
from meta.api import pii_export_api
from meta.api.pii_export_api import pii_export_bp
from meta.core import pii_crypto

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
BANK_DDL = (
    'CREATE TABLE IF NOT EXISTS person_bank_accounts ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT,'
    'tenant_id INTEGER NOT NULL DEFAULT 1,'
    'person_id INTEGER,'
    'account_no_encrypted TEXT,'
    'account_no_hash TEXT,'
    'account_no_last4 TEXT,'
    'iban TEXT,'
    'iban_last4 TEXT)'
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
    """替换登录依赖：`login_required` 在调用时才读取这两个模块级名字。"""
    _FakeTokenService.user = dict(APPLICANT)
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist)
    monkeypatch.setenv('APP_ENV', 'test')


@pytest.fixture(autouse=True)
def _p2_relax_tenant_guard(monkeypatch):
    # 夹具表未必含 tenant_id，PG 模式放开严格租户守卫并注入默认租户上下文
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def ds(tmp_path):
    """临时库 + v464/v467 迁移 + 人员表（兼容连接，双后端）。"""
    from meta.core.models import registry
    from meta.core.table_name_validator import register_table_name
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
    from meta.tests import test_db_support as _tds
    from meta.migrations.v464__access_audit_log import migrate_conn as migrate_v464
    from meta.migrations.v467__pii_export_gate import migrate_conn as migrate_v467

    if registry.get('person_bank_account') is None:
        register_from_directory(get_yaml_schema_dir())

    register_table_name('tasks')
    register_table_name('person_bank_accounts')
    register_table_name('person_documents')

    conn = _tds.new_compat_conn('pii_export.db', tmp_path=tmp_path)
    for ddl in (PERM_DDL, TASKS_DDL, BANK_DDL, DOCUMENT_DDL):
        conn.execute(ddl)
    conn.commit()
    assert migrate_v464(conn) is True
    assert migrate_v467(conn) is True
    yield _tds.CompatSchemaDS(conn)
    conn.close()


@pytest.fixture()
def client(ds):
    app = Flask(__name__)
    app.config['TESTING'] = True
    pii_export_api.init_pii_export_api(ds)
    app.register_blueprint(pii_export_bp)
    return app.test_client()


PLAINTEXT = '6222021234567890'


def _insert_bank(ds, plaintext=PLAINTEXT):
    cipher = pii_crypto.encrypt_field(
        plaintext, tenant_id=1, table='person_bank_accounts',
        column='account_no_encrypted', level='L3')
    return ds.insert('person_bank_accounts', {
        'tenant_id': 1,
        'person_id': 1,
        'account_no_encrypted': cipher,
        'account_no_last4': plaintext[-4:],
    })


def _export_body(**overrides):
    payload = {
        'object_type': 'person_bank_account',
        'columns': ['account_no_encrypted'],
        'filters': {'person_id': 1},
        'format': 'csv',
        'purpose_code': 'payroll_processing',
        'reason': '2026-12 工资发放账户核对',
    }
    payload.update(overrides)
    return payload


def _create_request(client, **overrides):
    return client.post('/api/v2/person/pii/export',
                       json=_export_body(**overrides), headers=AUTH)


def _decide(client, task_id, decision='approve', comment='同意'):
    return client.post(
        '/api/v2/person/pii/export-requests/%s/decision' % task_id,
        json={'decision': decision, 'comment': comment}, headers=AUTH)


def _apply_and_approve(ds, client, **overrides):
    """走完申请 + 审批，返回 (task_id, download_token)。"""
    _insert_bank(ds)
    resp = _create_request(client, **overrides)
    assert resp.status_code == 200, resp.get_json()
    task_id = resp.get_json()['data']['task_id']

    _FakeTokenService.user = dict(APPROVER)
    resp = _decide(client, task_id)
    assert resp.status_code == 200, resp.get_json()
    token = resp.get_json()['data']['download_token']
    _FakeTokenService.user = dict(APPLICANT)
    return task_id, token


def _audit_rows(ds):
    return ds.execute(
        'SELECT action, object_type, field_name, purpose_code, reason, '
        'result, deny_reason, request_id FROM access_audit_logs '
        'WHERE tenant_id = 1 ORDER BY id').fetchall()


class TestMigrationAndBlocking:
    def test_v467_seeds_export_permission(self, ds):
        rows = ds.execute(
            'SELECT code FROM permissions WHERE code = ?',
            ('person_pii:export',)).fetchall()
        assert len(rows) == 1

    def test_l4_object_is_hard_blocked(self, ds, client):
        resp = _create_request(
            client, object_type='person_document',
            columns=['document_no'], filters={})
        assert resp.status_code == 403
        assert resp.get_json()['error_code'] == 'PII_EXPORT_L4_FORBIDDEN'

        rows = _audit_rows(ds)
        assert len(rows) == 1
        assert rows[0][0] == 'export' and rows[0][5] == 'denied'
        assert rows[0][6] == 'PII_EXPORT_L4_FORBIDDEN'
        assert ds.execute('SELECT COUNT(*) FROM tasks').fetchone()[0] == 0

    def test_without_export_permission(self, ds, client):
        _FakeTokenService.user = {'user_id': 7, 'username': 'tester',
                                  'permissions': ['person_bank_account:read']}
        resp = _create_request(client)
        assert resp.status_code == 403
        assert resp.get_json()['error_code'] == 'PII_EXPORT_FORBIDDEN'
        assert _audit_rows(ds)[0][6] == 'PII_EXPORT_FORBIDDEN'


class TestRequestValidation:
    def test_invalid_purpose_code(self, ds, client):
        resp = _create_request(client, purpose_code='whatever')
        assert resp.status_code == 400
        assert resp.get_json()['error_code'] == 'PII_PURPOSE_INVALID'

    def test_missing_reason(self, ds, client):
        resp = _create_request(client, reason='')
        assert resp.status_code == 400
        assert resp.get_json()['error_code'] == 'PII_REASON_REQUIRED'

    def test_unsupported_format(self, ds, client):
        resp = _create_request(client, format='pdf')
        assert resp.status_code == 400
        assert resp.get_json()['error_code'] == 'PII_EXPORT_FORMAT_INVALID'

    def test_unknown_column(self, ds, client):
        resp = _create_request(client, columns=['not_a_field'])
        assert resp.status_code == 400
        assert resp.get_json()['error_code'] == 'PII_EXPORT_FIELD_INVALID'

    def test_non_pii_column(self, ds, client):
        resp = _create_request(client, columns=['person_id'])
        assert resp.status_code == 400
        assert resp.get_json()['error_code'] == 'PII_EXPORT_NO_FIELDS'

    def test_unknown_filter_column(self, ds, client):
        resp = _create_request(client, filters={'bogus': 1})
        assert resp.status_code == 400
        assert resp.get_json()['error_code'] == 'PII_EXPORT_FIELD_INVALID'

    def test_request_creates_waiting_task_and_is_idempotent(self, ds, client):
        first = _create_request(client)
        assert first.status_code == 200
        data = first.get_json()['data']
        assert data['status'] == 'waiting_approval' and data['created'] is True
        assert data['level'] == 'L3'

        second = _create_request(client)
        assert second.get_json()['data']['task_id'] == data['task_id']
        assert second.get_json()['data']['created'] is False

        rows = ds.execute(
            'SELECT status, doc_ref_type, created_by FROM tasks').fetchall()
        assert len(rows) == 1
        assert tuple(rows[0]) == ('waiting_approval',
                                  'person_pii_export_request', '7')
        assert _audit_rows(ds)[0][6] == 'requested'


class TestDecision:
    def test_applicant_cannot_approve_own_request(self, ds, client):
        resp = _create_request(client)
        task_id = resp.get_json()['data']['task_id']
        resp = _decide(client, task_id)
        assert resp.status_code == 403
        assert resp.get_json()['error_code'] == 'PII_EXPORT_FOUR_EYES_REQUIRED'
        assert ds.execute(
            'SELECT COUNT(*) FROM pii_export_tokens').fetchone()[0] == 0

    def test_reject_marks_failed_without_token(self, ds, client):
        resp = _create_request(client)
        task_id = resp.get_json()['data']['task_id']
        _FakeTokenService.user = dict(APPROVER)
        resp = _decide(client, task_id, decision='reject', comment='材料不足')
        assert resp.status_code == 200
        assert resp.get_json()['data']['status'] == 'failed'
        assert ds.execute(
            'SELECT COUNT(*) FROM pii_export_tokens').fetchone()[0] == 0
        row = ds.execute(
            "SELECT result, deny_reason FROM access_audit_logs "
            "WHERE action = 'export' AND deny_reason = 'rejected'").fetchone()
        assert tuple(row) == ('denied', 'rejected')

    def test_approve_issues_24h_token(self, ds, client):
        resp = _create_request(client)
        task_id = resp.get_json()['data']['task_id']
        _FakeTokenService.user = dict(APPROVER)
        resp = _decide(client, task_id)
        assert resp.status_code == 200
        data = resp.get_json()['data']
        assert data['status'] == 'done'
        assert data['expires_in'] == 86400
        assert resp.headers['Cache-Control'] == 'no-store'
        assert len(data['download_token']) > 30


class TestDownload:
    def test_download_once_with_watermark_and_audit(self, ds, client):
        task_id, token = _apply_and_approve(ds, client)
        resp = client.get('/api/v2/person/pii/export/%s' % token, headers=AUTH)

        assert resp.status_code == 200
        assert resp.headers['Content-Type'].startswith('text/csv')
        assert 'attachment' in resp.headers['Content-Disposition']
        assert resp.headers['Cache-Control'] == 'no-store'

        text = resp.data.decode('utf-8-sig')
        lines = text.splitlines()
        assert lines[0].startswith('# 导出水印')
        assert 'user_id=7' in lines[0]
        assert 'user=applicant' in lines[0]
        assert 'exported_at=' in lines[0]
        assert 'purpose_code=payroll_processing' in lines[0]
        assert 'request_id=%s' % token in lines[0]
        assert 'expires_at=' in lines[0]
        assert lines[1] == 'id,account_no_encrypted'
        assert PLAINTEXT in lines[2]

        digest = pii_crypto.sha256_hex(resp.data)
        row = ds.execute(
            "SELECT object_type, field_name, purpose_code, reason, result, "
            "deny_reason, request_id FROM access_audit_logs "
            "WHERE action = 'export' AND deny_reason = 'exported'").fetchone()
        assert row is not None
        assert row[0] == 'person_bank_account'
        assert row[1] == 'id,account_no_encrypted'
        assert row[2] == 'payroll_processing'
        assert 'rows=1;' in row[3] and ('sha256=%s' % digest) in row[3]
        assert row[4] == 'success'
        assert row[6] == token

        second = client.get('/api/v2/person/pii/export/%s' % token,
                            headers=AUTH)
        assert second.status_code == 409
        assert second.get_json()['error_code'] == 'PII_EXPORT_TOKEN_USED'

    def test_expired_token_returns_410(self, ds, client):
        from meta.core.pii_export_token import issue_export_token

        issued = issue_export_token(
            ds, tenant_id=1, user_id=7, user_name='applicant',
            object_type='person_bank_account',
            payload={'object_type': 'person_bank_account',
                     'columns': ['account_no_encrypted']},
            purpose_code='payroll_processing', ttl_seconds=-60)

        resp = client.get('/api/v2/person/pii/export/%s' % issued['token'],
                          headers=AUTH)
        assert resp.status_code == 410
        assert resp.get_json()['error_code'] == 'PII_EXPORT_TOKEN_EXPIRED'

    def test_token_bound_to_applicant(self, ds, client):
        _task_id, token = _apply_and_approve(ds, client)
        _FakeTokenService.user = dict(OTHER)
        resp = client.get('/api/v2/person/pii/export/%s' % token, headers=AUTH)
        assert resp.status_code == 403
        assert resp.get_json()['error_code'] == 'PII_EXPORT_TOKEN_FORBIDDEN'

    def test_tenant_isolation(self, ds, client):
        from meta.core.pii_export_token import issue_export_token

        issued = issue_export_token(
            ds, tenant_id=2, user_id=7, user_name='applicant',
            object_type='person_bank_account',
            payload={'object_type': 'person_bank_account',
                     'columns': ['account_no_encrypted']},
            purpose_code='payroll_processing')

        resp = client.get('/api/v2/person/pii/export/%s' % issued['token'],
                          headers=AUTH)
        assert resp.status_code == 403
        # load_export_token 带租户守卫：跨租户令牌对当前租户不可见 → REQUIRED（同样 403 拒绝）
        assert resp.get_json()['error_code'] in (
            'PII_EXPORT_TOKEN_FORBIDDEN', 'PII_EXPORT_TOKEN_REQUIRED')

    def test_xlsx_contains_metadata_sheet(self, ds, client):
        from openpyxl import load_workbook

        _task_id, token = _apply_and_approve(ds, client, format='xlsx')
        resp = client.get('/api/v2/person/pii/export/%s' % token, headers=AUTH)
        assert resp.status_code == 200
        assert resp.headers['Content-Disposition'].endswith('.xlsx"')

        workbook = load_workbook(io.BytesIO(resp.data))
        assert workbook.sheetnames == ['导出数据', '元数据']
        data_sheet = workbook['导出数据']
        assert str(data_sheet.cell(row=1, column=1).value).startswith('# 导出水印')
        assert data_sheet.cell(row=2, column=1).value == 'id'
        assert data_sheet.cell(row=3, column=2).value == PLAINTEXT

        meta = {row[0].value: row[1].value for row in workbook['元数据'].iter_rows()}
        assert meta['request_id'] == token
        assert meta['purpose_code'] == 'payroll_processing'
        assert meta['row_count'] == 1