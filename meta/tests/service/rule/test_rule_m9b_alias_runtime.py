# -*- coding: utf-8 -*-
"""M9b 运行期 previous_ids 别名解析测试（决策表求值读路径）。"""
from __future__ import annotations

from meta.core.rule_custom_fields import (
    apply_custom_field_aliases,
    custom_field_alias_map,
)
from meta.services.decision_table_service import DecisionTableService
from meta.tests.factories.rule_ops_factory import (
    init_rule_ops_db,
    insert_custom_field,
    insert_decision_table,
    make_sqlite_data_source,
)

VALID_OUTPUT = {
    'severity': 'error', 'message': '超过限额',
    'disposition': 'block', 'code': 'LIMIT_EXCEEDED',
}


def test_alias_helpers_bidirectional_without_overwrite():
    aliases = custom_field_alias_map([
        {'object_id': 'sales_order', 'field_id': 'cf_cost_amount',
         'previous_ids': ['cf_cost'], 'status': 'active'},
    ])
    assert aliases == {'cf_cost': 'cf_cost_amount'}
    from_new = apply_custom_field_aliases({'cf_cost_amount': 10}, aliases)
    assert from_new == {'cf_cost_amount': 10, 'cf_cost': 10}
    from_old = apply_custom_field_aliases({'cf_cost': 20}, aliases)
    assert from_old == {'cf_cost': 20, 'cf_cost_amount': 20}
    both = apply_custom_field_aliases(
        {'cf_cost': 1, 'cf_cost_amount': 2}, aliases)
    assert both == {'cf_cost': 1, 'cf_cost_amount': 2}


def test_decision_table_read_old_alias_from_new_record(tmp_path):
    db_path = tmp_path / 'alias_runtime.db'
    conn = init_rule_ops_db(db_path)
    try:
        insert_custom_field(
            conn, field_id='cf_cost_amount', previous_ids=['cf_cost'])
        insert_decision_table(
            conn, table_id=1, status='active', version='v1',
            entries=[{'seq': 1,
                      'condition': {'field': 'cf_cost', 'op': 'ge',
                                    'value': 1000},
                      'output': VALID_OUTPUT}])
        svc = DecisionTableService(make_sqlite_data_source(db_path))
        result = svc.evaluate(
            'expense_limit_check', {'cf_cost_amount': 1200})
        assert result['decision'] == 'blocked'
        simulated = svc.simulate(
            'expense_limit_check', record={'cf_cost_amount': 1200})
        assert simulated['decision'] == 'blocked'
        below = svc.evaluate(
            'expense_limit_check', {'cf_cost_amount': 500})
        assert below['decision'] != 'blocked'
    finally:
        conn.close()


def test_decision_table_read_current_field_from_old_record(tmp_path):
    db_path = tmp_path / 'alias_runtime_reverse.db'
    conn = init_rule_ops_db(db_path)
    try:
        insert_custom_field(
            conn, field_id='cf_cost_amount', previous_ids=['cf_cost'])
        insert_decision_table(
            conn, table_id=1, status='active', version='v1',
            entries=[{'seq': 1,
                      'condition': {'field': 'cf_cost_amount', 'op': 'ge',
                                    'value': 1000},
                      'output': VALID_OUTPUT}])
        svc = DecisionTableService(make_sqlite_data_source(db_path))
        result = svc.evaluate('expense_limit_check', {'cf_cost': 1500})
        assert result['decision'] == 'blocked'
    finally:
        conn.close()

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
