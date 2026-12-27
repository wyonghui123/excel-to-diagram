# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 播种组织 / 岗位 / 币种等招聘前置数据（真实迁移库，无业务服务可用）
"""B2 招聘 ATS 测试公共装置。

一套最小前置数据（组织 / 用户 / 岗位 / 币种）+ 三级工厂：
需求（可直接 OPEN）→ 候选人 → 申请 → 面试 → Offer。
"""

import pytest

from meta.core.state_action import apply_state
from meta.core.task_idempotency import ensure_idempotency_table
from meta.services.offer_service import (
    issue_offer,
    mark_issued,
    revise_offer,
    submit_offer,
)
from meta.services.recruiting_service import (
    create_application,
    create_requisition,
    register_candidate,
    schedule_interview,
    submit_requisition,
)

ORG_ID = 9101
USER_ID = 9101
INTERVIEWER_ID = 9102
PANEL_ID = 9103
POSITION_ID = 9101
CURRENCY_ID = 9101


@pytest.fixture(autouse=True)
def _instance_code(monkeypatch):
    """招聘域写路径走 ds.insert → _stamp_uid → new_uid，需要实例代码盖章。

    uid 盖章每次读 INSTANCE_CODE env（uid._instance_code，缺失即 UidError），
    本套件此前未设置导致 8 例 UidError；与其他套件惯例一致（SZ01）。
    """
    monkeypatch.setenv('INSTANCE_CODE', 'SZ01')


@pytest.fixture
def recruiting_seed(db):
    conn = db.conn
    conn.execute(
        "INSERT OR IGNORE INTO orgs (id, code, name, org_type, status, tenant_id) "
        "VALUES (?, 'ORG-B2-REC', 'B2 招聘测试组织', 'department', 'active', 1)",
        (ORG_ID,))
    conn.execute(
        "INSERT OR IGNORE INTO users (id, username, email, display_name, status, tenant_id) "
        "VALUES (?, 'b2.rec.tester', 'b2.rec.tester@example.com', 'B2 招聘测试员', 'active', 1)",
        (USER_ID,))
    conn.execute(
        "INSERT OR IGNORE INTO users (id, username, email, display_name, status, tenant_id) "
        "VALUES (?, 'b2.rec.interviewer', 'b2.rec.iv@example.com', 'B2 面试官', 'active', 1)",
        (INTERVIEWER_ID,))
    conn.execute(
        "INSERT OR IGNORE INTO users (id, username, email, display_name, status, tenant_id) "
        "VALUES (?, 'b2.rec.panel', 'b2.rec.panel@example.com', 'B2 面试委员', 'active', 1)",
        (PANEL_ID,))
    # hire() 走 org_unit 表（与 orgs 并存），security_org_id 必须非空。
    # [P2 批 109] legal_entity_id 必须指向 orgs 中真实存在的行：hire() 的
    # OD-P1 兼容投影写 employees.org_id = legal（FK → orgs.id），此前硬编码 1
    # 而本库 orgs 只有 ORG_ID → INSERT 报 FOREIGN KEY constraint failed。
    conn.execute(
        "INSERT OR IGNORE INTO org_unit (id, code, name, org_type, parent_id, "
        "legal_entity_id, security_org_id, status, tenant_id) "
        "VALUES (?, 'ORG-B2-REC', 'B2 招聘测试组织', 'department', NULL, ?, ?, 'active', 1)",
        (ORG_ID, ORG_ID, ORG_ID))
    conn.execute(
        "INSERT OR IGNORE INTO position (id, code, title, org_unit_id, fte_capacity, "
        "headcount_limit, hiring_status, status, tenant_id) "
        "VALUES (?, 'POS-B2-REC', '后端工程师', ?, 1.0, 5, 'open', 'active', 1)",
        (POSITION_ID, ORG_ID))
    conn.execute(
        "INSERT OR IGNORE INTO currencies (id, code, name, status, tenant_id) "
        "VALUES (?, 'B2C', 'B2 测试币种', 'active', 1)",
        (CURRENCY_ID,))
    # hire() 事件走平台 outbox（不在 generated_schema），测试库补建
    conn.execute(
        "CREATE TABLE IF NOT EXISTS event_outbox ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL, "
        "event_name TEXT NOT NULL, source_app TEXT NOT NULL, entity TEXT NOT NULL, "
        "entity_id INTEGER, payload TEXT NOT NULL DEFAULT '{}', "
        "status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0, "
        "last_error TEXT NOT NULL DEFAULT '', transaction_id TEXT NOT NULL DEFAULT '', "
        "created_at TEXT NOT NULL, delivered_at TEXT, dedupe_key TEXT, "
        "next_retry_at TEXT, dead_at TEXT)")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_outbox_dedupe "
        "ON event_outbox (dedupe_key) WHERE dedupe_key IS NOT NULL")
    conn.commit()

    # hire() 走 begin_request，幂等表不在 generated_schema（属平台迁移），测试库补建
    ensure_idempotency_table(db.ds)

    return {'org_id': ORG_ID, 'user_id': USER_ID,
            'position_id': POSITION_ID, 'currency_id': CURRENCY_ID,
            'interviewer_id': INTERVIEWER_ID, 'panel_id': PANEL_ID}


@pytest.fixture
def make_requisition(db, recruiting_seed):
    def _make(*, open_status=True, submit=True, approve=True, **overrides):
        payload = {
            'job_title': '后端工程师',
            'org_unit_id': recruiting_seed['org_id'],
            'position_id': recruiting_seed['position_id'],
            'requester_id': recruiting_seed['user_id'],
            'headcount_planned': 2,
            'budgeted_fte': 1.0,
            'target_start_date': '2026-02-01',
        }
        payload.update(overrides)
        requisition_id = create_requisition(db.ds, payload)['id']
        if submit:
            submit_requisition(db.ds, requisition_id, actor_id=recruiting_seed['user_id'])
        if submit and approve:
            apply_state(db.ds, 'recruiting_requisition', 'recruiting_requisitions',
                        'approve', requisition_id)
        return requisition_id
    return _make


@pytest.fixture
def make_candidate(db):
    _seq = {'n': 0}

    def _make(*, phone=None, name='张三', **overrides):
        _seq['n'] += 1
        payload = {
            'name': name,
            'phone': phone or '1380000%04d' % _seq['n'],
            'source_channel': 'REFERRAL',
            'email': 'cand%d@example.com' % _seq['n'],
        }
        payload.update(overrides)
        return register_candidate(db.ds, payload)
    return _make


@pytest.fixture
def make_application(db, make_requisition, make_candidate):
    def _make(*, requisition_id=None, candidate_id=None, **overrides):
        requisition_id = requisition_id or make_requisition()
        candidate_id = candidate_id or make_candidate()['id']
        payload = {'candidate_id': candidate_id, 'requisition_id': requisition_id}
        payload.update(overrides)
        return create_application(db.ds, payload)
    return _make


@pytest.fixture
def make_offer(db, recruiting_seed, make_application):
    def _make(*, application_id=None, base_salary=20000.0, **overrides):
        payload = {
            'application_id': application_id or make_application()['id'],
            'base_salary': base_salary,
            'currency_id': recruiting_seed['currency_id'],
            'proposed_start_date': '2026-03-01',
            'expires_on': '2026-12-31',
        }
        payload.update(overrides)
        return issue_offer(db.ds, **payload)
    return _make


@pytest.fixture
def make_issued_offer(db, make_offer):
    def _make(*, approve=True, **overrides):
        created = make_offer(**overrides)
        submit_offer(db.ds, created['offer_id'], actor='b2.tester')
        if approve:
            apply_state(db.ds, 'offer', 'offers', 'approve', created['offer_id'])
            mark_issued(db.ds, created['offer_id'], actor='b2.tester')
        return created
    return _make


@pytest.fixture
def recruiting_demo_seed(db, recruiting_seed, make_requisition, make_candidate,
                         make_application, make_offer):
    """§6.3 演示种子：1 OPEN + 1 POOL 需求 / 3 候选人 / 2 申请 /
    1 场 3 人 panel 面试 / 1 个 ISSUED Offer（rev2，含 1 条改薪修订）。"""
    open_requisition = make_requisition()
    pool_requisition = make_requisition(requisition_type='POOL',
                                        headcount_planned=3)

    candidates = [
        make_candidate(name='陈一鸣', source_channel='REFERRAL'),
        make_candidate(name='李明', source_channel='JOB_BOARD'),
        make_candidate(name='王芳', source_channel='CAMPUS',
                       consent_scope='FUTURE_OK', recontact_allowed=1,
                       consent_reference='CRM-2026-001'),
    ]

    interview_application = make_application(requisition_id=open_requisition,
                                             candidate_id=candidates[0]['id'])
    interview = schedule_interview(db.ds, {
        'application_id': interview_application['id'],
        'mode': 'ONSITE',
        'scheduled_start': '2026-12-20 14:00:00',
        'scheduled_end': '2026-12-20 15:00:00',
        'interviewer_id': recruiting_seed['user_id'],
        'participant_ids': [INTERVIEWER_ID, PANEL_ID],
    })

    offer_application = make_application(requisition_id=open_requisition,
                                         candidate_id=candidates[1]['id'])
    offer = make_offer(application_id=offer_application['id'], base_salary=20000)
    revise_offer(db.ds, offer['offer_id'],
                 changes={'base_salary': 22000}, change_reason='候选人议薪')
    apply_state(db.ds, 'offer', 'offers', 'approve', offer['offer_id'])
    mark_issued(db.ds, offer['offer_id'], actor='b2.tester')

    return {
        'open_requisition': open_requisition,
        'pool_requisition': pool_requisition,
        'candidates': candidates,
        'interview_application': interview_application,
        'interview': interview,
        'offer_application': offer_application,
        'offer': offer,
    }