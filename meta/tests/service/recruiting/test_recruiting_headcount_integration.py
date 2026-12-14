# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: A-24 需要把 hcm_recruiting_replacement_occupies_headcount 参数切到 true。
"""B2-T7 编制集成（A-3 / A-21 / A-24）。

覆盖：需求超编只告警不阻断（capacity_warning）、POOL 恒不占编制、
REPLACEMENT 受参数开关控制、接受 Offer 后 HIRED 派生计数 +1。
"""

from meta.core.models import registry
from meta.services.computation_service import computation_service
from meta.services.offer_service import accept_offer
from meta.services.recruiting_service import (
    count_hired_applications,
    create_requisition,
    submit_requisition,
)


def _requisition(db, seed, **overrides):
    payload = {
        'job_title': '编制校验岗',
        'org_unit_id': seed['org_id'],
        'position_id': seed['position_id'],
        'requester_id': seed['user_id'],
        'headcount_planned': 2,
        'budgeted_fte': 1.0,
    }
    payload.update(overrides)
    return create_requisition(db.ds, payload)


def test_over_budget_warns_but_still_creates(db, recruiting_seed):
    created = _requisition(db, recruiting_seed)

    assert created['id'] > 0
    assert created['headcount_delta'] == 2
    assert created['capacity_warning']
    assert created['admission']['ok'] is True
    assert created['admission']['detail']['reason'] == 'exceeded'
    row = db.ds.query('SELECT status FROM recruiting_requisitions WHERE id = ?',
                      [created['id']])[0]
    assert row['status'] == 'DRAFT'


def test_pool_requisition_never_occupies_headcount(db, recruiting_seed):
    created = _requisition(db, recruiting_seed, requisition_type='POOL',
                           headcount_planned=5, budgeted_fte=0.5)

    assert created['headcount_delta'] == 0
    assert created['headcount_note'] == 'pool_not_occupying'
    assert created['capacity_warning'] is None
    assert created['admission']['skipped'] == 'zero_delta'


def test_replacement_follows_parameter_switch(db, recruiting_seed):
    off = _requisition(db, recruiting_seed, requisition_type='REPLACEMENT')
    assert off['headcount_delta'] == 0
    assert off['headcount_note'] == 'replacement_not_occupying'
    assert off['capacity_warning'] is None

    db.conn.execute("UPDATE control_parameter_defs SET default_value = 'true' "
                    'WHERE code = ?',
                    ['hcm_recruiting_replacement_occupies_headcount'])
    db.conn.commit()

    on = _requisition(db, recruiting_seed, requisition_type='REPLACEMENT')
    assert on['headcount_delta'] == 2
    assert on['headcount_note'] is None
    assert on['capacity_warning']


def test_submit_requisition_reruns_soft_check(db, recruiting_seed):
    """A-3：提交时重跑编制软校验，超编仍提交成功但返回 capacity_warning。"""
    created = _requisition(db, recruiting_seed)

    result = submit_requisition(db.ds, created['id'],
                                actor_id=recruiting_seed['user_id'])

    assert result['status'] == 'PENDING_APPROVAL'
    assert result['headcount_delta'] == 2
    assert result['admission']['ok'] is True
    assert result['admission']['detail']['reason'] == 'exceeded'
    assert result['capacity_warning']


def test_submit_pool_requisition_has_no_warning(db, recruiting_seed):
    """POOL 需求提交不占编制，告警为空。"""
    created = _requisition(db, recruiting_seed, requisition_type='POOL',
                           headcount_planned=5, budgeted_fte=0.5)

    result = submit_requisition(db.ds, created['id'])

    assert result['status'] == 'PENDING_APPROVAL'
    assert result['headcount_delta'] == 0
    assert result['capacity_warning'] is None


def test_hired_count_column_reads_stage_hired(db, make_issued_offer):
    """§5.3 ① 入职进度列：count_children + where(stage=HIRED) 读时派生。"""
    created = make_issued_offer()
    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [created['offer_id']])[0]
    application = db.ds.query('SELECT * FROM job_applications WHERE id = ?',
                              [offer['application_id']])[0]
    requisition_id = application['requisition_id']

    meta_obj = registry.get('recruiting_requisition')
    columns = computation_service.collect_computed_columns(meta_obj)
    assert [c['key'] for c in columns] == ['hired_count']

    rows = [{'id': requisition_id}]
    computation_service.compute_batch(db.ds, 'recruiting_requisition', rows, columns)
    assert rows[0]['hired_count'] == 0

    accept_offer(db.ds, created['offer_id'])

    rows = [{'id': requisition_id}]
    computation_service.compute_batch(db.ds, 'recruiting_requisition', rows, columns)
    assert rows[0]['hired_count'] == 1


def test_accept_offer_derives_hired_count(db, make_issued_offer):
    created = make_issued_offer()
    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [created['offer_id']])[0]
    application = db.ds.query('SELECT * FROM job_applications WHERE id = ?',
                              [offer['application_id']])[0]
    requisition_id = application['requisition_id']
    assert count_hired_applications(db.ds, requisition_id) == 0

    accept_offer(db.ds, created['offer_id'])

    assert count_hired_applications(db.ds, requisition_id) == 1
    after = db.ds.query('SELECT stage FROM job_applications WHERE id = ?',
                        [offer['application_id']])[0]
    assert after['stage'] == 'HIRED'