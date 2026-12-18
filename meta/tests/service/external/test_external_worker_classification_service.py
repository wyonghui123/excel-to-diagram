# -*- coding: utf-8 -*-
"""外部用工分类复核待办（HCM P1-1 §5.4）单元测试。"""
import json
import pytest

from meta.services import external_worker_classification_service as svc
from meta.tests.factories import hcm_p1_mobility_fixture as fx
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
pytestmark = pytest.mark.unit

EVENT_NAME = 'external_worker.classification_review_due'


class _DS:
    """最小数据源：query 返回 dict 列表，execute 透传游标。"""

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
    fx.create_schema(conn)
    fx.create_outbox(conn)
    conn.commit()
    yield conn, _DS(conn)
    conn.close()


def _tasks(conn):
    return fx.fetch_tasks(conn)


def test_condition_change_creates_task_and_marks_pending(env):
    conn, ds = env
    worker_id = fx.seed_external_worker(
        conn, classification_status='classified')
    conn.commit()

    outcome = svc.request_classification_review(
        ds, worker_id, trigger_type='condition_change',
        changed_fields=['sow_scope', 'daily_rate'], requested_by='pm')

    assert outcome['created'] is True
    assert outcome['status_changed'] is True
    tasks = _tasks(conn)
    assert len(tasks) == 1
    task = tasks[0]
    assert task['type'] == 'review'
    assert task['status'] == 'pending'
    assert task['doc_ref_type'] == 'external_worker'
    inputs = json.loads(task['inputs'])
    assert inputs['trigger_type'] == 'condition_change'
    assert inputs['changed_fields'] == ['sow_scope', 'daily_rate']
    assert task['created_by'] == 'pm'

    worker = fx.get_external_worker(conn, worker_id)
    assert worker['classification_status'] == 'pending_review'

    events = fx.fetch_outbox(conn, EVENT_NAME)
    assert len(events) == 1
    payload = json.loads(events[0]['payload'])
    assert payload['task_id'] == outcome['task_id']
    assert payload['trigger_type'] == 'condition_change'


def test_duplicate_request_is_idempotent(env):
    conn, ds = env
    worker_id = fx.seed_external_worker(conn)
    conn.commit()

    first = svc.request_classification_review(ds, worker_id)
    second = svc.request_classification_review(ds, worker_id)

    assert first['created'] is True
    assert second['created'] is False
    assert second['reason'] == 'pending_task_exists'
    assert second['task_id'] == first['task_id']
    assert len(_tasks(conn)) == 1
    assert len(fx.fetch_outbox(conn, EVENT_NAME)) == 1


def test_renewal_does_not_flip_classification_status(env):
    conn, ds = env
    worker_id = fx.seed_external_worker(
        conn, classification_status='classified')
    conn.commit()

    outcome = svc.request_classification_review(
        ds, worker_id, trigger_type='renewal')

    assert outcome['created'] is True
    assert outcome['status_changed'] is False
    assert fx.get_external_worker(conn, worker_id)['classification_status'] == \
        'classified'


def test_inactive_worker_skipped(env):
    conn, ds = env
    worker_id = fx.seed_external_worker(conn, status='offboarded')
    conn.commit()

    outcome = svc.request_classification_review(ds, worker_id)

    assert outcome['created'] is False
    assert outcome['reason'] == 'worker_not_active'
    assert _tasks(conn) == []


def test_invalid_trigger_rejected(env):
    conn, ds = env
    worker_id = fx.seed_external_worker(conn)
    conn.commit()

    with pytest.raises(ValueError):
        svc.request_classification_review(ds, worker_id, trigger_type='bogus')


def test_handle_condition_change_by_engagement(env):
    conn, ds = env
    fx.seed_external_worker(conn, engagement_id=9001)
    fx.seed_external_worker(conn, engagement_id=9001)
    fx.seed_external_worker(conn, engagement_id=9002)
    conn.commit()

    result = svc.handle_work_condition_change(
        ds, engagement_id=9001, changed_fields=['work_location'])

    assert result['requested'] == 2
    assert result['skipped'] == 0
    assert len(result['task_ids']) == 2
    assert len(_tasks(conn)) == 2


def test_handle_requires_worker_or_engagement(env):
    _conn, ds = env
    with pytest.raises(ValueError):
        svc.handle_work_condition_change(ds)


def test_scan_due_reviews_classifies_never_and_overdue(env):
    conn, ds = env
    never_id = fx.seed_external_worker(
        conn, classification_review_date=None)
    overdue_id = fx.seed_external_worker(
        conn, classification_review_date='2026-01-01')
    fresh_id = fx.seed_external_worker(
        conn, classification_review_date='2026-12-31')
    conn.commit()

    result = svc.scan_due_reviews(ds, tenant_id=1, as_of='2026-12-06')

    assert result['created'] == 2
    assert result['skipped'] == 0
    assert result['scanned'] == 3
    tasks = _tasks(conn)
    by_worker = {int(t['doc_ref_id']): t for t in tasks}
    assert json.loads(by_worker[never_id]['inputs'])['trigger_type'] == \
        'new_engagement'
    assert json.loads(by_worker[overdue_id]['inputs'])['trigger_type'] == \
        'renewal'
    assert fresh_id not in by_worker

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
