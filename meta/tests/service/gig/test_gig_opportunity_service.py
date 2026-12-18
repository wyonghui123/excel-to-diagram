# -*- coding: utf-8 -*-
"""内部机会 / Gig 承接（HCM P2 §10 / §13）单元测试。"""
from datetime import date

import pytest

from meta.services import gig_assignment_service as gig
from meta.services import internal_opportunity_service as opp
from meta.tests.factories import hcm_p2_opportunity_fixture as fx
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
pytestmark = pytest.mark.unit

EVENT_OPP_CREATED = 'internal_opportunity.created'
EVENT_OPP_PUBLISHED = 'internal_opportunity.published'
EVENT_OPP_CLOSED = 'internal_opportunity.closed'
EVENT_GIG_ASSIGNED = 'gig_assignment.assigned'
EVENT_GIG_COMPLETED = 'gig_assignment.completed'
EVENT_GIG_CANCELLED = 'gig_assignment.cancelled'

TODAY = date(2026, 12, 7)


class _DS:
    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cursor = self.conn.execute(sql, params or [])
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, params or [])


@pytest.fixture()
def env():
    conn = _p2_mem_conn()
    fx.create_p2_schema(conn)
    fx.create_outbox(conn)
    yield conn, _DS(conn)
    conn.close()


def _create(ds, **overrides):
    data = {
        'title': '周末门店支持',
        'owner_party_id': 8001,
        'opportunity_type': 'gig',
        'slots': 1,
    }
    data.update(overrides)
    return opp.create_opportunity(ds, **data)


def _publish(ds, **overrides):
    created = _create(ds, **overrides)
    opp.publish_opportunity(ds, created['opportunity_id'])
    return created['opportunity_id']


def test_create_opportunity_normalizes_requirements(env):
    conn, ds = env
    created = _create(ds, required_skills=[
        {'skill_id': 2, 'min_level': 2},
        {'skill_id': 1, 'min_level': 3},
        {'skill_id': 1, 'min_level': 4},
    ], required_qualifications=['FORKLIFT', 'FORKLIFT'])

    assert created['status'] == 'draft'
    row = fx.fetch_rows(conn, 'internal_opportunities', 'id = ?',
                        [created['opportunity_id']])[0]
    assert row['required_skills'] == '[{"skill_id": 1, "min_level": 4}, {"skill_id": 2, "min_level": 2}]'
    assert row['required_qualifications'] == '["FORKLIFT"]'
    assert len(fx.fetch_outbox(conn, EVENT_OPP_CREATED)) == 1


def test_publish_and_close_are_idempotent(env):
    conn, ds = env
    created = _create(ds)
    oid = created['opportunity_id']

    assert opp.publish_opportunity(ds, oid)['changed'] is True
    assert opp.publish_opportunity(ds, oid)['changed'] is False
    assert opp.close_opportunity(ds, oid)['changed'] is True
    assert opp.close_opportunity(ds, oid)['changed'] is False

    row = fx.fetch_rows(conn, 'internal_opportunities', 'id = ?', [oid])[0]
    assert row['status'] == 'closed'
    assert len(fx.fetch_outbox(conn, EVENT_OPP_PUBLISHED)) == 1
    assert len(fx.fetch_outbox(conn, EVENT_OPP_CLOSED)) == 1


def test_close_rejects_draft(env):
    conn, ds = env
    created = _create(ds)
    with pytest.raises(opp.InternalOpportunityError) as exc:
        opp.close_opportunity(ds, created['opportunity_id'])
    assert exc.value.code == 'opportunity_not_published'


def test_match_candidates_ranks_by_score_and_skill_level(env):
    conn, ds = env
    oid = _publish(
        ds,
        required_skills=[{'skill_id': 1, 'min_level': 3},
                         {'skill_id': 2, 'min_level': 2}],
        required_qualifications=['FORKLIFT'])

    fx.seed_person_skill(conn, 1001, 1, level=4)
    fx.seed_person_skill(conn, 1001, 2, level=3)
    fx.seed_qualification(conn, 1001, 'FORKLIFT')
    fx.seed_person_skill(conn, 1002, 1, level=3)
    fx.seed_qualification(conn, 1002, 'FORKLIFT', expiry_date='2020-01-01')
    fx.seed_person_skill(conn, 1003, 1, level=2)
    conn.commit()

    results = opp.match_candidates(ds, oid, today=TODAY)

    assert [r['holder_party_id'] for r in results] == [1001, 1002, 1003]
    assert [r['match_score'] for r in results] == [100, 33, 0]
    assert results[1]['missing_skill_ids'] == [2]
    assert results[1]['missing_qualification_codes'] == ['FORKLIFT']
    assert results[2]['missing_skill_ids'] == [1, 2]


def test_match_candidates_without_requirements_returns_empty(env):
    conn, ds = env
    oid = _publish(ds, slots=2)
    fx.seed_person_skill(conn, 1001, 1)
    conn.commit()
    assert opp.match_candidates(ds, oid) == []


def test_assign_requires_published_and_respects_slots(env):
    conn, ds = env
    created = _create(ds, slots=1)

    with pytest.raises(gig.GigAssignmentError) as exc:
        gig.assign_gig(ds, opportunity_id=created['opportunity_id'],
                       assignee_party_id=1001)
    assert exc.value.code == 'opportunity_not_published'

    opp.publish_opportunity(ds, created['opportunity_id'])
    first = gig.assign_gig(ds, opportunity_id=created['opportunity_id'],
                           assignee_party_id=1001)
    second = gig.assign_gig(ds, opportunity_id=created['opportunity_id'],
                            assignee_party_id=1001)
    assert first['changed'] is True and first['status'] == 'active'
    assert second['changed'] is False
    assert len(fx.fetch_outbox(conn, EVENT_GIG_ASSIGNED)) == 1

    with pytest.raises(gig.GigAssignmentError) as exc:
        gig.assign_gig(ds, opportunity_id=created['opportunity_id'],
                       assignee_party_id=1002)
    assert exc.value.code == 'opportunity_full'


def test_assign_blocks_missing_qualification_unless_forced(env):
    conn, ds = env
    oid = _publish(ds, required_qualifications=['FORKLIFT'], slots=2)
    fx.seed_person_skill(conn, 1002, 1)
    conn.commit()

    with pytest.raises(gig.GigAssignmentError) as exc:
        gig.assign_gig(ds, opportunity_id=oid, assignee_party_id=1002)
    assert exc.value.code == 'qualification_not_met'

    result = gig.assign_gig(ds, opportunity_id=oid, assignee_party_id=1002,
                            force=True)
    assert result['changed'] is True
    events = fx.fetch_outbox(conn, EVENT_GIG_ASSIGNED)
    assert len(events) == 1
    assert '"forced": true' in events[0]['payload'].lower()
    assert '"missing_qualification_codes": ["forklift"]' in events[0]['payload'].lower()


def test_complete_and_cancel_are_idempotent(env):
    conn, ds = env
    oid = _publish(ds, slots=2)
    first = gig.assign_gig(ds, opportunity_id=oid, assignee_party_id=1001)
    second = gig.assign_gig(ds, opportunity_id=oid, assignee_party_id=1002)

    assert gig.complete_gig(ds, first['assignment_id'])['changed'] is True
    assert gig.complete_gig(ds, first['assignment_id'])['changed'] is False
    assert gig.cancel_gig(ds, second['assignment_id'])['changed'] is True
    assert gig.cancel_gig(ds, second['assignment_id'])['changed'] is False

    assert len(fx.fetch_outbox(conn, EVENT_GIG_COMPLETED)) == 1
    assert len(fx.fetch_outbox(conn, EVENT_GIG_CANCELLED)) == 1

    with pytest.raises(gig.GigAssignmentError) as exc:
        gig.complete_gig(ds, second['assignment_id'])
    assert exc.value.code == 'assignment_not_active'


def test_closed_opportunity_rejects_assignment(env):
    conn, ds = env
    oid = _publish(ds)
    opp.close_opportunity(ds, oid)
    with pytest.raises(gig.GigAssignmentError) as exc:
        gig.assign_gig(ds, opportunity_id=oid, assignee_party_id=1001)
    assert exc.value.code == 'opportunity_not_published'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
