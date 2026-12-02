# -*- coding: utf-8 -*-
"""抽取队列状态机 + worker 外壳（M2 T2-1 / T2-2）。"""

import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v269__platform_attachment as v269
from meta.migrations import v430__document_extraction as v430
from meta.services.document_extraction import constants as C
from meta.services.document_extraction import queue
from meta.services.document_extraction.worker import ExtractionWorker

ENUM_DDL = (
    'CREATE TABLE IF NOT EXISTS enum_types ('
    'id VARCHAR(200) PRIMARY KEY, name VARCHAR(200) NOT NULL, '
    "category VARCHAR(200) NOT NULL CHECK (category IN ('system', 'business')), "
    'mutability VARCHAR(200) NOT NULL, description TEXT, created_at DATETIME);'
    'CREATE TABLE IF NOT EXISTS enum_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id VARCHAR(200) NOT NULL, '
    'code VARCHAR(200) NOT NULL, name VARCHAR(200) NOT NULL, '
    'sort_order INTEGER DEFAULT 0, is_system INTEGER DEFAULT 0, '
    'is_active INTEGER DEFAULT 1, created_at DATETIME);'
)

SHA = 'a' * 64


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'extraction.db'
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(ENUM_DDL)
        conn.commit()
    finally:
        conn.close()
    assert v269.migrate(path) is True
    assert v430.migrate(path) is True
    return get_data_source('sqlite', database=str(path))


def _insert_attachment(ds, *, sha=SHA, category='invoice_image',
                       name='invoice.xml'):
    return ds.insert('attachments', {
        'original_file_name': name,
        'mime_type': 'application/xml',
        'size_bytes': 10,
        'sha256': sha,
        'storage_key': '',
        'category': category,
        'status': 'active',
        'uploaded_by': 'tester',
        'uploaded_at': '2026-12-02 00:00:00',
    })


def _enqueue(ds, **kwargs):
    attachment_id = _insert_attachment(ds, **kwargs)
    attachment = ds.find_by_id('attachments', attachment_id)
    return queue.enqueue_for_attachment(ds, attachment, tenant_id=1)


# ------------------------------------------------------------------ T2-1

def test_enqueue_dedupes_active_row(ds):
    first = _enqueue(ds)
    assert first['created'] is True
    assert first['status'] == C.STATUS_QUEUED

    second = _enqueue(ds)
    assert second['created'] is False
    assert second['id'] == first['id']
    assert len(queue.list_for_attachment(ds, 1, 1)) == 1


def test_enqueue_force_resets_same_row(ds):
    first = _enqueue(ds)
    row = queue.claim_next(ds)
    queue.finish_success(ds, row, {'fields': [
        {'key': 'invoice_number', 'line_no': 0, 'value': '1'}]})
    assert queue.get(ds, first['id'])['status'] == C.STATUS_SUCCEEDED

    forced = queue.enqueue(ds, attachment_id=1, attachment_sha256=SHA,
                           file_name='invoice.xml', tenant_id=1, force=True)
    assert forced['created'] is False
    assert forced['id'] == first['id']
    assert forced['status'] == C.STATUS_QUEUED
    assert queue.get(ds, first['id'])['attempts'] == 0
    left = ds.execute('SELECT COUNT(*) FROM attachment_extraction_fields '
                      'WHERE extraction_id = ?', (first['id'],)).fetchone()
    assert left[0] == 0


def test_enqueue_skips_non_invoice_category(ds):
    result = _enqueue(ds, category='other')
    assert result.get('skipped') == 'category'
    assert queue.list_for_attachment(ds, 1, 1) == []


def test_claim_next_is_exclusive(ds):
    _enqueue(ds)
    row = queue.claim_next(ds)
    assert row['status'] == C.STATUS_RUNNING
    assert row['attempts'] == 1
    assert queue.claim_next(ds) is None


def test_finish_success_writes_fields(ds):
    _enqueue(ds)
    row = queue.claim_next(ds)
    result = {
        'channel': C.CHANNEL_XML,
        'engine': 'xml_cn',
        'engine_version': '1',
        'jurisdiction': C.JURISDICTION_CN,
        'page_count': 1,
        'warnings': [],
        'raw': {'ok': True},
        'fields': [
            {'key': 'invoice_number', 'line_no': 0,
             'value': '12345678', 'value_type': C.VALUE_TYPE_STRING,
             'confidence': 1.0},
            {'key': 'line_net_amount', 'line_no': 1,
             'value': '100.00', 'value_type': C.VALUE_TYPE_NUMBER,
             'confidence': 1.0},
        ],
    }
    queue.finish_success(ds, row, result, duration_ms=12)

    header = queue.get(ds, row['id'])
    assert header['status'] == C.STATUS_SUCCEEDED
    assert header['duration_ms'] == 12
    assert header['raw_json'] == '{"ok": true}'
    fields = ds.execute(
        'SELECT * FROM attachment_extraction_fields WHERE extraction_id = ? '
        'ORDER BY line_no', (row['id'],)).fetchall()
    assert len(fields) == 2


def test_finish_failure_retries_then_fails(ds):
    _enqueue(ds)

    row = queue.claim_next(ds)
    queue.finish_failure(ds, row, C.ERROR_TIMEOUT, 't/o')
    assert queue.get(ds, row['id'])['status'] == C.STATUS_QUEUED

    row = queue.claim_next(ds)
    queue.finish_failure(ds, row, C.ERROR_TIMEOUT, 't/o')
    assert queue.get(ds, row['id'])['status'] == C.STATUS_QUEUED

    row = queue.claim_next(ds)
    queue.finish_failure(ds, row, C.ERROR_TIMEOUT, 't/o')
    header = queue.get(ds, row['id'])
    assert header['status'] == C.STATUS_FAILED
    assert header['attempts'] == C.MAX_ATTEMPTS


def test_finish_failure_non_retryable(ds):
    _enqueue(ds)
    row = queue.claim_next(ds)
    queue.finish_failure(ds, row, C.ERROR_NO_TEXT, 'no text')
    assert queue.get(ds, row['id'])['status'] == C.STATUS_FAILED


def test_requeue_stale_running(ds):
    _enqueue(ds)
    row = queue.claim_next(ds)
    ds.update(queue.TABLE, row['id'],
              {'started_at': '2000-01-01 00:00:00'})
    assert queue.requeue_stale(ds) == 1
    assert queue.get(ds, row['id'])['status'] == C.STATUS_QUEUED


def test_cancel_queued_and_terminal(ds):
    _enqueue(ds)
    cancelled = queue.cancel(ds, 1)
    assert cancelled['status'] == C.STATUS_CANCELLED
    again = queue.cancel(ds, 1)
    assert again['status'] == C.STATUS_CANCELLED


def test_cancel_running_rejected(ds):
    _enqueue(ds)
    queue.claim_next(ds)
    with pytest.raises(queue.QueueError) as exc:
        queue.cancel(ds, 1)
    assert exc.value.status == 409


# ------------------------------------------------------------------ T2-2

def _existing_file(tmp_path):
    path = tmp_path / 'invoice.xml'
    path.write_text('<Invoice />', encoding='utf-8')
    return str(path)


def test_worker_run_once_marks_succeeded(ds, tmp_path, monkeypatch):
    from meta.services.document_extraction import worker as worker_module

    path = _existing_file(tmp_path)
    monkeypatch.setattr(worker_module, '_storage_path', lambda key: path)
    _enqueue(ds)
    calls = []

    def runner(file_path, file_name, ocr_enabled, timeout):
        calls.append((file_path, file_name, ocr_enabled, timeout))
        return {'ok': True, 'result': {'fields': [], 'page_count': 1,
                                       'warnings': [], 'raw': {}}}

    worker = ExtractionWorker(ds, runner=runner, ocr_enabled=False,
                              timeout_sec=5)
    assert worker.run_once()['claimed'] == 1
    assert calls and calls[0][1] == 'invoice.xml'
    assert queue.get(ds, 1)['status'] == C.STATUS_SUCCEEDED


def test_worker_timeout_retries(ds, tmp_path, monkeypatch):
    from meta.services.document_extraction import worker as worker_module

    path = _existing_file(tmp_path)
    monkeypatch.setattr(worker_module, '_storage_path', lambda key: path)
    _enqueue(ds)

    def runner(file_path, file_name, ocr_enabled, timeout):
        return {'ok': False, 'error_code': C.ERROR_TIMEOUT,
                'error_message': 'timeout'}

    worker = ExtractionWorker(ds, runner=runner)
    assert worker.run_once()['failed'] == 1
    header = queue.get(ds, 1)
    assert header['status'] == C.STATUS_QUEUED
    assert header['error_code'] == C.ERROR_TIMEOUT


def test_worker_real_child_parses_xml(ds, tmp_path, monkeypatch):
    """端到端：真实子进程协议（stdin/stdout）解析 XML 发票。"""
    from meta.services.document_extraction import worker as worker_module
    from meta.tests.service import extraction_fixtures as fx

    path = tmp_path / 'invoice.xml'
    path.write_bytes(fx.xml_bytes())
    monkeypatch.setattr(worker_module, '_storage_path', lambda key: str(path))
    _enqueue(ds)

    worker = ExtractionWorker(ds, timeout_sec=60, ocr_enabled=False)
    assert worker.run_once()['succeeded'] == 1

    header = queue.get(ds, 1)
    assert header['status'] == C.STATUS_SUCCEEDED
    assert header['channel'] == C.CHANNEL_XML
    keys = [r[0] for r in ds.execute(
        'SELECT field_key FROM attachment_extraction_fields '
        'WHERE extraction_id = ?', (1,)).fetchall()]
    assert 'supplier_invoice_no' in keys


def test_worker_missing_file_fails(ds):
    _enqueue(ds)
    worker = ExtractionWorker(ds, runner=lambda *a: {'ok': True, 'result': {}})
    assert worker.run_once()['failed'] == 1
    header = queue.get(ds, 1)
    assert header['status'] == C.STATUS_FAILED
    assert header['error_code'] == C.ERROR_UNREADABLE