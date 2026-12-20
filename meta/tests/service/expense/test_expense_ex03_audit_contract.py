# -*- coding: utf-8 -*-
"""EX-03 审计门面：统一字段映射、严格动作 fail-closed、无直写。"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.domain_audit import CRITICAL_ACTIONS, write_domain_audit
from meta.core.domain_error import DomainError
from meta.core.domain_repo import audit as repo_audit, fetch_all, fetch_one
from meta.tests.service.expense._ex_helpers import make_env


@pytest.fixture()
def env(tmp_path):
    adapter, _ = make_env(tmp_path)
    yield adapter
    adapter.disconnect()


def test_domain_audit_writes_unified_fields(env):
    ok = write_domain_audit(
        env, 'expense_claim', 101, 'submit',
        before={'status': 'draft'}, after={'status': 'submitted'},
        actor={'user_id': 7, 'name': '张三'}, reason='提交报销',
        extra_data={'policy_id': 3})
    assert ok is True
    row = fetch_one(env,
                    "SELECT * FROM audit_logs WHERE object_type='expense_claim' "
                    "AND object_id=101 AND action='submit' ORDER BY id DESC LIMIT 1",
                    (), 'audit_logs')
    assert row['field_name'] == '_record'
    assert '"submitted"' in (row['new_value'] or '')
    assert '"draft"' in (row['old_value'] or '')
    assert row['user_id'] == 7
    assert row['reason_code'] == '提交报销'
    extra = row['extra_data'] or ''
    for key in ('actor_type', 'source', 'reason', 'trace_id'):
        assert key in extra


def test_repo_audit_is_thin_forward(env):
    repo_audit(env, 'expense_claim', 202, 'approve',
               before={'status': 'pending_approval'},
               after={'status': 'approved'}, actor={'user_id': 2},
               reason='同意')
    rows = fetch_all(
        env, "SELECT * FROM audit_logs WHERE object_type='expense_claim' "
        "AND object_id=202 AND action='approve'", [], 'audit_logs')
    assert len(rows) == 1
    assert rows[0]['field_name'] == '_record'


def test_critical_action_is_fail_closed_when_audit_unavailable(env):
    env.execute('DROP TABLE audit_logs')
    env.commit()
    assert 'approve' in CRITICAL_ACTIONS
    with pytest.raises(DomainError) as exc:
        write_domain_audit(env, 'expense_claim', 1, 'approve')
    assert exc.value.code == 'expense_audit_failed'
    # 非严格动作降级不抛
    assert write_domain_audit(env, 'expense_claim', 1, 'draft_updated') is False


# --- P2 PG 兼容（批 59）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
