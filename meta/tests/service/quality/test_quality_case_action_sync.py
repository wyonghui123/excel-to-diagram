# -*- coding: utf-8 -*-
"""P2-3（SS-Q09）处置/议题动作码单源派生测试。

# ALLOW_RAW_SQL: 本文件用原始 SQL 构造 case_types 差量场景
"""
from __future__ import annotations

import json
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

import yaml

from meta.migrations import v344__quality_inspection_seed as v344
from meta.migrations import v642__quality_case_action_sync as v642
from meta.tests import test_db_support as _tds
from meta.services import quality_decision as decision
from meta.services import quality_case_executors as executors

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))


def test_quality_actions_derived_from_fail_dispositions():
    codes = tuple(row[0] for row in executors.QUALITY_ACTIONS)
    assert codes == decision.FAIL_DISPOSITIONS
    assert set(codes) == set(decision.FAIL_DISPOSITIONS)
    assert 'accept' not in codes
    for code, name, group, qty_mode in executors.QUALITY_ACTIONS:
        assert code and name
        assert group == 'disposition'
        assert qty_mode == 'optional'
    # 每条动作可被注册（单源派生后仍满足 case_kernel L12）
    executors.ensure_registered('QUALITY')
    registered = set(executors.registered_actions('QUALITY'))
    assert set(decision.FAIL_DISPOSITIONS) <= registered


def test_yaml_seed_and_decision_constants_aligned():
    with open(os.path.join(REPO_ROOT, 'meta', 'schemas', 'inspection.yaml'),
              encoding='utf-8') as handle:
        schema = yaml.safe_load(handle)
    field = [f for f in schema['fields'] if f.get('id') == 'disposition'][0]
    enum_values = [item['value'] for item in field['enum_values']]
    assert tuple(enum_values) == decision.DISPOSITIONS
    assert list(v344.CASE_TYPE['allowed_action_codes']) == list(
        decision.FAIL_DISPOSITIONS)
    assert set(decision.BLOCKING_DISPOSITIONS) <= set(decision.FAIL_DISPOSITIONS)
    assert set(decision.DISPOSITIONS) == set(decision.FAIL_DISPOSITIONS) | {'accept'}


def test_v642_repairs_drift_and_is_idempotent(tmp_path):
    conn = _tds.new_compat_conn('v642.db', tmp_path=tmp_path)
    try:
        conn.executescript("""
            CREATE TABLE case_types (
                code TEXT PRIMARY KEY,
                allowed_action_codes TEXT);
        """)
        conn.execute(
            "INSERT INTO case_types (code, allowed_action_codes) VALUES ('QUALITY', ?)",
            (json.dumps(['accept', 'rework'], ensure_ascii=False),))
        conn.commit()

        assert v642.verify_conn(conn) is False
        assert v642.migrate_conn(conn) is True
        conn.commit()
        assert v642.verify_conn(conn) is True

        row = conn.execute(
            "SELECT allowed_action_codes FROM case_types WHERE code='QUALITY'"
        ).fetchone()
        assert json.loads(row[0]) == list(decision.FAIL_DISPOSITIONS)

        # 第二次执行无变化（幂等）
        assert v642.migrate_conn(conn) is True
        conn.commit()
        assert v642.verify_conn(conn) is True
        assert json.loads(conn.execute(
            "SELECT allowed_action_codes FROM case_types WHERE code='QUALITY'"
        ).fetchone()[0]) == list(decision.FAIL_DISPOSITIONS)

        assert v642.rollback_conn(conn) is True
        assert v642.verify_conn(conn) is True
    finally:
        conn.close()


# --- P2 PG 兼容（批 62）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
