# -*- coding: utf-8 -*-
"""EX-04 finding/投影边界：单一实现、verify 可发现篡改、rebuild 幂等修复。"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services import expense_compliance_service as comp
from meta.services import expense_projection_service as proj
from meta.services import expense_service as svc
from meta.services.expense_common import fetch_one
from meta.tests.service.expense._ex_helpers import create_claim, make_env


@pytest.fixture()
def env(tmp_path):
    adapter, _ = make_env(tmp_path)
    yield adapter
    adapter.disconnect()


def test_projection_functions_are_same_objects_reen_exported():
    assert svc.recalculate_claim_totals is proj.recompute_claim_totals
    assert comp.reproject_claim_projections is proj.reproject_claim_projections


def test_verify_detects_tamper_and_rebuild_repairs_idempotently(env):
    claim = create_claim(env)
    cid = claim['id']
    proj.rebuild_claim_projections(env, cid)
    env.commit()
    assert proj.verify_claim_projections(env, cid) == []

    # 直接篡改：汇总列 + 行投影列
    env.execute('UPDATE expense_claims SET total_claimed_amount = 9999, '
                'approval_status = ? WHERE id = ?', ('rejected', cid))
    env.execute("UPDATE expense_claim_lines SET receipt_status = 'verified', "
                "policy_status = 'violation' WHERE claim_id = ?", (cid,))
    env.commit()
    diffs = proj.verify_claim_projections(env, cid)
    fields = {(d['kind'], d['field']) for d in diffs}
    assert ('claim_total', 'total_claimed_amount') in fields
    assert ('claim_mirror', 'approval_status') in fields
    assert ('line_projection', 'receipt_status') in fields
    assert ('line_projection', 'policy_status') in fields

    proj.rebuild_claim_projections(env, cid)
    env.commit()
    assert proj.verify_claim_projections(env, cid) == []
    first = fetch_one(env, 'SELECT * FROM expense_claims WHERE id = ?', (cid,),
                      'expense_claims')
    proj.rebuild_claim_projections(env, cid)
    env.commit()
    second = fetch_one(env, 'SELECT * FROM expense_claims WHERE id = ?', (cid,),
                       'expense_claims')
    for field in proj.TOTAL_FIELDS + proj.MIRROR_FIELDS:
        assert first.get(field) == second.get(field)


def test_projection_check_tool_runs_verify_and_rebuild(tmp_path):
    adapter, db_path = make_env(tmp_path)
    try:
        claim = create_claim(adapter)
        adapter.execute('UPDATE expense_claims SET total_claimed_amount = 12345 '
                        'WHERE id = ?', (claim['id'],))
        adapter.commit()
        from meta.tools.expense_projection_check import run
        verify = run('verify', db_path, claim['id'], ds=adapter)
        assert verify['diff_count'] >= 1
        rebuilt = run('rebuild', db_path, claim['id'], ds=adapter)
        assert rebuilt['diff_count'] == 0
    finally:
        adapter.disconnect()

# --- P2 PG 兼容（批 60）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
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
