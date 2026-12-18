# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 需要直改 resolved_at / stage / reopen_count 构造窗口与阶段边界
"""[B6-T2] 服务台内核验收（A-2 / A-3 / A-6 / A-7）。

依据: docs/specs/spec-hcm-hr-helpdesk-b6-2026-12-14.md §3 / §9 T2

覆盖:
  1) 建单：status=open / stage=triage / channel / 首响与解决时限固化 / 首条消息
  2) 首响：首条 AGENT+PUBLIC 只写一次；INTERNAL 不触发；员工回复回 in_progress
  3) 认领/分派/升级：责任人、阶段、SLA 不重算、严重度只升不降
  4) 解决/关闭：解决说明必填、close_code 受 config 约束、resolved/closed 时间戳
  5) 重开：窗口/reopen_count 上限、resolved 与 closed 两条路径、阶段回到 in_progress
  6) CSAT：一次提交、1–5、csat_enabled
  7) available_actions 按状态下发（不维护第二份白名单）
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.core.event_outbox import ensure_outbox_table

from meta.services.helpdesk import (
    HELPDESK_ALREADY_CLAIMED,
    HELPDESK_CSAT_DUPLICATE,
    HELPDESK_REOPEN_LIMIT,
    HELPDESK_REOPEN_WINDOW,
    HELPDESK_TYPE_NOT_SUPPORTED,
    HelpdeskService,
    HelpdeskServiceError,
)
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.schema_subset import create_tables

TABLES = [
    'cases', 'case_lines', 'case_actions', 'case_links', 'case_messages',
    'case_types', 'number_sequences', 'holds',
    'control_parameter_defs', 'control_parameter_values',
    'enum_types', 'enum_values',
    'work_orders',
]

HR_CONFIG = {
    'first_response_hours': 8,
    'close_after_days': 7,
    'reopen_days': 7,
    'csat_enabled': True,
    'close_codes': ['resolved_no_action', 'accepted', 'other'],
    'kb_category': 'POLICY',
    'eligible_org_types': [],
    'reply_templates': [],
    'work_calendar': 'MON_FRI_9_18',
    'allowed_actions': [
        'claim', 'assign', 'escalate', 'helpdesk_resolve',
        'helpdesk_close', 'helpdesk_reopen'],
}


def _type_values(code, seq_id, config=None, **overrides):
    values = {
        'tenant_id': 1,
        'code': code,
        'name': code,
        'domain': 'hr',
        'source_object_types': '["employee","manual"]',
        'default_severity': 'minor',
        'stages': json.dumps(
            ['triage', 'assigned', 'in_progress', 'waiting_employee', 'resolved']),
        # 服务台动作白名单在 config.allowed_actions；allowed_action_codes 为空
        'allowed_action_codes': '[]',
        'default_action_by_reason': '{}',
        'liability_mode': 'none',
        'liability_party_types': '[]',
        'approval_action_codes': '[]',
        'approval_rules': '[]',
        'due_days': 5,
        'action_due_days': 2,
        'verification_days': 7,
        'close_requires_verification': 0,
        'allow_close_with_open_order': 0,
        'close_evidence_required': 0,
        'is_close_code_required': 0,
        'number_sequence_id': seq_id,
        'config': json.dumps(config if config is not None else HR_CONFIG),
        'status': 'active',
        'sort_order': 60,
        'description': code,
    }
    values.update(overrides)
    return values


@pytest.fixture()
def env(tmp_path):
    from meta.tests import test_db_support as _tds
    ds = _tds.new_compat_conn()
    ds.execute('PRAGMA foreign_keys = OFF')
    create_tables(ds, TABLES, with_indexes=True)
    ensure_outbox_table(ds)

    cursor = insert(
        ds, 'number_sequences', tenant_id=1, code='CASE_NO', name='案例编号',
        pattern='CASE-{DATE:yyyymmdd}-{SEQ:4}', date_field='detected_date',
        start_value=1, on_exhaust='error', status='active')
    seq_id = cursor.lastrowid
    insert(ds, 'case_types', **_type_values('HR_POLICY_INQUIRY', seq_id))
    insert(ds, 'case_types', **_type_values(
        'HR_NO_CSAT', seq_id, config=dict(HR_CONFIG, csat_enabled=False)))
    insert(ds, 'case_types', **_type_values(
        'PLAIN_CASE', seq_id, config={'foo': 1}, domain='generic'))
    ds.commit()
    return {'ds': ds, 'service': HelpdeskService(ds)}


def _open(env, **extra):
    payload = {
        'case_type_code': 'HR_POLICY_INQUIRY',
        'title': '年假余额怎么算',
        'description': '想确认年假结转规则',
        'channel': 'PORTAL',
        'org_id': 1,
    }
    payload.update(extra)
    return env['service'].open_ticket(payload, actor='emp1')


def _row(env, case_id):
    return env['ds'].query('SELECT * FROM cases WHERE id = ?', [case_id])[0]


# ─────────────────────────────────────────────────────────────────────────────
# 1. 建单
# ─────────────────────────────────────────────────────────────────────────────

def test_open_ticket_freezes_sla_and_writes_first_message(env):
    case = _open(env)
    assert case['status'] == 'open'
    assert case['stage'] == 'triage'
    assert case['channel'] == 'PORTAL'
    assert case['confidential'] == 0
    assert case['opened_by'] == 'emp1'
    assert case['first_response_due_at']
    assert case['due_at']
    rows = env['ds'].query(
        'SELECT * FROM case_messages WHERE case_id = ?', [case['id']])
    assert len(rows) == 1
    assert rows[0]['visibility'] == 'PUBLIC'
    assert rows[0]['direction'] == 'EMPLOYEE'
    assert rows[0]['body'] == '想确认年假结转规则'


def test_open_ticket_rejects_non_helpdesk_profile(env):
    with pytest.raises(HelpdeskServiceError) as exc:
        _open(env, case_type_code='PLAIN_CASE')
    assert exc.value.code == HELPDESK_TYPE_NOT_SUPPORTED


def test_open_ticket_ignores_employee_confidential_flag(env):
    case = _open(env, confidential=True)
    assert case['confidential'] == 0


# ─────────────────────────────────────────────────────────────────────────────
# 2. 首响 / 消息分域
# ─────────────────────────────────────────────────────────────────────────────

def test_agent_public_message_sets_first_response_once(env):
    case = _open(env)
    env['service'].post_message(
        case['id'], '年假可结转 5 天', direction='AGENT', actor='hr1')
    first = _row(env, case['id'])
    assert first['first_responded_at']
    assert first['status'] == 'in_progress'
    assert first['stage'] == 'in_progress'

    env['service'].post_message(
        case['id'], '补充：以自然年计', direction='AGENT', actor='hr1')
    second = _row(env, case['id'])
    assert second['first_responded_at'] == first['first_responded_at']


def test_internal_note_does_not_trigger_first_response(env):
    case = _open(env)
    env['service'].add_internal_note(case['id'], '内部备注：需核对细则', actor='hr1')
    row = _row(env, case['id'])
    assert row['first_responded_at'] is None
    assert row['stage'] == 'triage'
    message = env['ds'].query(
        'SELECT * FROM case_messages WHERE case_id = ? ORDER BY id DESC LIMIT 1',
        [case['id']])[0]
    assert message['visibility'] == 'INTERNAL'


def test_employee_reply_moves_waiting_employee_back_to_in_progress(env):
    case = _open(env)
    env['service'].post_message(
        case['id'], '需要补充工号', direction='AGENT', actor='hr1')
    env['ds'].execute(
        "UPDATE cases SET stage = 'waiting_employee' WHERE id = ?", [case['id']])
    env['service'].post_message(
        case['id'], '工号 1001', direction='EMPLOYEE', actor='emp1')
    assert _row(env, case['id'])['stage'] == 'in_progress'


# ─────────────────────────────────────────────────────────────────────────────
# 3. 认领 / 分派 / 升级
# ─────────────────────────────────────────────────────────────────────────────

def test_claim_sets_owner_and_stage_and_rejects_double_claim(env):
    case = _open(env)
    claimed = env['service'].claim(case['id'], actor='hr1')
    assert claimed['owner_user_id'] == 'hr1'
    assert claimed['stage'] == 'assigned'
    with pytest.raises(HelpdeskServiceError) as exc:
        env['service'].claim(case['id'], actor='hr2')
    assert exc.value.code == HELPDESK_ALREADY_CLAIMED


def test_assign_does_not_recalculate_sla(env):
    case = _open(env)
    before = _row(env, case['id'])
    after = env['service'].assign(
        case['id'], 'hr2', actor='lead1', org_id=2)
    assert after['owner_user_id'] == 'hr2'
    assert after['org_id'] == 2
    assert after['first_response_due_at'] == before['first_response_due_at']
    assert after['due_at'] == before['due_at']
    assert after['stage'] == 'assigned'


def test_escalate_only_raises_severity(env):
    case = _open(env)
    escalated = env['service'].escalate(
        case['id'], 'major', actor='hr1', reason='涉及多人')
    assert escalated['severity'] == 'major'
    with pytest.raises(HelpdeskServiceError):
        env['service'].escalate(case['id'], 'minor', actor='hr1')


# ─────────────────────────────────────────────────────────────────────────────
# 4. 解决 / 关闭
# ─────────────────────────────────────────────────────────────────────────────

def test_resolve_requires_note_and_valid_close_code(env):
    case = _open(env)
    with pytest.raises(HelpdeskServiceError):
        env['service'].resolve(case['id'], '', actor='hr1')
    with pytest.raises(HelpdeskServiceError):
        env['service'].resolve(
            case['id'], '已答复', actor='hr1', close_code='not_in_config')

    resolved = env['service'].resolve(
        case['id'], '已按政策答复', actor='hr1', close_code='resolved_no_action')
    assert resolved['status'] == 'resolved'
    assert resolved['stage'] == 'resolved'
    assert resolved['resolved_by'] == 'hr1'
    assert resolved['resolved_at']
    assert resolved['resolution_note'] == '已按政策答复'


def test_close_requires_resolved(env):
    case = _open(env)
    with pytest.raises(HelpdeskServiceError):
        env['service'].close(case['id'], actor='hr1')
    env['service'].resolve(case['id'], '已答复', actor='hr1',
                           close_code='accepted')
    closed = env['service'].close(case['id'], actor='hr1')
    assert closed['status'] == 'closed'
    assert closed['closed_by'] == 'hr1'
    assert closed['closed_at']


# ─────────────────────────────────────────────────────────────────────────────
# 5. 重开
# ─────────────────────────────────────────────────────────────────────────────

def test_reopen_from_resolved_resets_fields_and_counts(env):
    case = _open(env)
    env['service'].resolve(case['id'], '已答复', actor='hr1',
                           close_code='accepted')
    reopened = env['service'].reopen(case['id'], '问题仍在', actor='emp1')
    assert reopened['status'] == 'in_progress'
    assert reopened['stage'] == 'in_progress'
    assert reopened['reopen_count'] == 1
    assert reopened['resolved_at'] is None
    assert reopened['close_code'] is None


def test_reopen_from_closed_goes_through_open(env):
    case = _open(env)
    env['service'].resolve(case['id'], '已答复', actor='hr1',
                           close_code='accepted')
    env['service'].close(case['id'], actor='hr1')
    reopened = env['service'].reopen(case['id'], '又出现了', actor='emp1')
    assert reopened['status'] == 'in_progress'
    assert reopened['reopen_count'] == 1
    assert reopened['closed_at'] is None


def test_reopen_window_and_limit(env):
    case = _open(env)
    env['service'].resolve(case['id'], '已答复', actor='hr1',
                           close_code='accepted')
    old = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d %H:%M:%S')
    env['ds'].execute('UPDATE cases SET resolved_at = ? WHERE id = ?',
                      [old, case['id']])
    with pytest.raises(HelpdeskServiceError) as exc:
        env['service'].reopen(case['id'], '超期', actor='emp1')
    assert exc.value.code == HELPDESK_REOPEN_WINDOW

    env['ds'].execute(
        'UPDATE cases SET resolved_at = ?, reopen_count = 3 WHERE id = ?',
        [datetime.now().strftime('%Y-%m-%d %H:%M:%S'), case['id']])
    with pytest.raises(HelpdeskServiceError) as exc:
        env['service'].reopen(case['id'], '次数超限', actor='emp1')
    assert exc.value.code == HELPDESK_REOPEN_LIMIT


# ─────────────────────────────────────────────────────────────────────────────
# 6. CSAT
# ─────────────────────────────────────────────────────────────────────────────

def test_csat_once_and_range(env):
    case = _open(env)
    env['service'].resolve(case['id'], '已答复', actor='hr1',
                           close_code='accepted')
    with pytest.raises(HelpdeskServiceError):
        env['service'].submit_csat(case['id'], 6, actor='emp1')
    submitted = env['service'].submit_csat(case['id'], 5, comment='很快',
                                           actor='emp1')
    assert submitted['csat_score'] == 5
    assert submitted['csat_submitted_at']
    with pytest.raises(HelpdeskServiceError) as exc:
        env['service'].submit_csat(case['id'], 4, actor='emp1')
    assert exc.value.code == HELPDESK_CSAT_DUPLICATE


def test_csat_requires_resolved_and_enabled(env):
    case = _open(env)
    with pytest.raises(HelpdeskServiceError):
        env['service'].submit_csat(case['id'], 5, actor='emp1')

    disabled = _open(env, case_type_code='HR_NO_CSAT', title='关闭 CSAT 的类型')
    env['service'].resolve(disabled['id'], '已答复', actor='hr1',
                           close_code='accepted')
    with pytest.raises(HelpdeskServiceError):
        env['service'].submit_csat(disabled['id'], 5, actor='emp1')


# ─────────────────────────────────────────────────────────────────────────────
# 7. 动作可用性
# ─────────────────────────────────────────────────────────────────────────────

def test_available_actions_follow_state(env):
    case = _open(env)
    actions = {item['code']: item for item in
               env['service'].available_actions(case['id'])}
    assert actions['claim']['enabled'] is True
    assert actions['helpdesk_close']['enabled'] is False

    env['service'].claim(case['id'], actor='hr1')
    actions = {item['code']: item for item in
               env['service'].available_actions(case['id'])}
    assert actions['claim']['enabled'] is False
    assert actions['helpdesk_resolve']['enabled'] is True

    env['service'].resolve(case['id'], '已答复', actor='hr1',
                           close_code='accepted')
    actions = {item['code']: item for item in
               env['service'].available_actions(case['id'])}
    assert actions['helpdesk_close']['enabled'] is True
    assert actions['helpdesk_reopen']['enabled'] is True
    assert actions['helpdesk_resolve']['enabled'] is False


# ─────────────────────────────────────────────────────────────────────────────
# 8. SLA 扫描（T3：超期通知去重 / 挂起不提醒 / 自动关闭 / CSAT 邀请）
# ─────────────────────────────────────────────────────────────────────────────

def test_scan_sla_notifies_overdue_once_and_respects_hold(env):
    case = _open(env)
    held = _open(env, title='挂起工单')
    past = '2026-12-01 10:00:00'
    now = '2026-12-01 12:00:00'
    env['ds'].execute(
        'UPDATE cases SET first_response_due_at = ?, due_at = ? WHERE id IN (?, ?)',
        [past, past, case['id'], held['id']])
    insert(env['ds'], 'holds', object_type='case', record_id=held['id'],
           rule_key='manual', applied_at='2026-12-01 09:00:00', tenant_id=1)

    result = env['service'].scan_sla(now=now)
    assert result['first_response_overdue'] == [case['id']]
    assert result['resolution_overdue'] == [case['id']]

    rows = env['ds'].query(
        "SELECT dedupe_key, entity_id FROM event_outbox "
        "WHERE event_name = 'case.overdue' ORDER BY id")
    assert [r['dedupe_key'] for r in rows] == [
        'case:{0}:first_response'.format(case['id']),
        'case:{0}:resolution'.format(case['id']),
    ]
    assert all(r['entity_id'] == case['id'] for r in rows)

    again = env['service'].scan_sla(now=now)
    assert again['first_response_overdue'] == []
    assert again['resolution_overdue'] == []
    assert len(env['ds'].query(
        "SELECT id FROM event_outbox WHERE event_name = 'case.overdue'")) == 2


def test_scan_sla_auto_closes_and_invites_csat_once(env):
    case = _open(env)
    env['service'].resolve(case['id'], '已答复', actor='hr1',
                           close_code='accepted')
    old = (datetime.now() - timedelta(days=8)).strftime('%Y-%m-%d %H:%M:%S')
    env['ds'].execute('UPDATE cases SET resolved_at = ? WHERE id = ?',
                      [old, case['id']])

    result = env['service'].scan_sla()
    assert result['auto_closed'] == [case['id']]
    assert result['csat_invited'] == [case['id']]
    assert _row(env, case['id'])['status'] == 'closed'

    again = env['service'].scan_sla()
    assert again['auto_closed'] == []
    assert again['csat_invited'] == []
    csat_rows = env['ds'].query(
        "SELECT dedupe_key FROM event_outbox WHERE event_name = 'case.csat_invited'")
    assert [r['dedupe_key'] for r in csat_rows] == [
        'case:{0}:csat'.format(case['id'])]


def test_scan_sla_csat_invite_waits_a_day_and_skips_disabled_or_submitted(env):
    fresh = _open(env, title='刚解决')
    env['service'].resolve(fresh['id'], '已答复', actor='hr1',
                           close_code='accepted')
    disabled = _open(env, case_type_code='HR_NO_CSAT', title='关闭 CSAT')
    env['service'].resolve(disabled['id'], '已答复', actor='hr1',
                           close_code='accepted')
    submitted = _open(env, title='已评价')
    env['service'].resolve(submitted['id'], '已答复', actor='hr1',
                           close_code='accepted')
    env['service'].submit_csat(submitted['id'], 5, actor='emp1')

    old = (datetime.now() - timedelta(days=2)).strftime('%Y-%m-%d %H:%M:%S')
    env['ds'].execute(
        'UPDATE cases SET resolved_at = ? WHERE id IN (?, ?)',
        [old, disabled['id'], submitted['id']])

    result = env['service'].scan_sla()
    assert result['csat_invited'] == []
    assert len(env['ds'].query(
        "SELECT id FROM event_outbox WHERE event_name = 'case.csat_invited'")) == 0
