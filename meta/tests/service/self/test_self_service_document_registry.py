# -*- coding: utf-8 -*-
"""P1-K17: 公开核验生产装配（person_documents 适配器）。

覆盖：跨租户按 verify_code 查找、active/expired/revoked 映射、白名单字段。
# ALLOW_RAW_SQL: 隔离临时库直接建表/插桩。
"""

import sqlite3

import pytest

from meta.core import document_verify_code as codes
from meta.core.sql_adapters import SQLiteAdapter
from meta.services import document_verification_service as verification
from meta.services.self_service_document_registry import (
    PersonDocumentRegistry,
    configure_person_document_registry,
)
from meta.tests.shared.schema_subset import create_tables

pytestmark = pytest.mark.unit

TABLES = ['person_documents', 'person_document_types']

_INSERT_DOC = (
    "INSERT INTO person_documents (person_id, document_type_code, "
    "document_ref, issue_date, expiry_date, issuing_authority, status, "
    "verify_code, tenant_id) VALUES (?, 'employment_certificate', ?, ?, ?, "
    "?, ?, ?, ?)")


@pytest.fixture()
def world(tmp_path):
    db_path = tmp_path / 'registry.db'
    conn = sqlite3.connect(str(db_path))
    create_tables(conn, TABLES)
    for tenant_id in (1, 2):
        conn.execute(
            "INSERT INTO person_document_types (tenant_id, code, name, "
            "category, number_prefix, validity_months, template_code, "
            "is_self_service, status) VALUES (?, 'employment_certificate', "
            "'在职证明', 'certificate', 'EC', 1, "
            "'employment_certificate.v1', 1, 'active')", (tenant_id,))
    conn.commit()
    conn.close()

    adapter = SQLiteAdapter()
    adapter.connect(path=str(db_path))
    verification.reset_registry()
    yield adapter
    verification.reset_registry()
    adapter.disconnect()


def test_configure_person_document_registry_wires_real_adapter(world):
    configure_person_document_registry()

    assert isinstance(verification.get_registry(), PersonDocumentRegistry)


def test_valid_code_returns_whitelist_from_person_documents(world):
    code = codes.new_code()
    world.execute(_INSERT_DOC, (
        201, 'self/1/101/202612/x.pdf', '2026-12-01', '2099-12-31',
        '示例科技有限公司', 'active', code, 1))
    configure_person_document_registry()

    body = verification.verify(world, code)

    assert body == {
        'result': 'valid',
        'document_type': '在职证明',
        'issue_date': '2026-12-01',
        'issuer': '示例科技有限公司',
    }


def test_cross_tenant_lookup_by_verify_code(world):
    code = codes.new_code()
    world.execute(_INSERT_DOC, (
        202, 'self/2/101/202612/x.pdf', '2026-12-01', '2099-12-31',
        '示例科技有限公司', 'active', code, 2))
    configure_person_document_registry()

    body = verification.verify(world, code.lower())

    assert body['result'] == 'valid'
    assert body['document_type'] == '在职证明'


def test_expired_and_revoked_status_mapping(world):
    expired_code = codes.new_code()
    revoked_code = codes.new_code()
    world.execute(_INSERT_DOC, (
        201, 'self/1/101/x.pdf', '2026-12-01', '2000-01-01',
        '示例科技有限公司', 'active', expired_code, 1))
    world.execute(_INSERT_DOC, (
        201, 'self/1/101/y.pdf', '2026-12-01', '2099-12-31',
        '示例科技有限公司', 'revoked', revoked_code, 1))
    configure_person_document_registry()

    assert verification.verify(world, expired_code)['result'] == 'expired'
    assert verification.verify(world, revoked_code)['result'] == 'invalid'


def test_unknown_code_returns_not_found(world):
    configure_person_document_registry()

    assert verification.verify(world, codes.new_code()) == {
        'result': 'not_found'}