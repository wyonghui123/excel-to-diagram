# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例用最小 DDL 建 automation_tasks / number_sequences / device_events
# 夹具表，不依赖生产库；raw-SQL 仅限夹具建表与种子。
"""自动化任务内核（P2 §3.3 / §4 / §5.3）。

覆盖：
  · 建单：编号 AT-yyyyMMdd-00001、外部来单按 (external_system, external_ref) 去重；
  · 7 态转换：合法路径、非法跳转、同态幂等（skipped）；
  · 守卫：下发需归属、失败需原因、重试需 is_retryable 且未超上限、终态不可再动；
  · 入站回报：别名映射、event_id 回执去重、失败留 REJECTED 回执。
"""

import pytest

from meta.services.automation_task_service import (
    AutomationTaskError,
    AutomationTaskService,
)
from meta.tests.test_db_support import new_compat_conn


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    monkeypatch.setenv('INSTANCE_CODE', 'SZ01')

DDL = (
    """CREATE TABLE number_sequences (
        id INTEGER PRIMARY KEY,
        code VARCHAR(64) NOT NULL,
        name VARCHAR(128),
        pattern VARCHAR(128),
        date_field VARCHAR(64),
        start_value INTEGER DEFAULT 1,
        on_exhaust VARCHAR(32) DEFAULT 'ERROR',
        scope_fields TEXT
    )""",
    """CREATE TABLE automation_tasks (
        id INTEGER PRIMARY KEY,
        task_no VARCHAR(32) NOT NULL,
        task_type VARCHAR(20) NOT NULL,
        equipment_id INTEGER,
        external_system VARCHAR(40),
        external_ref VARCHAR(64),
        status VARCHAR(16) NOT NULL,
        payload TEXT,
        is_retryable INTEGER DEFAULT 0,
        attempt_count INTEGER DEFAULT 0,
        source_ref VARCHAR(64),
        note VARCHAR(500),
        fail_reason_code VARCHAR(30),
        created_at DATETIME,
        updated_at DATETIME,
        dispatched_at DATETIME,
        accepted_at DATETIME,
        started_at DATETIME,
        completed_at DATETIME,
        tenant_id INTEGER DEFAULT 1,
        uid VARCHAR(40)
    )""",
    """CREATE TABLE device_events (
        id INTEGER PRIMARY KEY,
        event_id VARCHAR(64) NOT NULL,
        connection_id INTEGER NOT NULL,
        mapping_id INTEGER,
        event_type VARCHAR(24) NOT NULL,
        equipment_id INTEGER,
        occurred_at DATETIME NOT NULL,
        quality_code VARCHAR(16),
        payload TEXT,
        status VARCHAR(16) DEFAULT 'APPLIED',
        error_code VARCHAR(40),
        target_object VARCHAR(40),
        target_id INTEGER,
        created_at DATETIME,
        tenant_id INTEGER DEFAULT 1,
        uid VARCHAR(40)
    )""",
)

SEQUENCE = {
    'code': 'AUTOMATION_TASK_NO',
    'name': '自动化任务编号',
    'pattern': 'AT-{DATE:yyyymmdd}-{SEQ:5}',
    'date_field': 'created_at',
    'start_value': 1,
    'on_exhaust': 'error',
}


@pytest.fixture()
def ds():
    source = new_compat_conn('automation_task.db')
    source.execute(DDL[0])
    source.execute(DDL[1])
    source.execute(DDL[2])
    source.insert('number_sequences', dict(SEQUENCE))
    source.commit()
    yield source
    source.close()


def _service(ds):
    return AutomationTaskService(ds)


def _create(ds, **payload):
    payload.setdefault('equipment_id', 101)
    return _service(ds).create(payload)


# ------------------------------------------------------------------ 建单
def test_create_allocates_number_and_defaults(ds):
    task = _create(ds, task_type='MOVE', payload={'bin': 'A-01'})

    assert task['task_no'].startswith('AT-')
    assert task['task_no'].endswith('-00001')
    assert task['status'] == 'created'
    assert task['attempt_count'] == 0
    assert task['is_retryable'] == 0
    assert task['duplicate'] is False

    second = _create(ds)
    assert second['task_no'].endswith('-00002')


def test_create_external_deduplicates_by_ref(ds):
    first = _service(ds).create(
        {'external_system': 'wcs', 'external_ref': 'WCS-1',
         'task_type': 'MOVE'}, external=True)
    again = _service(ds).create(
        {'external_system': 'WCS', 'external_ref': 'WCS-1',
         'task_type': 'MOVE'}, external=True)

    assert again['duplicate'] is True
    assert again['id'] == first['id']
    assert len(ds.find('automation_tasks')) == 1


def test_create_external_requires_ref(ds):
    with pytest.raises(AutomationTaskError) as excinfo:
        _service(ds).create({'external_system': 'WCS'}, external=True)
    assert excinfo.value.code == 'AUTOMATION_TASK_EXTERNAL_REF_REQUIRED'
    assert excinfo.value.status == 422


def test_create_rejects_unknown_type(ds):
    with pytest.raises(AutomationTaskError) as excinfo:
        _create(ds, task_type='TELEPORT')
    assert excinfo.value.code == 'AUTOMATION_TASK_TYPE_INVALID'


# ------------------------------------------------------------------ 状态机
def test_happy_path_completes_with_timestamps(ds):
    service = _service(ds)
    task = _create(ds)

    dispatched = service.dispatch(task['id'])
    assert dispatched['task']['status'] == 'dispatched'
    assert dispatched['task']['attempt_count'] == 1
    assert dispatched['task']['dispatched_at']

    assert service.accept(task['id'])['task']['status'] == 'accepted'
    assert service.start(task['id'])['task']['status'] == 'in_progress'
    completed = service.complete(task['id'])
    assert completed['task']['status'] == 'completed'
    assert completed['task']['completed_at']


def test_illegal_transition_rejected(ds):
    task = _create(ds)

    with pytest.raises(AutomationTaskError) as excinfo:
        _service(ds).complete(task['id'])
    assert excinfo.value.code == 'AUTOMATION_TASK_TRANSITION_INVALID'
    assert excinfo.value.status == 409
    assert excinfo.value.details['from'] == 'created'


def test_same_status_is_idempotent_skip(ds):
    service = _service(ds)
    task = _create(ds)
    service.dispatch(task['id'])

    again = service.dispatch(task['id'])
    assert again['skipped'] == 'same_status'
    assert again['task']['attempt_count'] == 1


def test_dispatch_requires_target(ds):
    # 无 equipment_id、无 external_system
    task = _service(ds).create({'task_type': 'MOVE'})

    with pytest.raises(AutomationTaskError) as excinfo:
        _service(ds).dispatch(task['id'])
    assert excinfo.value.code == 'AUTOMATION_TASK_TARGET_REQUIRED'


def test_fail_requires_reason_and_marks_failed(ds):
    service = _service(ds)
    task = _create(ds)
    service.dispatch(task['id'])

    with pytest.raises(AutomationTaskError) as excinfo:
        service.fail(task['id'], '  ')
    assert excinfo.value.code == 'AUTOMATION_TASK_FAIL_REASON_REQUIRED'

    failed = service.fail(task['id'], 'PATH_BLOCKED')
    assert failed['task']['status'] == 'failed'
    assert failed['task']['fail_reason_code'] == 'PATH_BLOCKED'


def test_retry_guards_and_resets(ds, monkeypatch):
    monkeypatch.setenv('DEVICE_TASK_MAX_ATTEMPTS', '2')
    service = _service(ds)
    task = _service(ds).create({'task_type': 'MOVE', 'equipment_id': 101,
                                'is_retryable': True})
    service.dispatch(task['id'])
    service.fail(task['id'], 'PATH_BLOCKED')

    retried = service.retry(task['id'])
    assert retried['task']['status'] == 'dispatched'
    assert retried['task']['attempt_count'] == 2
    assert retried['task']['fail_reason_code'] is None

    service.fail(task['id'], 'PATH_BLOCKED')
    with pytest.raises(AutomationTaskError) as excinfo:
        service.retry(task['id'])
    assert excinfo.value.code == 'AUTOMATION_TASK_NOT_RETRYABLE'


def test_non_retryable_task_cannot_retry(ds):
    service = _service(ds)
    task = _create(ds)
    service.dispatch(task['id'])
    service.fail(task['id'], 'PATH_BLOCKED')

    with pytest.raises(AutomationTaskError) as excinfo:
        service.retry(task['id'])
    assert excinfo.value.code == 'AUTOMATION_TASK_NOT_RETRYABLE'


def test_cancel_from_in_progress_and_terminal_guard(ds):
    service = _service(ds)
    task = _create(ds)
    service.dispatch(task['id'])
    service.accept(task['id'])
    service.start(task['id'])

    cancelled = service.cancel(task['id'])
    assert cancelled['task']['status'] == 'cancelled'
    assert cancelled['task']['completed_at']

    with pytest.raises(AutomationTaskError) as excinfo:
        service.complete(task['id'])
    assert excinfo.value.code == 'AUTOMATION_TASK_TRANSITION_INVALID'


# ------------------------------------------------------------------ 入站回报
def test_report_aliases_advance_status(ds):
    service = _service(ds)
    task = _create(ds)
    service.dispatch(task['id'])

    assert service.report(task['task_no'], 'accepted')['task']['status'] == 'accepted'
    assert service.report(task['task_no'], 'started')['task']['status'] == 'in_progress'
    done = service.report(task['task_no'], 'completed',
                          occurred_at='2026-11-30 10:00:00')
    assert done['task']['status'] == 'completed'
    assert done['task']['completed_at'] == '2026-11-30 10:00:00'


def test_report_unknown_status_rejected(ds):
    task = _create(ds)

    with pytest.raises(AutomationTaskError) as excinfo:
        _service(ds).report(task['task_no'], 'exploded')
    assert excinfo.value.code == 'AUTOMATION_TASK_STATUS_INVALID'


def test_report_event_id_is_idempotent(ds):
    service = _service(ds)
    task = _create(ds)
    service.dispatch(task['id'])

    first = service.report(task['task_no'], 'accepted', event_id='evt-1',
                           connection_id=9)
    again = service.report(task['task_no'], 'accepted', event_id='evt-1',
                           connection_id=9)

    assert first['duplicate'] is False
    assert again['duplicate'] is True
    assert again['skipped'] == 'duplicate_event'
    events = ds.find('device_events', {'event_id': 'evt-1'})
    assert len(events) == 1
    assert events[0]['target_object'] == 'automation_task'
    assert events[0]['target_id'] == task['id']


def test_report_failed_without_reason_leaves_rejected_receipt(ds):
    service = _service(ds)
    task = _create(ds)
    service.dispatch(task['id'])

    with pytest.raises(AutomationTaskError) as excinfo:
        service.report(task['task_no'], 'failed', event_id='evt-2',
                       connection_id=9)
    assert excinfo.value.code == 'AUTOMATION_TASK_FAIL_REASON_REQUIRED'

    events = ds.find('device_events', {'event_id': 'evt-2'})
    assert len(events) == 1
    assert events[0]['status'] == 'REJECTED'
    assert events[0]['error_code'] == 'AUTOMATION_TASK_FAIL_REASON_REQUIRED'
    assert ds.find('automation_tasks', {'id': task['id']})[0]['status'] == 'dispatched'