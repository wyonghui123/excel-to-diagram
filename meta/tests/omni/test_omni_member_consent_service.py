# ALLOW_RAW_SQL: O4-T4 同意服务测试需直建 parties/person_profiles/tasks 扩展表并直查审计与同意表
# -*- coding: utf-8 -*-
"""O4-T4 会员同意服务测试：授权/撤回 / 历史审计 / 触达与平台同步门禁。"""
from __future__ import annotations

import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v593__omni_member_metadata as v593  # noqa: E402
from meta.services.member_account_service import MemberAccountService  # noqa: E402
from meta.services.member_consent_service import MemberConsentService  # noqa: E402
from meta.services.omni_common import OmniError  # noqa: E402
from meta.tests.omni.omni_fixtures import build_omni_conn  # noqa: E402


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

MEMBER_EXT_DDL = """
CREATE TABLE IF NOT EXISTS parties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(200) NOT NULL,
    party_type VARCHAR(30) NOT NULL DEFAULT 'person',
    source VARCHAR(50),
    org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS person_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id INTEGER NOT NULL,
    mobile VARCHAR(50),
    email VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    created_at VARCHAR(30),
    created_by VARCHAR(50),
    updated_by VARCHAR(50)
);
CREATE TABLE IF NOT EXISTS tasks (
    id VARCHAR(128) PRIMARY KEY,
    code VARCHAR(128),
    title VARCHAR(200),
    description TEXT,
    type VARCHAR(50),
    status VARCHAR(30),
    priority VARCHAR(20),
    executor_type VARCHAR(30),
    task_kind VARCHAR(50),
    inputs TEXT,
    created_at VARCHAR(30)
);
"""


@pytest.fixture
def env():
    conn, ds = build_omni_conn(shared_profile=False)
    conn.executescript(MEMBER_EXT_DDL)
    v593.migrate_conn(conn)
    conn.row_factory = sqlite3.Row
    accounts = MemberAccountService(ds)
    consents = MemberConsentService(ds)
    return conn, ds, accounts, consents


def _member(accounts, phone, name='同意会员'):
    return accounts.register({'phone': phone, 'name': name}, actor='tester')


def _consent_row(conn, consent_id):
    return conn.execute(
        'SELECT * FROM member_consents WHERE id = ?', (consent_id,)).fetchone()


def _audit_rows(conn, action=None):
    if action:
        return conn.execute(
            'SELECT * FROM audit_logs WHERE object_type = ? AND action = ? '
            'ORDER BY id', ('member_consent', action)).fetchall()
    return conn.execute(
        'SELECT * FROM audit_logs WHERE object_type = ? ORDER BY id',
        ('member_consent',)).fetchall()


def test_record_consent_upsert_audit_and_revoke(env):
    conn, _ds, accounts, consents = env
    member = _member(accounts, '13800138101')
    mid = member['id']

    granted = consents.record_consent({
        'member_id': mid, 'consent_type': 'privacy_policy',
        'channel': 'global', 'policy_version': 'v1.0',
        'evidence_ref': 'checkout:1',
    }, actor='tester')
    assert granted['success'] is True
    assert granted['status'] == 'granted'
    assert granted['idempotent'] is False
    consent_id = granted['id']
    assert _consent_row(conn, consent_id)['status'] == 'granted'

    # 重复提交完全一致 → 幂等，不重复写审计
    repeat = consents.record_consent({
        'member_id': mid, 'consent_type': 'privacy_policy',
        'channel': 'global', 'policy_version': 'v1.0',
        'evidence_ref': 'checkout:1',
    }, actor='tester')
    assert repeat['idempotent'] is True
    assert len(_audit_rows(conn, 'omni.member.consent_granted')) == 1

    # 版本升级 → 更新当前态并追加审计历史
    updated = consents.record_consent({
        'member_id': mid, 'consent_type': 'privacy_policy',
        'channel': 'global', 'policy_version': 'v2.0',
        'evidence_ref': 'checkout:2',
    }, actor='tester')
    assert updated['id'] == consent_id
    assert updated['policy_version'] == 'v2.0'
    assert len(_audit_rows(conn, 'omni.member.consent_granted')) == 2

    # 撤回 → status=revoked + revoked_at + 审计
    revoked = consents.record_consent({
        'member_id': mid, 'consent_type': 'privacy_policy',
        'channel': 'global', 'status': 'revoked',
        'policy_version': 'v2.0',
    }, actor='tester')
    assert revoked['status'] == 'revoked'
    assert revoked['revoked_at']
    assert _consent_row(conn, consent_id)['status'] == 'revoked'
    revoked_audits = _audit_rows(conn, 'omni.member.consent_revoked')
    assert len(revoked_audits) == 1

    listed = consents.list_consents(mid)
    assert listed['member_id'] == mid
    assert len(listed['consents']) == 1
    assert listed['consents'][0]['status'] == 'revoked'


def test_marketing_gate_fallback_and_exact_channel_precedence(env):
    conn, _ds, accounts, consents = env
    member = _member(accounts, '13800138102')
    mid = member['id']

    with pytest.raises(OmniError) as exc:
        consents.ensure_marketing_allowed(mid, 'marketing_sms', channel='pos')
    assert exc.value.code == 'MEMBER_CONSENT_REQUIRED'
    assert exc.value.http_status == 403
    denied = conn.execute(
        "SELECT * FROM audit_logs WHERE object_type = 'member_consent' "
        "AND action = 'omni.member.consent_denied'").fetchall()
    assert len(denied) >= 1
    assert denied[0]['log_level'] == 'WARNING'

    consents.record_consent({
        'member_id': mid, 'consent_type': 'marketing_sms',
        'channel': 'global', 'policy_version': 'v1.0',
    }, actor='tester')
    # 无 pos 精确行 → 回落 global
    assert consents.ensure_marketing_allowed(
        mid, 'marketing_sms', channel='pos') is True

    # pos 精确撤回 → 覆盖 global，门禁拒绝
    consents.record_consent({
        'member_id': mid, 'consent_type': 'marketing_sms',
        'channel': 'pos', 'policy_version': 'v1.0', 'status': 'revoked',
    }, actor='tester')
    assert consents.is_granted(mid, 'marketing_sms', channel='pos') is False
    assert consents.is_granted(mid, 'marketing_sms', channel='web') is True
    with pytest.raises(OmniError) as exc2:
        consents.ensure_marketing_allowed(mid, 'marketing_sms', channel='pos')
    assert exc2.value.code == 'MEMBER_CONSENT_REQUIRED'

    # 非营销类型不得走营销门禁
    with pytest.raises(OmniError) as exc3:
        consents.ensure_marketing_allowed(mid, 'privacy_policy')
    assert exc3.value.code == 'MEMBER_CONSENT_TYPE_INVALID'


def test_platform_sharing_revoke_stops_sync_and_guards(env):
    conn, _ds, accounts, consents = env
    member = _member(accounts, '13800138103')
    mid = member['id']

    with pytest.raises(OmniError) as exc:
        consents.ensure_platform_sync_allowed(mid, channel='taobao')
    assert exc.value.code == 'MEMBER_CONSENT_REQUIRED'

    consents.record_consent({
        'member_id': mid, 'consent_type': 'platform_data_sharing',
        'channel': 'global', 'policy_version': 'v1.0',
    }, actor='tester')
    assert consents.ensure_platform_sync_allowed(
        mid, channel='taobao') is True

    revoked = consents.revoke_consent(
        mid, 'platform_data_sharing', channel='global',
        reason='用户撤回平台共享', actor='tester')
    assert revoked['platform_sync_stopped'] is True
    task = conn.execute(
        "SELECT * FROM tasks WHERE id = ?",
        ('member_platform_sync_stop:%s:global' % mid,)).fetchone()
    assert task is not None
    assert task['task_kind'] == 'member_platform_sync_stop'

    with pytest.raises(OmniError) as exc2:
        consents.ensure_platform_sync_allowed(mid, channel='taobao')
    assert exc2.value.code == 'MEMBER_CONSENT_REQUIRED'


def test_consent_validation_and_member_status(env):
    _conn, _ds, accounts, consents = env
    member = _member(accounts, '13800138104')
    mid = member['id']

    with pytest.raises(OmniError) as exc:
        consents.record_consent({
            'member_id': mid, 'consent_type': 'bogus',
            'policy_version': 'v1.0'})
    assert exc.value.code == 'MEMBER_CONSENT_TYPE_INVALID'

    with pytest.raises(OmniError) as exc2:
        consents.record_consent({
            'member_id': mid, 'consent_type': 'privacy_policy'})
    assert exc2.value.code == 'MEMBER_CONSENT_POLICY_VERSION_REQUIRED'

    with pytest.raises(OmniError) as exc3:
        consents.record_consent({
            'member_id': 999999, 'consent_type': 'privacy_policy',
            'policy_version': 'v1.0'})
    assert exc3.value.code == 'MEMBER_ACCOUNT_NOT_FOUND'
    assert exc3.value.http_status == 404

    with pytest.raises(OmniError) as exc4:
        consents.revoke_consent(mid, 'privacy_policy')
    assert exc4.value.code == 'MEMBER_CONSENT_NOT_FOUND'
    assert exc4.value.http_status == 404

    accounts.change_status(mid, 'frozen', '风控', actor='tester')
    with pytest.raises(OmniError) as exc5:
        consents.record_consent({
            'member_id': mid, 'consent_type': 'privacy_policy',
            'policy_version': 'v1.0'})
    assert exc5.value.code == 'MEMBER_ACCOUNT_NOT_ACTIVE'
    assert exc5.value.http_status == 409
