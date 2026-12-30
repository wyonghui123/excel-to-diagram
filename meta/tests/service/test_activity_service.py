# -*- coding: utf-8 -*-
"""[2026-12-04] CRM P0 服务层测试：活动关联/时间校验与状态机。

运行: python d:\\filework\\test.py --file meta/tests/service/test_activity_service.py
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest  # noqa: E402

from meta.services.activity_service import (  # noqa: E402
    CODE_REASON_REQUIRED,
    CODE_REF_INVALID,
    CODE_REF_REQUIRED,
    CODE_TERMINAL_LOCKED,
    CODE_TIME_INVALID,
    CODE_TIME_REQUIRED,
    ActivityError,
    ActivityService,
    validate_refs,
    validate_times,
)
from meta.tests.shared.crm_p0_support import (  # noqa: E402
    SqliteDS,
    insert_activity,
    insert_lead,
    new_connection,
    seed_customer,
)


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


@pytest.fixture()
def env():
    conn = new_connection()
    seed_customer(conn, name='活动客户')
    yield conn, SqliteDS(conn)
    conn.close()


def test_ref_required(env):
    _, ds = env
    with pytest.raises(ActivityError) as exc:
        validate_refs(ds, {})
    assert exc.value.code == CODE_REF_REQUIRED


def test_ref_must_exist(env):
    _, ds = env
    with pytest.raises(ActivityError) as exc:
        validate_refs(ds, {'lead_id': 9999})
    assert exc.value.code == CODE_REF_INVALID


def test_ref_at_least_one(env):
    conn, ds = env
    lead_id = insert_lead(conn)
    # spec §4.4：5 个引用「至少一个非空」，多关联合法
    validate_refs(ds, {'lead_id': lead_id, 'account_id': 1})
    validate_refs(ds, {'lead_id': lead_id})


def test_planned_requires_scheduled_at():
    with pytest.raises(ActivityError) as exc:
        validate_times('planned', None, None)
    assert exc.value.code == CODE_TIME_REQUIRED


def test_occurred_before_scheduled_rejected():
    with pytest.raises(ActivityError) as exc:
        validate_times('completed', '2026-12-05 10:00:00',
                       '2026-12-05 09:00:00')
    assert exc.value.code == CODE_TIME_INVALID


def test_complete_requires_occurred_at(env):
    conn, ds = env
    lead_id = insert_lead(conn)
    activity_id = insert_activity(conn, lead_id=lead_id)
    service = ActivityService(ds)

    with pytest.raises(ActivityError) as exc:
        service.complete(activity_id, actor='tester')
    assert exc.value.code == CODE_TIME_REQUIRED

    service.complete(activity_id, actor='tester',
                     occurred_at='2026-12-05 10:30:00')
    row = ds.query('SELECT * FROM activities WHERE id = ?', [activity_id])[0]
    assert row['status'] == 'completed'
    assert row['occurred_at'] == '2026-12-05 10:30:00'

    with pytest.raises(ActivityError) as exc:
        service.start(activity_id, actor='tester')
    assert exc.value.code == CODE_TERMINAL_LOCKED


def test_cancel_requires_reason(env):
    conn, ds = env
    lead_id = insert_lead(conn)
    activity_id = insert_activity(conn, lead_id=lead_id)
    service = ActivityService(ds)

    with pytest.raises(ActivityError) as exc:
        service.cancel(activity_id, actor='tester')
    assert exc.value.code == CODE_REASON_REQUIRED

    service.cancel(activity_id, actor='tester', reason='客户改期')
    row = ds.query('SELECT status FROM activities WHERE id = ?', [activity_id])[0]
    assert row['status'] == 'cancelled'


def test_schedule_writes_time(env):
    conn, ds = env
    lead_id = insert_lead(conn)
    activity_id = insert_activity(conn, lead_id=lead_id, scheduled_at=None)
    service = ActivityService(ds)

    service.schedule(activity_id, actor='tester',
                     scheduled_at='2026-12-06 09:00:00')
    row = ds.query('SELECT scheduled_at FROM activities WHERE id = ?',
                   [activity_id])[0]
    assert row['scheduled_at'] == '2026-12-06 09:00:00'