# -*- coding: utf-8 -*-
"""B2-T5 Offer 修订链（§3.2 / §0 D9 D18）。

覆盖：append-only 版本递增与旧版快照不可变、审批中禁止修订、变更必填校验、
模板变量并入 snapshot_json。
"""

import json

import pytest

from meta.services.offer_service import revise_offer, submit_offer


def test_revise_appends_revision_and_updates_snapshot(db, make_offer):
    created = make_offer(base_salary=20000)

    result = revise_offer(db.ds, created['offer_id'],
                          changes={'base_salary': 22000, 'probation_months': 6},
                          change_reason='调薪并延长试用期')

    assert result['status'] == 'PENDING_APPROVAL'
    assert result['from_state'] == 'DRAFT'
    assert result['current_revision_no'] == 2

    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [created['offer_id']])[0]
    assert offer['base_salary'] == 22000
    assert offer['probation_months'] == 6

    revisions = db.ds.query(
        'SELECT * FROM offer_revisions WHERE offer_id = ? ORDER BY revision_no',
        [created['offer_id']])
    assert [row['revision_no'] for row in revisions] == [1, 2]
    assert json.loads(revisions[0]['snapshot_json'])['base_salary'] == 20000
    assert json.loads(revisions[1]['snapshot_json'])['base_salary'] == 22000
    assert revisions[1]['change_reason'] == '调薪并延长试用期'


def test_revise_from_issued_starts_new_approval_round(db, make_issued_offer):
    created = make_issued_offer()

    result = revise_offer(db.ds, created['offer_id'],
                          changes={'proposed_start_date': '2026-04-01'},
                          change_reason='候选人希望延后入职')

    assert result['from_state'] == 'ISSUED'
    assert result['to_state'] == 'PENDING_APPROVAL'
    assert result['current_revision_no'] == 2


def test_revise_locked_during_pending_approval(db, make_offer):
    created = make_offer()
    submit_offer(db.ds, created['offer_id'], actor='b2.tester')

    with pytest.raises(ValueError) as exc:
        revise_offer(db.ds, created['offer_id'], changes={'base_salary': 21000},
                     change_reason='审批中改价')
    assert 'RECRUITING_OFFER_REVISION_LOCKED' in str(exc.value)


def test_revise_requires_reason_and_effective_change(db, make_offer):
    created = make_offer(base_salary=20000)

    with pytest.raises(ValueError) as exc:
        revise_offer(db.ds, created['offer_id'], changes={'base_salary': 21000},
                     change_reason='')
    assert 'CHANGE_REASON_REQUIRED' in str(exc.value)

    with pytest.raises(ValueError) as exc:
        revise_offer(db.ds, created['offer_id'], changes={'unknown_field': 1},
                     change_reason='无效字段')
    assert 'OFFER_CHANGES_REQUIRED' in str(exc.value)

    with pytest.raises(ValueError) as exc:
        revise_offer(db.ds, created['offer_id'], changes={'base_salary': 20000},
                     change_reason='同值')
    assert 'OFFER_NO_CHANGE' in str(exc.value)


def test_revise_keeps_template_variables_in_snapshot(db, make_offer):
    created = make_offer()

    result = revise_offer(
        db.ds, created['offer_id'],
        changes={'base_salary': 23000,
                 'variables': {'benefits': '补充商业保险', 'report_to': 'CTO'}},
        change_reason='增加福利条款')

    assert result['current_revision_no'] == 2
    revision = db.ds.query(
        'SELECT * FROM offer_revisions WHERE offer_id = ? AND revision_no = 2',
        [created['offer_id']])[0]
    snapshot = json.loads(revision['snapshot_json'])
    assert snapshot['variables']['benefits'] == '补充商业保险'
    assert snapshot['base_salary'] == 23000


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
