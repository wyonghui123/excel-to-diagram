# ALLOW_RAW_SQL: T8 委托动作测试直插 cases / case_types / case_actions 等事实表并校验台账与审批任务
# -*- coding: utf-8 -*-
"""Spec 1 T8：工作台委托动作（case_action 台账 / 审批阈值门禁 / dedupe 幂等 / API）。"""
from __future__ import annotations

import json

import pytest
from flask import Flask

from meta.api.cs_workbench_api import (
    cs_workbench_bp,
    init_cs_workbench_api,
)
from meta.services.auth_middleware import token_blacklist_service
from meta.services.helpdesk import HelpdeskService
from meta.services.omni_cs_action_service import (
    ACTION_DEFS,
    CsActionError,
    CsActionService,
)
from meta.services.token_service import TokenService
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit

AUTH = {'HTTP_AUTHORIZATION': 'Bearer cs-action-token'}

TABLES = [
    'cases', 'case_types', 'case_lines', 'case_actions', 'case_messages',
    'case_evidence', 'tasks', 'audit_logs',
]

CS_CONFIG = {
    'first_response_hours': 2,
    'close_after_days': 7,
    'reopen_days': 7,
    'csat_enabled': True,
    'close_codes': ['answered', 'transferred', 'no_response'],
    'kb_category': 'CUSTOMER_SERVICE',
    'reply_templates': [],
    'work_calendar': 'MON_FRI_9_18',
    'allowed_actions': [
        'claim', 'assign', 'escalate', 'helpdesk_resolve',
        'helpdesk_close', 'helpdesk_reopen',
    ],
}


class FakeOmni:
    """售后域委托替身：记录调用并返回固定结果。"""

    def __init__(self):
        self.calls = []

    def request_refund(self, case_id, payload, actor=''):
        self.calls.append(['request_refund', case_id, dict(payload), actor])
        return {'case_id': case_id, 'refund_seq': payload.get('refund_seq') or 1,
                'status': 'requested'}

    def approve_after_sale(self, case_id, payload, actor=''):
        self.calls.append(['approve_after_sale', case_id, dict(payload), actor])
        return {'case_id': case_id, 'status': 'approved'}

    def reject_after_sale(self, case_id, payload, actor=''):
        self.calls.append(['reject_after_sale', case_id, dict(payload), actor])
        return {'case_id': case_id, 'status': 'rejected'}

    def inspect_after_sale(self, case_id, payload, actor=''):
        self.calls.append(['inspect_after_sale', case_id, dict(payload), actor])
        return {'case_id': case_id, 'status': 'inspected'}

    def assign_disposition(self, case_id, payload, actor=''):
        self.calls.append(['assign_disposition', case_id, dict(payload), actor])
        return {'case_id': case_id, 'status': 'disposed'}


def _seed(conn):
    conn.execute(
        'INSERT INTO case_types (id, code, name, domain, '
        'source_object_types, stages, allowed_action_codes, config, '
        'tenant_id) VALUES (10, ?, ?, ?, ?, ?, ?, ?, 1)',
        ('cs_inquiry', '客服咨询', 'ecommerce',
         json.dumps(['manual', 'sales_order']),
         json.dumps(['triage', 'assigned', 'in_progress',
                     'waiting_employee', 'resolved']),
         json.dumps([]), json.dumps(CS_CONFIG)))
    for case_id, case_no, status in (
            (1, 'CS-A001', 'open'),
            (2, 'CS-A002', 'open'),
            (3, 'CS-A003', 'in_progress')):
        conn.execute(
            'INSERT INTO cases (id, case_no, case_type_id, case_type_code, '
            'source_object_type, source_object_id, channel, title, status, '
            'stage, severity, owner_user_id, org_id, detected_at, opened_at, '
            'opened_by, doc_version, created_at, created_by, updated_at, '
            'updated_by, tenant_id) '
            "VALUES (?, ?, 10, 'cs_inquiry', 'manual', ?, 'AGENT', ?, "
            "?, 'triage', 'minor', ?, 1, '2026-12-17 09:00:00', "
            "'2026-12-17 09:00:00', 'customer', 1, '2026-12-17 09:00:00', "
            "'customer', '2026-12-17 09:00:00', 'customer', 1)",
            (case_id, case_no, 'SRC-%d' % case_id, '工单 %s' % case_no, status,
             'u0' if case_id == 3 else None))
    conn.execute(
        "UPDATE cases SET first_response_due_at = '2099-01-01 00:00:00', "
        "due_at = '2099-01-01 00:00:00' WHERE id IN (1, 2, 3)")


def _conn():
    from meta.core import event_outbox as _event_outbox

    conn = new_compat_conn('cs_actions.db')
    create_tables(conn, TABLES)
    conn.execute(_event_outbox.OUTBOX_DDL)
    for sql in (_event_outbox.OUTBOX_INDEX_DDL,
                _event_outbox.OUTBOX_DEDUPE_INDEX_DDL,
                _event_outbox.OUTBOX_PENDING_INDEX_DDL):
        conn.execute(sql)
    _seed(conn)
    return conn


@pytest.fixture
def env():
    conn = _conn()
    fake = FakeOmni()
    ds = MemDataSource(conn)
    svc = CsActionService(ds, helpdesk=HelpdeskService(ds), omni=fake)
    yield svc, fake, conn, ds
    conn.close()


# ─────────────────────────────────────────────────────────────────────────────
# 1. 动作矩阵 / 权限 / 台账
# ─────────────────────────────────────────────────────────────────────────────

def test_action_matrix_covers_spec_actions():
    required = {
        'reply', 'internal_note', 'claim', 'assign', 'escalate', 'resolve',
        'close', 'reopen', 'submit_after_sale', 'approve_after_sale',
        'reject_after_sale', 'inspect', 'request_refund', 'refund_adjust',
        'manual_refund', 'disposition', 'submit_evidence', 'negotiate',
        'compensate',
    }
    assert required <= set(ACTION_DEFS)
    assert ACTION_DEFS['compensate']['approval'] == 'threshold'
    assert ACTION_DEFS['compensate']['permission'] == 'cs_compensate'
    assert ACTION_DEFS['refund_adjust']['approval'] == 'always'
    assert ACTION_DEFS['manual_refund']['approval'] == 'always'
    assert ACTION_DEFS['request_refund']['approval'] == 'threshold'
    for definition in ACTION_DEFS.values():
        assert definition['permission']
        assert definition['group'] in ('helpdesk', 'after_sale')


def test_unknown_action_and_permission_denied(env):
    svc, _fake, _conn, _ds = env
    with pytest.raises(CsActionError) as exc:
        svc.submit_action(1, 'no_such_action', actor='u1')
    assert exc.value.code == 'CS_ACTION_UNKNOWN'
    assert exc.value.status == 400

    with pytest.raises(CsActionError) as exc:
        svc.submit_action(
            1, 'reply', {'body': 'hi'}, actor='u1',
            permissions=['cs_case:claim'])
    assert exc.value.code == 'CS_ACTION_FORBIDDEN'
    assert exc.value.status == 403
    assert svc.list_actions(1) == []


# ─────────────────────────────────────────────────────────────────────────────
# 2. 客服动作：真实委托 HelpdeskService + 台账 + 幂等
# ─────────────────────────────────────────────────────────────────────────────

def test_reply_and_claim_delegate_and_write_ledger(env):
    svc, _fake, conn, _ds = env
    result = svc.submit_action(
        1, 'reply', {'body': '您好，已为您处理', 'dedupe_key': 'reply-1'},
        actor='agent1', permissions=['cs_case:reply'])
    assert result['executed'] is True
    assert result['approval_required'] is False
    action = result['action']
    assert action['action_code'] == 'reply'
    assert action['status'] == 'executed'
    assert action['dedupe_key'] == 'reply-1'
    assert action['executed_by'] == 'agent1'
    assert action['external_ref']

    cursor = conn.execute('SELECT * FROM cases WHERE id = 1')
    columns = [item[0] for item in cursor.description]
    case = dict(zip(columns, cursor.fetchone()))
    assert case['status'] == 'in_progress'
    assert case['first_responded_at']
    messages = conn.execute(
        'SELECT body, visibility FROM case_messages WHERE case_id = 1').fetchall()
    assert ('您好，已为您处理', 'PUBLIC') in messages

    # 幂等：同 dedupe_key 重复调用不二次执行
    again = svc.submit_action(
        1, 'reply', {'body': '您好，已为您处理', 'dedupe_key': 'reply-1'},
        actor='agent1', permissions=['cs_case:reply'])
    assert again['idempotent'] is True
    assert again['action']['id'] == action['id']
    assert conn.execute(
        'SELECT COUNT(*) FROM case_actions WHERE case_id = 1').fetchone()[0] == 1
    assert conn.execute(
        'SELECT COUNT(*) FROM case_messages WHERE case_id = 1').fetchone()[0] == 1

    # 认领动作（无 owner 的开放工单）
    claimed = svc.submit_action(
        2, 'claim', {'dedupe_key': 'claim-2'}, actor='agent2',
        permissions=['cs_case:claim'])
    assert claimed['executed'] is True
    owner = conn.execute(
        'SELECT owner_user_id FROM cases WHERE id = 2').fetchone()[0]
    assert owner == 'agent2'
    assert claimed['action']['action_code'] == 'claim'


def test_evidence_action_delegates_case_evidence(env):
    svc, _fake, conn, _ds = env
    result = svc.submit_action(
        1, 'submit_evidence', {
            'scene': 'complaint', 'evidence_type': 'TEXT',
            'content': '客户聊天截图', 'submitted_by_type': 'AGENT',
            'dedupe_key': 'ev-1',
        }, actor='agent1', permissions=['cs_evidence:submit'])
    assert result['executed'] is True
    assert conn.execute(
        'SELECT COUNT(*) FROM case_evidence WHERE case_id = 1'
    ).fetchone()[0] == 1
    assert result['action']['status'] == 'executed'


# ─────────────────────────────────────────────────────────────────────────────
# 3. 审批阈值参数化：调价 / 手工退款恒需审批；退款申请超阈需审批
# ─────────────────────────────────────────────────────────────────────────────

def test_refund_adjust_always_requires_approval_and_is_blocked_until_approved(env):
    svc, fake, conn, _ds = env
    result = svc.submit_action(
        3, 'refund_adjust', {
            'amount': 20, 'reason_code': 'goodwill',
            'dedupe_key': 'adj-1',
        }, actor='agent1', permissions=['*'])
    assert result['approval_required'] is True
    assert result['executed'] is False
    action = result['action']
    assert action['status'] == 'approval_pending'
    assert action['approval_required'] == 1
    assert action['approval_task_id']
    assert fake.calls == []
    task = conn.execute(
        'SELECT * FROM tasks WHERE id = ?', (action['approval_task_id'],)
    ).fetchone()
    assert task is not None

    # 幂等：同 dedupe_key 再次提交不会新建动作 / 新审批任务
    again = svc.submit_action(
        3, 'refund_adjust', {
            'amount': 20, 'reason_code': 'goodwill', 'dedupe_key': 'adj-1',
        }, actor='agent1', permissions=['*'])
    assert again['idempotent'] is True
    assert again['action']['id'] == action['id']
    assert conn.execute(
        'SELECT COUNT(*) FROM case_actions WHERE case_id = 3'
    ).fetchone()[0] == 1

    # 未审批通过 → 不可执行
    with pytest.raises(CsActionError) as exc:
        svc.execute_approved(
            action['id'], {'amount': 20}, actor='agent1', permissions=['*'])
    assert exc.value.code == 'CS_ACTION_APPROVAL_PENDING'
    assert exc.value.status == 409
    assert fake.calls == []

    # 审批权限缺失 → 403
    with pytest.raises(CsActionError) as exc:
        svc.approve_action(
            action['id'], actor='sup', permissions=['cs_case:reply'])
    assert exc.value.code == 'CS_ACTION_FORBIDDEN'

    approved = svc.approve_action(
        action['id'], actor='sup', comment='ok',
        permissions=['cs_workbench:approve'])
    assert approved['status'] == 'approved'
    assert approved['decided_by'] == 'sup'
    with pytest.raises(CsActionError) as exc:
        svc.approve_action(action['id'], actor='sup', permissions=['*'])
    assert exc.value.code == 'CS_ACTION_STATE_INVALID'

    executed = svc.execute_approved(
        action['id'], {'amount': 18, 'refund_seq': 7}, actor='agent1',
        permissions=['*'])
    assert executed['status'] == 'executed'
    assert len(fake.calls) == 1
    method, case_id, payload, actor = fake.calls[0]
    assert (method, case_id, actor) == ('request_refund', 3, 'agent1')
    assert payload['mode'] == 'manual'
    assert payload['adjustment'] is True
    assert payload['amount'] == 18
    # 已执行的动作重复执行幂等返回
    assert svc.execute_approved(action['id'], {}, actor='agent1',
                                permissions=['*'])['status'] == 'executed'
    assert len(fake.calls) == 1


def test_manual_refund_rejected_cannot_execute(env):
    svc, fake, _conn, _ds = env
    submitted = svc.submit_action(
        3, 'manual_refund', {'amount': 50, 'dedupe_key': 'mr-1'},
        actor='agent1', permissions=['*'])
    action_id = submitted['action']['id']
    assert submitted['action']['status'] == 'approval_pending'
    rejected = svc.reject_action(
        action_id, actor='sup', comment='no', permissions=['*'])
    assert rejected['status'] == 'rejected'
    with pytest.raises(CsActionError) as exc:
        svc.execute_approved(action_id, {'amount': 50}, actor='agent1',
                             permissions=['*'])
    assert exc.value.code == 'CS_ACTION_STATE_INVALID'
    assert fake.calls == []


def test_refund_request_threshold_uses_parameter(env, monkeypatch):
    svc, fake, _conn, _ds = env
    monkeypatch.setattr(
        'meta.services.omni_cs_action_service.read_parameter',
        lambda ds, code, default=None, **kwargs: 500)

    # 未超阈（≤500）→ 无需审批直接执行
    under = svc.submit_action(
        3, 'request_refund', {'amount': 500, 'dedupe_key': 'rf-small'},
        actor='agent1', permissions=['*'])
    assert under['approval_required'] is False
    assert under['executed'] is True
    assert under['action']['status'] == 'executed'
    assert len(fake.calls) == 1

    # 超阈（>500）→ 挂审批，不执行
    over = svc.submit_action(
        3, 'request_refund', {'amount': 500.01, 'dedupe_key': 'rf-big'},
        actor='agent1', permissions=['*'])
    assert over['approval_required'] is True
    assert over['action']['status'] == 'approval_pending'
    assert len(fake.calls) == 1


# ─────────────────────────────────────────────────────────────────────────────
# 4. HTTP API（动作 / 台账 / 审批状态机）
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def api(monkeypatch):
    conn = _conn()
    ds = MemDataSource(conn)
    state = {'user': {
        'user_id': 1, 'id': 1, 'username': 'cs_agent',
        'permissions': ['cs_case:reply', 'cs_evidence:submit',
                        'cs_workbench:view', 'cs_workbench:approve'],
        'token_version': 0,
    }}
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: dict(state['user'])))
    monkeypatch.setattr(
        token_blacklist_service, 'is_blacklisted', lambda token: False)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_cs_workbench_api(ds)
    app.register_blueprint(cs_workbench_bp)
    http = app.test_client()
    http.environ_base.update(AUTH)
    yield http, state, conn
    conn.close()


def test_api_action_and_ledger(api):
    http, state, _conn = api
    resp = http.post(
        '/api/v1/cs/workbench/cases/1/actions/reply',
        json={'body': 'API 回复', 'dedupe_key': 'api-reply-1'})
    assert resp.status_code == 200
    data = resp.get_json()['data']
    assert data['executed'] is True
    assert data['action']['action_code'] == 'reply'

    # 重复同 dedupe_key → 幂等
    again = http.post(
        '/api/v1/cs/workbench/cases/1/actions/reply',
        json={'body': 'API 回复', 'dedupe_key': 'api-reply-1'})
    assert again.get_json()['data']['idempotent'] is True

    ledger = http.get('/api/v1/cs/workbench/cases/1/actions')
    assert ledger.status_code == 200
    items = ledger.get_json()['data']['items']
    assert len(items) == 1
    assert items[0]['action_code'] == 'reply'

    # 权限不足 → 403
    denied = http.post(
        '/api/v1/cs/workbench/cases/2/actions/claim',
        json={'dedupe_key': 'api-claim-2'})
    assert denied.status_code == 403
    assert denied.get_json()['code'] == 'CS_ACTION_FORBIDDEN'

    # 未登录 → 401
    anonymous = Flask(__name__)
    init_cs_workbench_api(MemDataSource(_conn))
    anonymous.register_blueprint(cs_workbench_bp)
    anon = anonymous.test_client()
    assert anon.post(
        '/api/v1/cs/workbench/cases/1/actions/reply',
        json={'body': 'x'}).status_code == 401


def test_api_approval_state_machine(api):
    http, state, _conn = api
    # 客服（无退款调价权限）提交 → 403
    denied = http.post(
        '/api/v1/cs/workbench/cases/3/actions/refund_adjust',
        json={'amount': 30, 'dedupe_key': 'api-adj-denied'})
    assert denied.status_code == 403

    state['user']['permissions'].append('cs_after_sale:refund_adjust')
    created = http.post(
        '/api/v1/cs/workbench/cases/3/actions/refund_adjust',
        json={'amount': 30, 'dedupe_key': 'api-adj-1'})
    assert created.status_code == 200
    action = created.get_json()['data']['action']
    assert action['status'] == 'approval_pending'
    assert action['approval_task_id']

    # 未审批 → 执行 409
    blocked = http.post(
        '/api/v1/cs/workbench/case-actions/%s/execute' % action['id'],
        json={'amount': 30, 'payload': {'amount': 30}})
    assert blocked.status_code == 409
    assert blocked.get_json()['code'] == 'CS_ACTION_APPROVAL_PENDING'

    # 审批通过 → approved
    approved = http.post(
        '/api/v1/cs/workbench/case-actions/%s/approve' % action['id'],
        json={'comment': '同意'})
    assert approved.status_code == 200
    assert approved.get_json()['data']['status'] == 'approved'

    # 无审批权限 → 403
    state['user']['permissions'] = ['cs_workbench:view']
    denied_approve = http.post(
        '/api/v1/cs/workbench/case-actions/%s/approve' % action['id'],
        json={})
    assert denied_approve.status_code == 403


def test_compensate_action_threshold_and_delegate(env, monkeypatch):
    svc, fake, _conn, ds = env

    class FakeOrderFlow:
        def __init__(self):
            self.calls = []

        def request_compensation(self, sales_order_id, **kwargs):
            self.calls.append((sales_order_id, kwargs))
            return {'status': 'applied', 'sales_order_id': sales_order_id}

    order_flow = FakeOrderFlow()
    svc._order_flow = order_flow
    monkeypatch.setattr(
        'meta.services.omni_cs_action_service.read_parameter',
        lambda ds_, code, default: 500.0 if code.endswith(
            'compensation_approval_amount') else default)
    # 超阈：挂审批，不执行
    pending = svc.submit_action(
        1, 'compensate',
        {'sales_order_id': 100, 'amount': 800, 'compensation_type': 'coupon',
         'dedupe_key': 'comp-1'},
        actor='agent1', permissions=['cs_compensate'])
    assert pending['approval_required'] is True
    assert pending['executed'] is False
    assert order_flow.calls == []
    action_id = pending['action']['id']
    svc.approve_action(action_id, actor='sup', permissions=['cs_workbench:approve'])
    executed = svc.execute_approved(
        action_id, {'sales_order_id': 100, 'amount': 800,
                    'compensation_type': 'coupon'},
        actor='sup', permissions=['cs_compensate'])
    assert executed['status'] == 'executed'
    assert len(order_flow.calls) == 1
    assert order_flow.calls[0][0] == 100
    assert order_flow.calls[0][1]['compensation_type'] == 'coupon'
    # 未超阈：直接执行
    direct = svc.submit_action(
        2, 'compensate',
        {'sales_order_id': 101, 'amount': 100, 'dedupe_key': 'comp-2'},
        actor='agent1', permissions=['cs_compensate'])
    assert direct['executed'] is True
    assert len(order_flow.calls) == 2


def test_helpdesk_action_whitelist_and_close_code(env):
    svc, _fake, _conn, _ds = env
    _conn.execute(
        'UPDATE case_types SET config = ? WHERE id = 10',
        (json.dumps(dict(CS_CONFIG, allowed_actions=['claim'])),))
    with pytest.raises(CsActionError) as exc:
        svc.submit_action(1, 'assign', {'owner_user_id': 'u9'},
                          actor='agent1', permissions=['cs_case:assign'])
    assert exc.value.code == 'CS_ACTION_NOT_ALLOWED'
    assert exc.value.status == 422
    # 白名单内动作仍可执行
    claimed = svc.submit_action(
        1, 'claim', {'dedupe_key': 'wl-claim'}, actor='agent1',
        permissions=['cs_case:claim'])
    assert claimed['executed'] is True
    # 关闭必须提供合法 close_code
    _conn.execute(
        'UPDATE case_types SET config = ? WHERE id = 10',
        (json.dumps(CS_CONFIG),))
    _conn.execute(
        "UPDATE cases SET status = 'resolved', stage = 'resolved' WHERE id = 2")
    with pytest.raises(CsActionError) as exc:
        svc.submit_action(2, 'close', {}, actor='agent1',
                          permissions=['cs_case:close'])
    assert exc.value.code == 'CS_CASE_CLOSE_CODE_REQUIRED'
    with pytest.raises(CsActionError) as exc:
        svc.submit_action(2, 'close', {'close_code': 'bad'}, actor='agent1',
                          permissions=['cs_case:close'])
    assert exc.value.code == 'CS_CASE_CLOSE_CODE_INVALID'

# --- P2 PG 兼容（批 70）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
