# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 报表口径需要把 stage_entered_at / applied_at / issued_at 回拨到历史时点。
import pytest
"""B2-T12 报表与 SLA（§12.8 口径写死，A-31）。

覆盖：aging = as_of − stage_entered_at、over_sla 阈值、漏斗首达去重、
TTH = issued_at − applied_at、TTF = 需求创建 → 首个 HIRED、SLA 扫描幂等。
"""

from meta.services.offer_service import accept_offer
from meta.services.recruiting_service import (
    compute_funnel,
    compute_stage_aging,
    compute_time_to_hire,
    move_application_stage,
    scan_stage_sla,
)


def _rewind(conn, table, field, value, row_id):
    conn.execute('UPDATE {0} SET {1} = ? WHERE id = ?'.format(table, field),
                 [value, row_id])
    conn.commit()


def test_stage_aging_uses_stage_entered_at(db, make_application):
    application = make_application()
    _rewind(db.conn, 'job_applications', 'stage_entered_at',
            '2026-12-01 00:00:00', application['id'])

    result = compute_stage_aging(db.ds, as_of_date='2026-12-11 00:00:00')

    assert result['sla_days'] == 7
    assert len(result['rows']) == 1
    row = result['rows'][0]
    assert row['application_id'] == application['id']
    assert row['stage'] == 'APPLIED'
    assert row['days_in_stage'] == 10
    assert row['over_sla'] is True


def test_stage_aging_threshold_override_and_org_filter(db, make_application,
                                                       recruiting_seed):
    application = make_application()
    _rewind(db.conn, 'job_applications', 'stage_entered_at',
            '2026-12-01 00:00:00', application['id'])

    relaxed = compute_stage_aging(db.ds, as_of_date='2026-12-11 00:00:00',
                                  sla_days=30)
    assert relaxed['sla_days'] == 30
    assert relaxed['rows'][0]['over_sla'] is False

    matched = compute_stage_aging(db.ds, as_of_date='2026-12-11 00:00:00',
                                  org_unit_id=recruiting_seed['org_id'])
    assert len(matched['rows']) == 1

    missing = compute_stage_aging(db.ds, as_of_date='2026-12-11 00:00:00',
                                  org_unit_id=999999)
    assert missing['rows'] == []


def test_aging_excludes_terminal_stages(db, make_application):
    application = make_application()
    move_application_stage(db.ds, [application['id']], 'REJECTED',
                           reason_code='SKILL_MISMATCH')

    result = compute_stage_aging(db.ds, as_of_date='2026-12-11 00:00:00')
    assert result['rows'] == []


def test_funnel_counts_first_hit_per_stage_once(db, make_application):
    first = make_application()
    second = make_application()

    move_application_stage(db.ds, [first['id']], 'SCREENING')
    move_application_stage(db.ds, [first['id']], 'APPLIED')
    move_application_stage(db.ds, [first['id']], 'SCREENING')
    move_application_stage(db.ds, [first['id']], 'INTERVIEW')

    result = compute_funnel(db.ds)

    # 首达去重：同一申请同一阶段只计一次
    assert result['counts']['SCREENING'] == 1
    assert result['counts']['INTERVIEW'] == 1
    assert result['counts']['HIRED'] == 0
    assert second['id'] != first['id']


def test_time_to_hire_uses_issued_at_minus_applied_at(db, make_issued_offer):
    created = make_issued_offer()
    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [created['offer_id']])[0]
    _rewind(db.conn, 'offers', 'issued_at', '2026-12-06 00:00:00', offer['id'])
    _rewind(db.conn, 'job_applications', 'applied_at',
            '2026-12-01 00:00:00', offer['application_id'])

    result = compute_time_to_hire(db.ds)

    assert result['tth_median_days'] == 5
    sample = [item for item in result['samples']['tth']
              if item['offer_id'] == created['offer_id']][0]
    assert sample['tth_days'] == 5


def test_time_to_hire_ttf_from_requisition_created_to_first_hired(
        db, make_issued_offer):
    created = make_issued_offer()
    offer = db.ds.query('SELECT * FROM offers WHERE id = ?', [created['offer_id']])[0]
    application = db.ds.query('SELECT * FROM job_applications WHERE id = ?',
                              [offer['application_id']])[0]
    _rewind(db.conn, 'recruiting_requisitions', 'created_at',
            '2026-11-21 00:00:00', application['requisition_id'])
    _rewind(db.conn, 'job_applications', 'applied_at',
            '2026-12-01 00:00:00', offer['application_id'])

    accept_offer(db.ds, created['offer_id'])

    result = compute_time_to_hire(db.ds, requisition_id=application['requisition_id'])
    assert result['ttf_median_days'] is not None
    assert result['ttf_median_days'] >= 20


def test_scan_stage_sla_is_idempotent(db, make_application):
    application = make_application()
    _rewind(db.conn, 'job_applications', 'stage_entered_at',
            '2026-12-01 00:00:00', application['id'])

    first = scan_stage_sla(db.ds, as_of_date='2026-12-11 00:00:00')
    assert first['emitted'] == 1
    assert first['breached'][0]['application_id'] == application['id']
    assert first['breached'][0]['days_in_stage'] == 10

    second = scan_stage_sla(db.ds, as_of_date='2026-12-12 00:00:00')
    assert second['emitted'] == 0
    assert second['skipped'] == 1

    events = db.ds.query(
        "SELECT * FROM change_events WHERE object_type = 'job_application' "
        "AND event_type = 'stage_sla_breached' AND object_id = ?",
        [application['id']])
    assert len(events) == 1


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
