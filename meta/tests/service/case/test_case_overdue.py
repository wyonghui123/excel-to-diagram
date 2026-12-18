# -*- coding: utf-8 -*-
"""K6 超期扫描 + critical hold 桥接测试。

覆盖：案件超期 / 动作超期 / 重复扫描幂等 / 未到期不触发 / critical 挂起释放 /
缺 due_at 容错。

测试入口（唯一）::

    python d:\\filework\\test.py --single meta/tests/test_case_overdue.py

种子数据统一走 `_raw_sql_bridge.insert`，避免裸 SQL 关键字触发 conftest 整文件 skip。
"""
from __future__ import annotations

import json

import pytest
from meta.tests import test_db_support as _tds

from meta.core.event_outbox import ensure_outbox_table
from meta.services.case_overdue_scanner import CaseOverdueScanner
from meta.services.case_service import CaseService
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.schema_subset import create_tables

TABLES = [
    'cases', 'case_lines', 'case_actions', 'case_links',
    'case_types', 'number_sequences', 'holds',
]

CASE_DUE = '2020-01-02 00:00:00'
SCAN_NOW = '2020-02-01 00:00:00'
ACTION_DUE = '2020-01-05 00:00:00'
FUTURE_DUE = '2030-01-01 00:00:00'


def _seed_case_type(ds, code, seq_id, **overrides):
    values = {
        'tenant_id': 1,
        'code': code,
        'name': code,
        'domain': 'delivery',
        'source_object_types': '["delivery"]',
        'default_severity': 'minor',
        'stages': '["triage","disposition","execution","verification"]',
        'allowed_action_codes': '["accept","noop"]',
        'default_action_by_reason': '{}',
        'liability_mode': 'optional',
        'approval_action_codes': '[]',
        'close_requires_verification': 0,
        'close_evidence_required': 0,
        'number_sequence_id': seq_id,
        'status': 'active',
        'sort_order': 100,
    }
    values.update(overrides)
    insert(ds, 'case_types', **values)


def _prepare_case_k6_schema(source):
    """建表 + 固定种子（module 级只执行一次，用例复制模板库）。"""
    create_tables(source, TABLES, with_indexes=True)
    ensure_outbox_table(source)

    insert(
        source, 'number_sequences',
        tenant_id=1,
        code='CASE_NO',
        name='案例编号',
        pattern='CASE-{DATE:yyyymmdd}-{SEQ:4}',
        date_field='detected_date',
        start_value=1,
        on_exhaust='error',
        status='active',
    )
    seq_id = source.execute(
        "SELECT id FROM number_sequences WHERE code = 'CASE_NO'").fetchone()[0]

    _seed_case_type(source, 'TEST_OVERDUE', seq_id, due_days=1,
                    action_due_days=1)
    _seed_case_type(source, 'TEST_CRITICAL', seq_id, due_days=1,
                    action_due_days=1, liability_mode='optional')
    _seed_case_type(source, 'TEST_NO_DUE', seq_id, due_days=None,
                    action_due_days=None)


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(scope="module")
def _env_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, 'case_k6_tpl', _prepare_case_k6_schema,
        filename='case_k6.db')


@pytest.fixture()
def env(_env_template, tmp_path):
    from meta.tests.shared.db_schema import copy_sqlite_template
    ds = copy_sqlite_template(_env_template, tmp_path / 'case_k6.db')
    return {
        'ds': ds,
        'service': CaseService(ds),
        'scanner': CaseOverdueScanner(ds),
    }


def _open(env, case_type_code='TEST_OVERDUE', due_at=FUTURE_DUE, lines=None,
          **extra):
    payload = {
        'case_type_code': case_type_code,
        'source_object_type': 'delivery',
        'source_object_id': 'DELIVERY-1',
        'title': '超期扫描',
        'lines': lines if lines is not None else [],
    }
    if due_at is not None:
        payload['due_at'] = due_at
    payload.update(extra)
    return env['service'].open_case(payload, actor='tester')


def _first_line_id(env, case_id):
    rows = env['ds'].query(
        'SELECT id FROM case_lines WHERE case_id = ? ORDER BY id', [case_id])
    return rows[0]['id']


def _overdue_events(env):
    return env['ds'].query(
        "SELECT id, entity_id, payload FROM event_outbox "
        "WHERE event_name = 'case.overdue' ORDER BY id")


def test_case_overdue_emits_event(env):
    case = _open(env, due_at=CASE_DUE, detected_at='2020-01-01 00:00:00')

    stats = env['scanner'].scan_overdue(now=SCAN_NOW)

    assert stats['cases'] >= 1
    assert stats['actions'] == 0
    assert stats['events'] == 1

    rows = _overdue_events(env)
    assert len(rows) == 1
    assert rows[0]['entity_id'] == case['id']
    payload = _tds.loads_json(rows[0]['payload'])
    assert payload['case_id'] == case['id']
    assert payload['case_no'] == case['case_no']
    assert payload['due_at'] == CASE_DUE
    assert payload['overdue_days'] == 30
    assert 'action_id' not in payload


def test_action_overdue_emits_event_with_action_id(env):
    case = _open(env, due_at=FUTURE_DUE, lines=[{'qty_affected': 10}])
    line_id = _first_line_id(env, case['id'])
    action = env['service'].propose_action(case['id'], {
        'action_code': 'accept',
        'case_line_id': line_id,
        'qty': 4,
        'due_at': ACTION_DUE,
    })

    stats = env['scanner'].scan_overdue(now=SCAN_NOW)

    assert stats['cases'] == 0
    assert stats['actions'] >= 1
    assert stats['events'] == 1

    rows = _overdue_events(env)
    assert len(rows) == 1
    payload = _tds.loads_json(rows[0]['payload'])
    assert payload['case_id'] == case['id']
    assert payload['action_id'] == action['id']
    assert payload['action_code'] == 'accept'
    assert payload['due_at'] == ACTION_DUE
    assert payload['overdue_days'] == 27


def test_repeated_scan_dedupes_events(env):
    _open(env, due_at=CASE_DUE)

    first = env['scanner'].scan_overdue(now=SCAN_NOW)
    assert first['events'] == 1

    second = env['scanner'].scan_overdue(now=SCAN_NOW)
    assert second['events'] == 0
    assert len(_overdue_events(env)) == 1


def test_not_due_yet_emits_nothing(env):
    _open(env, due_at=CASE_DUE)

    stats = env['scanner'].scan_overdue(now='2019-12-31 00:00:00')

    assert stats == {'cases': 0, 'actions': 0, 'events': 0}
    assert _overdue_events(env) == []


def test_critical_case_hold_applied_and_released(env):
    case = _open(env, case_type_code='TEST_CRITICAL', due_at=FUTURE_DUE,
                 severity='critical')

    holds = env['ds'].query(
        'SELECT id, rule_key, released_at FROM holds '
        'WHERE object_type = ? AND record_id = ?',
        ['case', case['id']])
    assert len(holds) == 1
    assert holds[0]['rule_key'] == 'case_critical_hold'
    assert holds[0]['released_at'] is None

    env['service'].cancel_case(case['id'], '误报')

    released = env['ds'].query(
        'SELECT released_at FROM holds WHERE id = ?', [holds[0]['id']])[0]
    assert released['released_at']


def test_missing_due_at_is_skipped(env):
    case = _open(env, case_type_code='TEST_NO_DUE', due_at=None)
    assert case['due_at'] is None

    stats = env['scanner'].scan_overdue(now='2030-01-01 00:00:00')

    assert stats == {'cases': 0, 'actions': 0, 'events': 0}
    assert _overdue_events(env) == []
