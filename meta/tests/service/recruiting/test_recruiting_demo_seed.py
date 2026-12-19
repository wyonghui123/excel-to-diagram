# -*- coding: utf-8 -*-
import pytest
"""§6.3 演示种子形状（dev/test fixture，不写死在迁移里）。"""

import json


def test_demo_requisitions_open_and_pool(db, recruiting_demo_seed):
    rows = {row['id']: row for row in db.ds.query(
        'SELECT * FROM recruiting_requisitions')}
    assert len(rows) == 2

    opened = rows[recruiting_demo_seed['open_requisition']]
    assert opened['status'] == 'OPEN'
    assert opened['requisition_type'] == 'NEW'

    pool = rows[recruiting_demo_seed['pool_requisition']]
    assert pool['status'] == 'OPEN'
    assert pool['requisition_type'] == 'POOL'


def test_demo_candidates_cover_three_channels(db, recruiting_demo_seed):
    channels = {row['source_channel'] for row in db.ds.query(
        'SELECT source_channel FROM candidates')}
    assert {'REFERRAL', 'JOB_BOARD', 'CAMPUS'} <= channels

    future_ok = [row for row in db.ds.query('SELECT * FROM candidates')
                 if row['consent_scope'] == 'FUTURE_OK']
    assert len(future_ok) == 1
    assert future_ok[0]['recontact_allowed'] == 1
    assert future_ok[0]['consent_reference'] == 'CRM-2026-001'


def test_demo_applications_sit_in_interview_and_offer(db, recruiting_demo_seed):
    interview_row = db.ds.query('SELECT * FROM job_applications WHERE id = ?',
                                [recruiting_demo_seed['interview_application']['id']])[0]
    offer_row = db.ds.query('SELECT * FROM job_applications WHERE id = ?',
                            [recruiting_demo_seed['offer_application']['id']])[0]
    assert interview_row['stage'] == 'INTERVIEW'
    assert offer_row['stage'] == 'OFFER'


def test_demo_interview_has_three_person_panel(db, recruiting_demo_seed,
                                               recruiting_seed):
    interview = db.ds.query('SELECT * FROM interviews WHERE id = ?',
                            [recruiting_demo_seed['interview']['id']])[0]
    assert interview['interviewer_id'] == recruiting_seed['user_id']

    participants = db.ds.query(
        'SELECT * FROM interview_participants WHERE interview_id = ? '
        'ORDER BY id', [interview['id']])
    assert len(participants) == 2
    assert {row['interviewer_id'] for row in participants} == {
        recruiting_seed['interviewer_id'], recruiting_seed['panel_id']}
    assert all(row['role'] == 'PANEL' for row in participants)
    assert all(row['role'] != 'LEAD' for row in participants)


def test_demo_offer_issued_at_revision_two(db, recruiting_demo_seed):
    offer = db.ds.query('SELECT * FROM offers WHERE id = ?',
                        [recruiting_demo_seed['offer']['offer_id']])[0]
    assert offer['status'] == 'ISSUED'
    assert offer['current_revision_no'] == 2
    assert offer['issued_at']

    revisions = db.ds.query(
        'SELECT * FROM offer_revisions WHERE offer_id = ? ORDER BY revision_no',
        [offer['id']])
    assert [row['revision_no'] for row in revisions] == [1, 2]
    assert json.loads(revisions[0]['snapshot_json'])['base_salary'] == 20000
    assert json.loads(revisions[1]['snapshot_json'])['base_salary'] == 22000
    assert revisions[1]['change_reason'] == '候选人议薪'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
