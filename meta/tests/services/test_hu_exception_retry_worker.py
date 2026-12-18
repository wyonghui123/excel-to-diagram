# -*- coding: utf-8 -*-
"""[S5] 异常队列有界重试 worker（P2-2）。

规格: docs/specs/spec-reversal-exception-hardening-2026-12-11.md §P2-2
断言: 总是失败的 handler → 3 次后 gave_up；成功 handler → resolved；
      未注册 handler → 不消耗重试次数（保持 pending）。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.core.tenant_context import tenant_scope  # noqa: E402
from meta.tests import test_db_support as tds  # noqa: E402
from meta.tests.test_db_support import _split_statements  # noqa: E402

pytestmark = pytest.mark.unit

from meta.core.exception_queue import (  # noqa: E402
    HANDLERS,
    MAX_ATTEMPTS,
    RESERVED_ERROR_CODES,
    HuExceptionRetryWorker,
    HuExceptionService,
    ensure_data_source,
    register_handler,
)

_SCHEMA = """
CREATE TABLE hu_exceptions (
    id INTEGER PRIMARY KEY,
    org_id INTEGER,
    hu_id INTEGER,
    hu_txn_id INTEGER,
    error_code VARCHAR(64) NOT NULL,
    severity VARCHAR(16) NOT NULL DEFAULT 'high',
    stage VARCHAR(64) NOT NULL,
    payload TEXT,
    status VARCHAR(16) NOT NULL DEFAULT 'pending',
    last_error TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP,
    updated_at TIMESTAMP,
    resolved_at TIMESTAMP,
    resolved_by VARCHAR(64),
    doc_type VARCHAR(64),
    doc_id INTEGER
);
"""


@pytest.fixture
def ds(tmp_path):
    adapter = tds.make_ds(tmp_path, 'hu_exception.db')
    for statement in _split_statements(_SCHEMA):
        adapter.execute(statement)
    with tenant_scope(1):
        yield ensure_data_source(adapter)


def _row(ds, exception_id):
    return ds.query('SELECT * FROM hu_exceptions WHERE id = ?', [exception_id])[0]


def _enqueue(ds, error_code='TEST_FAIL'):
    return HuExceptionService(ds).enqueue(
        stage='test', error_code=error_code, error_message='seed',
        severity='medium')


def _boom(_row):
    raise RuntimeError('boom')


def test_failing_handler_gives_up_after_max_attempts(ds, monkeypatch):
    exception_id = _enqueue(ds)
    monkeypatch.setitem(HANDLERS, 'TEST_FAIL', _boom)
    worker = HuExceptionRetryWorker(ds)

    for _ in range(MAX_ATTEMPTS):
        worker._scan_and_retry()

    row = _row(ds, exception_id)
    assert row['status'] == 'gave_up'
    assert row['retry_count'] == MAX_ATTEMPTS
    assert row['resolved_by'] == 'retry-exhausted'
    assert 'boom' in (row['last_error'] or '')
    assert row['resolved_at']
    assert worker.get_stats()['gave_up'] == 1


def test_successful_handler_resolves(ds, monkeypatch):
    exception_id = _enqueue(ds)
    calls = []
    monkeypatch.setitem(HANDLERS, 'TEST_FAIL', lambda row: calls.append(row['id']))
    worker = HuExceptionRetryWorker(ds)

    worker._scan_and_retry()

    row = _row(ds, exception_id)
    assert calls == [exception_id]
    assert row['status'] == 'resolved'
    assert row['resolved_by'] == 'auto-retry'
    assert row['retry_count'] == 1
    assert worker.get_stats()['resolved'] == 1


def test_unregistered_handler_does_not_consume_attempts(ds):
    exception_id = _enqueue(ds, 'NO_HANDLER')
    worker = HuExceptionRetryWorker(ds)

    worker._scan_and_retry()
    worker._scan_and_retry()

    row = _row(ds, exception_id)
    assert row['status'] == 'pending'
    assert row['retry_count'] == 0
    assert worker.get_stats()['skipped'] == 2


def test_register_handler_rejects_reserved_error_code():
    reserved = sorted(RESERVED_ERROR_CODES)[0]
    with pytest.raises(ValueError):
        register_handler(reserved, _boom)