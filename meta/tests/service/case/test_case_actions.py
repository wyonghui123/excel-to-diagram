# -*- coding: utf-8 -*-
"""K4 Case 服务动作闭环测试（开案 / 行 / 链接 / 动作 / 关闭）。

测试入口（唯一）::

    python d:\\filework\\test.py --single meta/tests/test_case_actions.py

种子数据统一走 `_raw_sql_bridge.insert`，避免裸 SQL 关键字触发 conftest 整文件 skip。
"""
from __future__ import annotations

import re
from datetime import datetime

import pytest

from meta.core.event_outbox import ensure_outbox_table
from meta.services.case_service import CaseError, CaseService
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.schema_subset import create_tables
from meta.tests import test_db_support as _tds
import meta.services.equipment_case_executor  # noqa: F401  (跨层 hook 装配)

TABLES = [
    'cases', 'case_lines', 'case_actions', 'case_links',
    'case_types', 'number_sequences', 'holds', 'work_orders',
]


def _seed_case_type(ds, code, seq_id, **overrides):
    values = {
        'tenant_id': 1,
        'code': code,
        'name': code,
        'domain': 'delivery',
        'source_object_types': '["delivery","delivery_line"]',
        'default_severity': 'minor',
        'stages': '["triage","disposition","execution","verification"]',
        'allowed_action_codes': '["accept","credit_only","noop"]',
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


def _prepare_case_k4_schema(source):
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

    _seed_case_type(source, 'TEST_BASIC', seq_id)
    _seed_case_type(source, 'TEST_VERIFY', seq_id,
                    close_requires_verification=1)
    _seed_case_type(source, 'TEST_APPROVAL', seq_id,
                    approval_action_codes='["credit_only"]')


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(scope="module")
def _env_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, 'case_k4_tpl', _prepare_case_k4_schema,
        filename='case_k4.db')


@pytest.fixture()
def env(_env_template, tmp_path):
    from meta.tests.shared.db_schema import copy_sqlite_template
    ds = copy_sqlite_template(_env_template, tmp_path / 'case_k4.db')
    return {'ds': ds, 'service': CaseService(ds)}


def _open(env, case_type_code='TEST_BASIC', lines=None, **extra):
    payload = {
        'case_type_code': case_type_code,
        'source_object_type': 'delivery',
        'source_object_id': 'DELIVERY-1',
        'title': '测试案例',
        'lines': lines if lines is not None else [
            {'qty_affected': 10, 'amount': 100, 'batch_key': 'B1'}],
    }
    payload.update(extra)
    return env['service'].open_case(payload, actor='tester')


def _first_line_id(env, case_id):
    rows = env['ds'].query(
        'SELECT id FROM case_lines WHERE case_id = ? ORDER BY id', [case_id])
    return rows[0]['id']


def _event_count(env, event_name):
    rows = env['ds'].query(
        'SELECT COUNT(*) AS total FROM event_outbox WHERE event_name = ?',
        [event_name])
    return int(rows[0]['total'])


def _expect_code(excinfo, code):
    assert excinfo.value.code == code, (
        '期望 %s，实际 %s: %s' % (code, excinfo.value.code, excinfo.value))


def test_open_case_allocates_number_and_emits_event(env):
    case = _open(env)

    today = datetime.now().strftime('%Y%m%d')
    assert re.match(r'^CASE-%s-\d{4}$' % today, case['case_no'])
    assert case['case_no'] == 'CASE-%s-0001' % today
    assert case['status'] == 'open'
    assert case['stage'] == 'triage'
    assert float(case['total_qty']) == 10.0
    assert float(case['total_amount']) == 100.0
    assert _event_count(env, 'case.opened') == 1


def test_add_line_updates_totals_and_rejects_negative(env):
    case = _open(env, lines=[])
    line = env['service'].add_line(case['id'], {
        'qty_affected': 5, 'amount': 20, 'batch_key': 'B2'})
    assert line['line_no'] == 1

    refreshed = env['service'].get_case(case['id'])
    assert float(refreshed['total_qty']) == 5.0
    assert float(refreshed['total_amount']) == 20.0

    with pytest.raises(CaseError) as excinfo:
        env['service'].add_line(case['id'], {'qty_affected': -1})
    _expect_code(excinfo, 'CASE_QTY_INVALID')


def test_quantity_conservation_and_duplicate(env):
    case = _open(env)
    line_id = _first_line_id(env, case['id'])

    first = env['service'].propose_action(case['id'], {
        'action_code': 'accept', 'case_line_id': line_id, 'qty': 4})
    assert first['status'] == 'approved'

    with pytest.raises(CaseError) as excinfo:
        env['service'].propose_action(case['id'], {
            'action_code': 'accept', 'case_line_id': line_id, 'qty': 7})
    _expect_code(excinfo, 'CASE_QTY_EXCEEDED')

    with pytest.raises(CaseError) as excinfo:
        env['service'].propose_action(case['id'], {
            'action_code': 'accept', 'case_line_id': line_id, 'qty': 4})
    _expect_code(excinfo, 'CASE_ACTION_DUPLICATE')


def test_auto_approved_action(env):
    case = _open(env)
    line_id = _first_line_id(env, case['id'])
    action = env['service'].propose_action(case['id'], {
        'action_code': 'accept', 'case_line_id': line_id, 'qty': 4})

    assert action['status'] == 'approved'
    assert action['decided_by'] == 'system:auto'
    assert action['decided_at']
    assert int(action['approval_required']) == 0


def test_execute_action_is_idempotent(env):
    case = _open(env)
    line_id = _first_line_id(env, case['id'])
    action = env['service'].propose_action(case['id'], {
        'action_code': 'accept', 'case_line_id': line_id, 'qty': 4})

    executed = env['service'].execute_action(action['id'])
    assert executed['status'] == 'executed'
    assert executed['executed_at']

    line = env['ds'].query(
        'SELECT qty_dispositioned FROM case_lines WHERE id = ?', [line_id])[0]
    assert float(line['qty_dispositioned']) == 4.0
    assert _event_count(env, 'case.action_executed') == 1

    again = env['service'].execute_action(action['id'])
    assert again['status'] == 'executed'
    assert _event_count(env, 'case.action_executed') == 1


def test_resolve_blocked_then_close(env):
    case = _open(env)
    line_id = _first_line_id(env, case['id'])
    action = env['service'].propose_action(case['id'], {
        'action_code': 'accept', 'case_line_id': line_id, 'qty': 4})

    with pytest.raises(CaseError) as excinfo:
        env['service'].resolve_case(case['id'], close_code='accepted')
    _expect_code(excinfo, 'CASE_CLOSE_BLOCKED')

    env['service'].execute_action(action['id'])
    resolved = env['service'].resolve_case(
        case['id'], close_code='accepted', note='已处理')
    assert resolved['status'] == 'resolved'

    closed = env['service'].close_case(case['id'])
    assert closed['status'] == 'closed'
    assert closed['closed_at']


def test_close_requires_verification(env):
    case = _open(env, case_type_code='TEST_VERIFY', lines=[])
    env['service'].propose_action(case['id'], {'action_code': 'noop'})
    env['service'].resolve_case(case['id'], close_code='resolved_no_action')

    with pytest.raises(CaseError) as excinfo:
        env['service'].close_case(case['id'])
    _expect_code(excinfo, 'CASE_VERIFICATION_REQUIRED')

    verify = env['service'].verify_effectiveness(
        case['id'], evidence_ref='EVIDENCE-1', effective=True)
    assert verify['status'] == 'executed'
    assert verify['action_group'] == 'verification'
    result = verify['result']
    result = _tds.loads_json(result) if isinstance(result, str) else (result or {})
    assert result.get('effective') is True

    closed = env['service'].close_case(case['id'])
    assert closed['status'] == 'closed'


def test_reopen_case(env):
    case = _open(env)
    env['service'].propose_action(case['id'], {'action_code': 'noop'})
    env['service'].resolve_case(case['id'], close_code='accepted')
    env['service'].close_case(case['id'])

    reopened = env['service'].reopen_case(case['id'], '复发')
    assert reopened['status'] == 'open'
    assert int(reopened['reopen_count']) == 1
    assert _event_count(env, 'case.reopened') == 1


def test_critical_case_hold_released_on_cancel(env):
    case = _open(env, severity='critical')
    active = env['ds'].query(
        'SELECT id, released_at FROM holds WHERE object_type = ? AND record_id = ?',
        ['case', case['id']])
    assert len(active) == 1
    assert active[0]['released_at'] is None

    env['service'].cancel_case(case['id'], '误报')
    released = env['ds'].query(
        'SELECT released_at FROM holds WHERE id = ?', [active[0]['id']])[0]
    assert released['released_at']


def test_open_case_rolls_back_on_duplicate_link(env):
    ds = env['ds']
    payload = {
        'case_type_code': 'TEST_BASIC',
        'source_object_type': 'delivery',
        'source_object_id': 'DELIVERY-1',
        'title': '回滚测试',
        'lines': [{'qty_affected': 1}],
        'links': [
            {'relation': 'other', 'object_type': 'doc', 'object_id': 'DUP'},
            {'relation': 'other', 'object_type': 'doc', 'object_id': 'DUP'},
        ],
    }
    with pytest.raises(CaseError) as excinfo:
        env['service'].open_case(payload, actor='tester')
    _expect_code(excinfo, 'CASE_LINK_INVALID')

    for table in ('cases', 'case_lines', 'event_outbox'):
        rows = ds.query('SELECT COUNT(*) AS total FROM %s' % table)
        assert int(rows[0]['total']) == 0, table


def test_change_stage_regress(env):
    case = _open(env)
    advanced = env['service'].change_stage(case['id'], 'disposition')
    assert advanced['stage'] == 'disposition'

    with pytest.raises(CaseError) as excinfo:
        env['service'].change_stage(case['id'], 'triage')
    _expect_code(excinfo, 'CASE_STAGE_REGRESS')


def test_credit_only_requires_external_ref_and_marks_failed(env):
    case = _open(env)
    line_id = _first_line_id(env, case['id'])
    action = env['service'].propose_action(case['id'], {
        'action_code': 'credit_only', 'case_line_id': line_id, 'qty': 1})

    with pytest.raises(CaseError) as excinfo:
        env['service'].execute_action(action['id'])
    _expect_code(excinfo, 'CASE_EXTERNAL_REF_REQUIRED')

    saved = env['service'].get_action(action['id'])
    assert saved['status'] == 'failed'
    result = saved['result']
    result = _tds.loads_json(result) if isinstance(result, str) else (result or {})
    assert result.get('code') == 'CASE_EXTERNAL_REF_REQUIRED'
