# -*- coding: utf-8 -*-
"""EX-07 投影不变量：派生列禁写、快照列禁改、policy_snapshot 不在行写入。"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.domain_error import DomainError
from meta.services import expense_projection_service as proj
from meta.services import expense_service as svc
from meta.services.expense_common import ExpenseError, fetch_one
from meta.tests.service.expense._ex_helpers import (
    ACTOR_AUDIT,
    ACTOR_EMP,
    create_claim,
    make_env,
    seed_actors,
)


@pytest.fixture()
def env(tmp_path):
    adapter, _ = make_env(tmp_path)
    yield adapter
    adapter.disconnect()


def test_claim_derived_and_snapshot_fields_are_readonly(env):
    claim = create_claim(env)
    for payload in ({'net_payable_amount': 1},
                    {'approval_status': 'approved'},
                    {'claim_no': 'HACK-1'}):
        with pytest.raises(DomainError) as exc:
            svc.update_claim(env, claim['id'], payload, actor=ACTOR_EMP)
        assert exc.value.code == 'expense_field_readonly'
        assert exc.value.http_status == 422


def test_line_creation_does_not_write_policy_snapshot_or_derived_fields(env):
    claim = create_claim(env)
    line = fetch_one(env, 'SELECT * FROM expense_claim_lines WHERE claim_id = ?',
                     (claim['id'],), 'expense_claim_lines')
    assert line.get('policy_snapshot') is None
    # 投影服务已从事实重算并写入
    assert line.get('receipt_status') in ('missing', 'attached', 'verified', 'waived')
    assert line.get('policy_status') in ('compliant', 'warning', 'violation', 'waived')


def test_line_projection_follows_findings_and_verifications(env):
    seed_actors(env)
    claim = create_claim(env)
    line = fetch_one(env, 'SELECT * FROM expense_claim_lines WHERE claim_id = ?',
                     (claim['id'],), 'expense_claim_lines')
    # 插入 open finding → reproject 应产生 violation
    env.execute(
        "INSERT INTO expense_compliance_findings (claim_id, line_id, policy_rule_id, "
        "finding_type, finding_code, severity, message, source, status, "
        "suggested_action, evidence, created_at) VALUES (?, ?, 0, 'policy_limit', "
        "'ex07_test', 'block', 'test', 'rule', 'open', 'return', '{}', "
        "datetime('now'))", (claim['id'], line['id']))
    env.commit()
    proj.reproject_claim_projections(env, claim['id'])
    env.commit()
    updated = fetch_one(env, 'SELECT * FROM expense_claim_lines WHERE id = ?',
                        (line['id'],), 'expense_claim_lines')
    assert updated['policy_status'] == 'violation'
    # audit short_pay 调整 approved_amount 后 short_paid 派生（投影服务写入）
    env.execute("UPDATE expense_claims SET status='audit_pending', "
                "audit_required=1 WHERE id=?", (claim['id'],))
    env.commit()
    proj.project_claim_status_mirrors(env, claim['id'])
    env.commit()
    result = svc.audit_actions(env, claim['id'], 'short_pay',
                               line_id=line['id'], amount=200,
                               reason='少付测试', actor=ACTOR_AUDIT)
    env.commit()
    assert result['total_approved_amount'] == 100
    assert result['total_short_paid_amount'] == 200
    updated2 = fetch_one(env, 'SELECT * FROM expense_claim_lines WHERE id = ?',
                         (line['id'],), 'expense_claim_lines')
    assert updated2['short_paid_amount'] == 200
    assert proj.verify_claim_projections(env, claim['id']) == []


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
