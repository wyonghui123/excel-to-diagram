# -*- coding: utf-8 -*-
"""查验登记 / 批量导入（M3 T3-4）：按 invoice_identity 单事务 fan-out。"""

import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v269__platform_attachment as v269
from meta.migrations import v430__document_extraction as v430
from meta.services.document_extraction import compliance
from meta.services.document_extraction import constants as C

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

IDENTITY_A = '044031900111-12345678'
IDENTITY_B = '044031900222-87654321'


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'extraction_compliance.db'
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(ENUM_DDL)
        conn.commit()
    finally:
        conn.close()
    assert v269.migrate(path) is True
    assert v430.migrate(path) is True
    return get_data_source('sqlite', database=str(path))


def _attach(ds, sha):
    return ds.insert('attachments', {
        'original_file_name': 'invoice.xml',
        'mime_type': 'application/xml',
        'size_bytes': 10,
        'sha256': sha,
        'storage_key': '',
        'category': 'invoice_image',
        'status': 'active',
        'uploaded_by': 'tester',
        'uploaded_at': '2026-12-02 00:00:00',
    })


def _extraction(ds, *, sha, version, invoice_identity=None):
    attachment_id = _attach(ds, sha)
    return ds.insert('attachment_extractions', {
        'attachment_id': attachment_id,
        'attachment_sha256': sha,
        'engine': 'rapidocr',
        'engine_version': version,
        'channel': C.CHANNEL_XML,
        'jurisdiction': C.JURISDICTION_CN,
        'invoice_identity': invoice_identity,
        'status': C.STATUS_SUCCEEDED,
        'tenant_id': 1,
    })


def test_verification_fans_out_to_same_identity(ds):
    first = _extraction(ds, sha='1' * 64, version='1',
                        invoice_identity=IDENTITY_A)
    second = _extraction(ds, sha='2' * 64, version='2',
                         invoice_identity=IDENTITY_A)
    other = _extraction(ds, sha='3' * 64, version='3',
                        invoice_identity=IDENTITY_B)

    touched = compliance.apply_verification(
        ds, ds.find_by_id('attachment_extractions', first),
        {'verify_status': C.VERIFY_VERIFIED}, C.VERIFY_CHANNEL_MANUAL,
        tenant_id=1)

    assert sorted(touched) == sorted([first, second])
    for extraction_id in (first, second):
        row = ds.find_by_id('attachment_extractions', extraction_id)
        assert row['verify_status'] == C.VERIFY_VERIFIED
        assert row['verify_channel'] == C.VERIFY_CHANNEL_MANUAL
        assert row['verified_at']
    untouched = ds.find_by_id('attachment_extractions', other)
    assert untouched['verify_status'] == C.VERIFY_UNVERIFIED


def test_verification_without_identity_only_updates_self(ds):
    solo = _extraction(ds, sha='4' * 64, version='4', invoice_identity=None)
    touched = compliance.apply_verification(
        ds, ds.find_by_id('attachment_extractions', solo),
        {'verify_status': C.VERIFY_MISMATCH}, C.VERIFY_CHANNEL_MANUAL,
        tenant_id=1)
    assert touched == [solo]
    row = ds.find_by_id('attachment_extractions', solo)
    assert row['verify_status'] == C.VERIFY_MISMATCH
    assert row['verified_at']


def test_invalid_verify_status_rejected(ds):
    extraction_id = _extraction(ds, sha='5' * 64, version='5',
                                invoice_identity=IDENTITY_A)
    with pytest.raises(compliance.ComplianceError) as exc:
        compliance.apply_verification(
            ds, ds.find_by_id('attachment_extractions', extraction_id),
            {'verify_status': 'maybe'}, C.VERIFY_CHANNEL_MANUAL, tenant_id=1)
    assert exc.value.code == 'data_invalid'
    assert exc.value.status == 400


def test_find_rows_by_identity_is_tenant_scoped(ds):
    first = _extraction(ds, sha='6' * 64, version='6',
                        invoice_identity=IDENTITY_A)
    _extraction(ds, sha='7' * 64, version='7', invoice_identity=IDENTITY_B)

    rows = compliance.find_rows_by_identity(ds, IDENTITY_A, tenant_id=1)
    assert [int(row['id']) for row in rows] == [first]
    assert compliance.find_rows_by_identity(ds, 'none', tenant_id=1) == []