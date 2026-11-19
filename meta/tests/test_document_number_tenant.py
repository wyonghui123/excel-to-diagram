# -*- coding: utf-8 -*-
"""单号序列租户隔离（P0-C）。

覆盖：
  · 两租户同 code 各自从起始值起号，互不影响；
  · 外部单号唯一性校验按租户判定（他租户已用单号不算重复）。
"""

import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.tenant_context import tenant_scope
from meta.core.tenant_sql_guard import reset_tenant_column_cache
from meta.services.document_number_service import (
    DocumentNumberError,
    DocumentNumberService,
)
from meta.tests.inventory_test_doubles import MemDS, build_db


def _ds():
    conn = build_db()
    conn.execute('CREATE TABLE IF NOT EXISTS type_definitions '
                 '(id INTEGER PRIMARY KEY, number_sequence_id INTEGER, '
                 'scope_bo TEXT, level TEXT)')
    conn.execute('ALTER TABLE number_sequences '
                 'ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1')
    for tenant_id in (1, 2):
        conn.execute(
            'INSERT INTO number_sequences '
            '(code, pattern, scope_fields, date_field, start_value, on_exhaust, '
            'status, tenant_id) VALUES '
            "('TRS', 'TS-{SEQ:4}', '', 'ship_date', 1, 'error', 'active', ?)",
            [tenant_id])
    conn.commit()
    reset_tenant_column_cache()
    return MemDS(conn)


def test_sequence_counters_are_isolated_per_tenant():
    service = DocumentNumberService(_ds())

    with tenant_scope(2):
        first = service.allocate_for(
            'transfer_shipment', {'ship_date': '2026-11-06'}, required=True)
        second = service.allocate_for(
            'transfer_shipment', {'ship_date': '2026-11-06'}, required=True)

    with tenant_scope(1):
        other = service.allocate_for(
            'transfer_shipment', {'ship_date': '2026-11-06'}, required=True)

    assert first == 'TS-0001'
    assert second == 'TS-0002'
    assert other == 'TS-0001'


def test_external_number_uniqueness_is_tenant_scoped(monkeypatch):
    ds = _ds()
    ds.execute('CREATE TABLE demo_docs '
               '(id INTEGER PRIMARY KEY, doc_no TEXT, '
               'tenant_id INTEGER NOT NULL DEFAULT 1)')
    ds.execute("INSERT INTO demo_docs (id, doc_no, tenant_id) "
               "VALUES (1, 'TS-0001', 1)")
    ds.commit()
    reset_tenant_column_cache()

    import meta.core.tenant_sql_guard as guard
    monkeypatch.setattr(guard, 'TENANT_SCOPED_TABLES',
                        set(guard.TENANT_SCOPED_TABLES) | {'demo_docs'})

    service = DocumentNumberService(ds)
    config = {'no_field': 'doc_no'}

    with tenant_scope(1):
        with pytest.raises(DocumentNumberError) as excinfo:
            service._assert_unique('demo_docs', 'doc_no', 'TS-0001', None, config)
        assert excinfo.value.rule == 'NUMBER_DUPLICATE'

    with tenant_scope(2):
        service._assert_unique('demo_docs', 'doc_no', 'TS-0001', None, config)
