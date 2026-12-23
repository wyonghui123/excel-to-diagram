# -*- coding: utf-8 -*-
"""EX-08 验真治理：控制参数声明/读取、unknown policy、passed 关闭、
超时/重试/熔断、metrics 可重算。"""
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
import yaml

pytestmark = pytest.mark.unit

from meta.services import expense_document_service as doc_svc
from meta.services import expense_verification_metrics_service as metrics_svc
from meta.services.verification_adapter import (
    VerificationResult,
    clear_providers,
    register_provider,
    reset_breaker_state,
    run_provider_guarded,
)
from meta.services.expense_common import fetch_all, fetch_one
from meta.tests.service.expense._ex_helpers import create_claim, make_env


class _TimeoutProvider:
    provider_id = 'fake_timeout'

    def verify(self, attachment_id, verification_type, options=None):
        raise TimeoutError('provider timeout')


class _PassProvider:
    provider_id = 'fake_pass'

    def verify(self, attachment_id, verification_type, options=None):
        return VerificationResult(result='passed', fields={'invoice_no': 'INV-1'},
                                  raw_result={'ok': True})


@pytest.fixture()
def env(tmp_path):
    clear_providers()
    reset_breaker_state()
    register_provider(_TimeoutProvider())
    register_provider(_PassProvider())
    adapter, db_path = make_env(tmp_path)
    yield adapter, db_path
    adapter.disconnect()
    clear_providers()
    reset_breaker_state()


def test_control_parameters_declared_and_synced(tmp_path):
    from meta.tools.sync_expense_seeds import sync_database
    adapter, db_path = make_env(tmp_path)
    adapter.disconnect()
    sync_database(db_path)
    conn = sqlite3.connect(db_path)
    rows = dict(conn.execute(
        "SELECT code, default_value FROM control_parameter_defs "
        "WHERE code LIKE 'expense_verification_%'").fetchall())
    assert rows.get('expense_verification_unknown_policy') == 'manual'
    assert rows.get('expense_verification_timeout_ms') == '5000'
    assert rows.get('expense_verification_max_retries') == '2'
    assert rows.get('expense_verification_breaker_failures') == '5'
    assert rows.get('expense_verification_breaker_cooldown_s') == '60'
    conn.close()


def test_run_provider_guarded_timeout_retry_and_breaker(env):
    result = run_provider_guarded(
        'fake_timeout', 1, 'authenticity', max_retries=2,
        breaker_failures=5, sleep=lambda _: None)
    assert result.result == 'unknown'
    assert result.attempts == 3
    assert 'TimeoutError' in (result.provider_error or '')
    assert result.breaker_open is False
    # 达到连续失败阈值后熔断
    for _ in range(4):
        run_provider_guarded('fake_timeout', 1, 'authenticity', max_retries=0,
                             breaker_failures=5, sleep=lambda _: None)
    opened = run_provider_guarded('fake_timeout', 1, 'authenticity',
                                 max_retries=0, breaker_failures=5,
                                 sleep=lambda _: None)
    assert opened.breaker_open is True
    assert opened.result == 'unknown'
    assert opened.attempts == 0

    ok = run_provider_guarded('fake_pass', 1, 'authenticity')
    assert ok.result == 'passed'
    assert ok.attempts == 1


def _set_unknown_policy(ds, value):
    ds.execute("INSERT INTO control_parameter_defs (code, name, default_value, "
               "domain, status, tenant_id) VALUES (?, ?, ?, 'finance', 'active', 1)",
               ('expense_verification_unknown_policy', '验真未决策略', value))
    ds.commit()


def test_unknown_creates_finding_and_passed_resolves_it(env):
    ds, _ = env
    claim = create_claim(ds)
    line = fetch_one(ds, 'SELECT * FROM expense_claim_lines WHERE claim_id = ?',
                     (claim['id'],), 'expense_claim_lines')
    stored = doc_svc.upsert_verification(ds, {
        'attachment_id': 9001, 'verification_type': 'authenticity',
        'provider_id': 'fake_timeout', 'claim_id': claim['id'],
        'line_id': line['id'], 'document_type': 'receipt',
    }, actor={'user_id': 1})
    ds.commit()
    assert stored['verification']['result'] == 'unknown'
    finding = fetch_one(
        ds, "SELECT * FROM expense_compliance_findings WHERE claim_id=? "
        "AND finding_code='invoice_verification_unknown'", (claim['id'],),
        'expense_compliance_findings')
    assert finding and finding['status'] == 'open'
    assert finding['severity'] == 'audit'
    payload = stored['verification'].get('result_json') or ''
    assert 'verification_call' in payload

    doc_svc.upsert_verification(ds, {
        'attachment_id': 9001, 'verification_type': 'authenticity',
        'provider_id': 'fake_pass', 'claim_id': claim['id'],
        'line_id': line['id'], 'document_type': 'receipt',
    }, actor={'user_id': 1})
    ds.commit()
    resolved = fetch_one(ds, 'SELECT * FROM expense_compliance_findings WHERE id=?',
                         (finding['id'],), 'expense_compliance_findings')
    assert resolved['status'] in ('resolved', 'closed')


def test_unknown_policy_block_sets_block_severity_and_audits(env):
    ds, _ = env
    _set_unknown_policy(ds, 'block')
    claim = create_claim(ds)
    line = fetch_one(ds, 'SELECT * FROM expense_claim_lines WHERE claim_id = ?',
                     (claim['id'],), 'expense_claim_lines')
    doc_svc.upsert_verification(ds, {
        'attachment_id': 9002, 'verification_type': 'authenticity',
        'provider_id': 'fake_timeout', 'claim_id': claim['id'],
        'line_id': line['id'], 'document_type': 'receipt',
    }, actor={'user_id': 1})
    ds.commit()
    finding = fetch_one(
        ds, "SELECT * FROM expense_compliance_findings WHERE claim_id=? "
        "AND finding_code='invoice_verification_unknown'", (claim['id'],),
        'expense_compliance_findings')
    assert finding['severity'] == 'block'
    audits = fetch_all(
        ds, "SELECT * FROM audit_logs WHERE action='verification_unknown_block'",
        [], 'audit_logs')
    assert audits


def test_metrics_recomputable_from_facts(env):
    ds, _ = env
    claim = create_claim(ds)
    line = fetch_one(ds, 'SELECT * FROM expense_claim_lines WHERE claim_id = ?',
                     (claim['id'],), 'expense_claim_lines')
    doc_svc.upsert_verification(ds, {
        'attachment_id': 9101, 'verification_type': 'authenticity',
        'provider_id': 'fake_timeout', 'claim_id': claim['id'],
        'line_id': line['id'], 'document_type': 'receipt',
    }, actor={'user_id': 1})
    doc_svc.upsert_verification(ds, {
        'attachment_id': 9102, 'verification_type': 'authenticity',
        'provider_id': 'fake_pass', 'claim_id': claim['id'],
        'line_id': line['id'], 'document_type': 'receipt',
    }, actor={'user_id': 1})
    ds.commit()
    first = metrics_svc.compute_verification_metrics(ds)
    second = metrics_svc.compute_verification_metrics(ds)
    assert first == second
    assert first['total'] == 2
    assert first['passed'] == 1
    assert first['unknown'] == 1
    assert first['unknown_rate'] == 0.5
    assert first['provider_errors'] >= 1
    from meta.tools.expense_quality_eval import evaluate_quality
    quality = evaluate_quality(ds)
    assert quality['verification']['total'] == 2
    assert 'claims' in quality and 'findings' in quality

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
