# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件需要构造人员表 DDL 并直查审计表，属接口级集成夹具
"""PII 单次揭示接口测试（子规格 D-PII-05 / §5.2）。

覆盖:
  1. L3 成功揭示：返回明文、禁止缓存头、审计 result=success；
  2. 无解密权限 → 403 PII_FORBIDDEN + 审计 denied；
  3. L4 对象 → 403 PII_GRANT_REQUIRED + 审计 denied；
  4. 用途码非法 / 缺原因 / record_id 非法 → 400；
  5. 记录不存在 → 404，密文损坏 → 500 PII_DECRYPT_FAILED；
  6. 限流：窗口内 60 次后 → 429 PII_RATE_LIMITED；
  7. 未登录 → 401，且不写审计。
"""
import sqlite3

import pytest
from flask import Flask

import meta.services.auth_middleware as auth_mw
from meta.api import pii_reveal_api
from meta.api.pii_reveal_api import pii_reveal_bp
from meta.core import pii_crypto
from meta.core.sql_adapters import SQLiteAdapter

AUTH = {'Authorization': 'Bearer test-token',
        'Content-Type': 'application/json'}

DEFAULT_USER = {'user_id': 7, 'username': 'tester', 'permissions': ['*']}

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
IDENT_DDL = (
    'CREATE TABLE IF NOT EXISTS person_identifications ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT,'
    'tenant_id INTEGER NOT NULL DEFAULT 1,'
    'person_id INTEGER,'
    'id_number_encrypted TEXT,'
    'id_number_hash TEXT,'
    'id_number_last4 TEXT)'
)
# [P2-②] 控制参数最小结构：定义（默认值唯一真源）+ 全局零维取值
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
    user = dict(DEFAULT_USER)

    @classmethod
    def verify_token(cls, token):
        return dict(cls.user)


@pytest.fixture(autouse=True)
def _patch_auth(monkeypatch):
    """替换登录依赖：`login_required` 在调用时才读取这两个模块级名字。"""
    _FakeTokenService.user = dict(DEFAULT_USER)
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist)
    monkeypatch.setenv('APP_ENV', 'test')


@pytest.fixture()
def ds(tmp_path):
    """临时库 + v464/v470 迁移 + 两名人员表。"""
    from meta.migrations.v464__access_audit_log import migrate
    from meta.migrations.v470__pii_policy_parameters import migrate as migrate_v470
    from meta.core.table_name_validator import register_table_name

    register_table_name('person_bank_accounts')
    register_table_name('person_identifications')
    db_path = tmp_path / 'pii_reveal.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(BANK_DDL)
        conn.execute(IDENT_DDL)
        conn.execute(PARAM_DEF_DDL)
        conn.execute(PARAM_VALUE_DDL)
        conn.commit()
    finally:
        conn.close()
    assert migrate(str(db_path)) is True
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


def _encrypt(plain, table, column):
    return pii_crypto.encrypt_field(
        plain, tenant_id=1, table=table, column=column, level='L3')


def _insert_bank(ds, plaintext='6222021234567890'):
    cipher = _encrypt(plaintext, 'person_bank_accounts', 'account_no_encrypted')
    return ds.insert('person_bank_accounts', {
        'tenant_id': 1,
        'person_id': 1,
        'account_no_encrypted': cipher,
        'account_no_last4': plaintext[-4:],
    })


def _body(**overrides):
    payload = {
        'object_type': 'person_bank_account',
        'record_id': 1,
        'field': 'account_no',
        'purpose_code': 'payroll_processing',
        'reason': '2026-12 工资发放账户核对',
    }
    payload.update(overrides)
    return payload


def _audit_rows(ds):
    return ds.execute(
        'SELECT action, object_type, field_name, purpose_code, reason, '
        'result, deny_reason FROM access_audit_logs WHERE tenant_id = 1 '
        'ORDER BY id').fetchall()


class TestRevealSuccess:
    def test_success_returns_plaintext_and_audits(self, ds, client):
        record_id = _insert_bank(ds)
        resp = client.post('/api/v2/person/pii/reveal', json=_body(
            record_id=record_id), headers=AUTH)

        assert resp.status_code == 200
        assert resp.get_json()['data'] == {'value': '6222021234567890',
                                           'expires_in': 0}
        assert resp.headers['Cache-Control'] == 'no-store'
        assert resp.headers['Pragma'] == 'no-cache'

        rows = _audit_rows(ds)
        assert len(rows) == 1
        assert tuple(rows[0]) == (
            'pii_reveal', 'person_bank_account', 'account_no',
            'payroll_processing', '2026-12 工资发放账户核对', 'success', '')

    def test_system_job_allows_empty_reason(self, ds, client):
        record_id = _insert_bank(ds)
        resp = client.post('/api/v2/person/pii/reveal', json=_body(
            record_id=record_id, purpose_code='system_job', reason=''),
            headers=AUTH)
        assert resp.status_code == 200


class TestRevealDenied:
    def test_without_decrypt_permission(self, ds, client):
        _FakeTokenService.user = {'user_id': 7, 'username': 'tester',
                                  'permissions': ['person_bank_account:read']}
        record_id = _insert_bank(ds)
        resp = client.post('/api/v2/person/pii/reveal', json=_body(
            record_id=record_id), headers=AUTH)

        assert resp.status_code == 403
        assert resp.get_json()['error_code'] == 'PII_FORBIDDEN'
        rows = _audit_rows(ds)
        assert len(rows) == 1 and rows[0][5] == 'denied'
        assert rows[0][6] == 'PII_FORBIDDEN'

    def test_l4_requires_grant(self, ds, client):
        resp = client.post('/api/v2/person/pii/reveal', json=_body(
            object_type='person_document', field='document_no'), headers=AUTH)

        assert resp.status_code == 403
        assert resp.get_json()['error_code'] == 'PII_GRANT_REQUIRED'
        assert _audit_rows(ds)[0][5] == 'denied'

    def test_record_not_found(self, ds, client):
        resp = client.post('/api/v2/person/pii/reveal', json=_body(
            record_id=999), headers=AUTH)

        assert resp.status_code == 404
        assert resp.get_json()['error_code'] == 'not_found'
        assert _audit_rows(ds)[0][5] == 'denied'

    def test_corrupted_ciphertext_fails_closed(self, ds, client):
        record_id = ds.insert('person_bank_accounts', {
            'tenant_id': 1,
            'person_id': 1,
            'account_no_encrypted': '6222021234567890',  # 疑似存量明文
        })
        resp = client.post('/api/v2/person/pii/reveal', json=_body(
            record_id=record_id), headers=AUTH)

        assert resp.status_code == 500
        assert resp.get_json()['error_code'] == 'PII_DECRYPT_FAILED'
        assert _audit_rows(ds)[0][6] == 'PII_DECRYPT_FAILED'

    def test_rate_limited_after_60_attempts(self, ds, client):
        from datetime import datetime
        for _ in range(60):
            ds.insert('access_audit_logs', {
                'tenant_id': 1, 'user_id': 7, 'user_name': 'tester',
                'action': 'pii_reveal', 'object_type': 'person_bank_account',
                'object_id': 1, 'field_name': 'account_no',
                'purpose_code': 'payroll_processing', 'reason': 'seed',
                'result': 'denied', 'created_at': datetime.now().isoformat(),
            })
        resp = client.post('/api/v2/person/pii/reveal', json=_body(),
                           headers=AUTH)
        assert resp.status_code == 429
        assert resp.get_json()['error_code'] == 'PII_RATE_LIMITED'


class TestRevealPolicyParameters:
    """[P2-②] 限流阈值来自控制参数：改值生效、缺失 503、非法值回退默认。"""

    CODE = 'pii_reveal_rate_limit_per_hour'

    def _set_default(self, ds, value):
        ds.execute(
            'UPDATE control_parameter_defs SET default_value = ? WHERE code = ?',
            (value, self.CODE))
        ds.commit()

    def test_limit_comes_from_parameter(self, ds, client):
        self._set_default(ds, '1')
        record_id = _insert_bank(ds)
        first = client.post('/api/v2/person/pii/reveal',
                            json=_body(record_id=record_id), headers=AUTH)
        assert first.status_code == 200

        second = client.post('/api/v2/person/pii/reveal',
                             json=_body(record_id=record_id), headers=AUTH)
        assert second.status_code == 429
        assert second.get_json()['error_code'] == 'PII_RATE_LIMITED'

    def test_missing_definition_fails_closed(self, ds, client):
        ds.execute('DELETE FROM control_parameter_defs WHERE code = ?',
                   (self.CODE,))
        ds.commit()
        record_id = _insert_bank(ds)
        resp = client.post('/api/v2/person/pii/reveal',
                           json=_body(record_id=record_id), headers=AUTH)

        assert resp.status_code == 503
        assert resp.get_json()['error_code'] == 'PII_POLICY_UNAVAILABLE'
        assert _audit_rows(ds) == []

    @pytest.mark.parametrize('bad_value', ['0', '-5', '601'])
    def test_invalid_value_falls_back_to_definition_default(self, ds, client,
                                                            bad_value):
        row = ds.execute(
            'SELECT id FROM control_parameter_defs WHERE code = ?',
            (self.CODE,)).fetchone()
        ds.insert('control_parameter_values', {
            'control_parameter_id': row[0],
            'value': bad_value,
            'status': 'active',
            'specificity_rank': 0,
        })
        record_id = _insert_bank(ds)
        resp = client.post('/api/v2/person/pii/reveal',
                           json=_body(record_id=record_id), headers=AUTH)

        # 定义默认值仍为 60 → 回退后正常放行（未变成 503 / 429）
        assert resp.status_code == 200


class TestRevealValidation:
    @pytest.mark.parametrize('payload, code', [
        (_body(record_id=0), 'PII_FIELD_INVALID'),
        (_body(object_type='no_such_object'), 'PII_FIELD_INVALID'),
        (_body(field='no_such_field'), 'PII_FIELD_INVALID'),
        (_body(purpose_code='not_a_purpose'), 'PII_PURPOSE_INVALID'),
        (_body(reason=''), 'PII_REASON_REQUIRED'),
    ])
    def test_bad_request(self, ds, client, payload, code):
        resp = client.post('/api/v2/person/pii/reveal', json=payload,
                           headers=AUTH)
        assert resp.status_code == 400
        assert resp.get_json()['error_code'] == code
        assert _audit_rows(ds) == []

    def test_unauthenticated_is_rejected(self, ds, client):
        resp = client.post('/api/v2/person/pii/reveal', json=_body())
        assert resp.status_code == 401
        assert _audit_rows(ds) == []