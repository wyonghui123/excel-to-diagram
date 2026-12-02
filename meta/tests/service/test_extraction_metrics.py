# -*- coding: utf-8 -*-
"""运行指标聚合（M6 T6-1）。"""

import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v269__platform_attachment as v269
from meta.migrations import v430__document_extraction as v430
from meta.services.document_extraction import constants as C
from meta.services.document_extraction import metrics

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


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'extraction_metrics.db'
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(ENUM_DDL)
        conn.commit()
    finally:
        conn.close()
    assert v269.migrate(path) is True
    assert v430.migrate(path) is True
    return get_data_source('sqlite', database=str(path))


def _attach(ds, marker):
    return ds.insert('attachments', {
        'original_file_name': 'invoice%s.xml' % marker,
        'mime_type': 'application/xml',
        'size_bytes': 10,
        'sha256': marker * 64,
        'storage_key': '',
        'category': 'invoice_image',
        'status': 'active',
        'uploaded_by': 'tester',
        'uploaded_at': '2026-12-02 00:00:00',
    })


def _extraction(ds, marker, status, channel, duration=None,
                error_code=None, drafted=False):
    attachment_id = _attach(ds, marker)
    return ds.insert('attachment_extractions', {
        'attachment_id': attachment_id,
        'attachment_sha256': marker * 64,
        'doc_type': 'vendor_invoice',
        'engine': 'test',
        'engine_version': '1.0',
        'channel': channel,
        'status': status,
        'error_code': error_code,
        'duration_ms': duration,
        'draft_target_type': 'vendor_invoice' if drafted else None,
        'draft_target_id': 100 + ord(marker) if drafted else None,
        'requested_by': 'tester',
        'created_at': '2026-12-02 00:00:00',
        'tenant_id': 1,
    })


def _correct_header(ds, extraction_id):
    ds.insert('attachment_extraction_fields', {
        'extraction_id': extraction_id, 'field_key': 'gross_amount',
        'line_no': 0, 'field_value': '113', 'value_type': 'number',
        'confidence': 0.9, 'is_inferred': 0, 'is_ambiguous': 0,
        'corrected_by': 'tester', 'corrected_at': '2026-12-02 01:00:00',
        'tenant_id': 1})


def test_summary_counts_and_channels(ds):
    _extraction(ds, 'a', C.STATUS_SUCCEEDED, 'xml', 100, drafted=True)
    _extraction(ds, 'b', C.STATUS_SUCCEEDED, 'xml', 300)
    _extraction(ds, 'c', C.STATUS_SUCCEEDED, 'ocr', 500, drafted=True)
    _extraction(ds, 'd', C.STATUS_FAILED, 'ocr', 200,
                error_code='extraction_timeout')
    _extraction(ds, 'e', C.STATUS_FAILED, 'ocr', 900,
                error_code='extraction_timeout')

    data = metrics.summary(ds)
    assert data['total'] == 5
    assert data['succeeded'] == 3
    assert data['failed'] == 2
    assert data['success_rate'] == pytest.approx(0.6)
    assert data['by_status'] == {C.STATUS_SUCCEEDED: 3, C.STATUS_FAILED: 2}

    xml = next(c for c in data['channels'] if c['channel'] == 'xml')
    assert xml['total'] == 2
    assert xml['success_rate'] == 1.0
    assert xml['avg_duration_ms'] == 200.0
    assert xml['p50_ms'] == 100
    assert xml['p95_ms'] == 300

    ocr = next(c for c in data['channels'] if c['channel'] == 'ocr')
    assert ocr['total'] == 3
    assert ocr['succeeded'] == 1
    assert ocr['failed'] == 2

    assert data['failures'][0]['error_code'] == 'extraction_timeout'
    assert data['failures'][0]['count'] == 2
    assert data['failures'][0]['share'] == pytest.approx(0.4)


def test_stp_counts_untouched_drafts(ds):
    first = _extraction(ds, 'a', C.STATUS_SUCCEEDED, 'xml', 100, drafted=True)
    _correct_header(ds, first)
    _extraction(ds, 'b', C.STATUS_SUCCEEDED, 'xml', 100, drafted=True)
    _extraction(ds, 'c', C.STATUS_SUCCEEDED, 'ocr', 100)

    data = metrics.summary(ds)
    assert data['draft_created'] == 2
    assert data['stp']['untouched_drafts'] == 1
    assert data['stp']['rate'] == pytest.approx(1 / 3, abs=1e-4)


def test_date_range_filters(ds):
    _extraction(ds, 'a', C.STATUS_SUCCEEDED, 'xml', 100)

    data = metrics.summary(ds, date_from='2000-01-01', date_to='2000-01-02')
    assert data['total'] == 0