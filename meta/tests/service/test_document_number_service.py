# -*- coding: utf-8 -*-
"""单据取号唯一入口：解析序列 / 幂等 / 失败策略 / 租户隔离（P0-C）。

租户隔离覆盖：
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


def _ds(with_sequence=True, tenants=None):
    conn = build_db()
    conn.execute(
        'CREATE TABLE IF NOT EXISTS type_definitions '
        '(id INTEGER PRIMARY KEY, number_sequence_id INTEGER, '
        'scope_bo TEXT, level TEXT)')
    conn.execute(
        'CREATE TABLE IF NOT EXISTS number_sequences '
        '(id INTEGER PRIMARY KEY, code TEXT, pattern TEXT, '
        'scope_fields TEXT, date_field TEXT, start_value INTEGER, '
        'on_exhaust TEXT)')
    if tenants is not None:
        conn.execute('ALTER TABLE number_sequences '
                     'ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1')
        for tenant_id in tenants:
            conn.execute(
                'INSERT INTO number_sequences '
                '(code, pattern, scope_fields, date_field, start_value, '
                'on_exhaust, status, tenant_id) VALUES '
                "('TRS', 'TS-{SEQ:4}', '', 'ship_date', 1, 'error', 'active', ?)",
                [tenant_id])
        conn.commit()
        reset_tenant_column_cache()
        return MemDS(conn)
    if with_sequence:
        conn.execute('INSERT INTO type_definitions '
                     '(id, number_sequence_id) VALUES (1, 11)')
        conn.execute(
            'INSERT INTO number_sequences '
            '(id, code, pattern, scope_fields, date_field, start_value, '
            'on_exhaust) VALUES '
            "(11, 'TO', 'TO-{SEQ:4}', '', 'transfer_date', 1, 'error')")
    conn.commit()
    return MemDS(conn)


def test_allocate_is_idempotent_when_number_present():
    service = DocumentNumberService(_ds(with_sequence=False))
    assert service.allocate_for(
        'transfer_order', {'transfer_order_no': 'TO-1'}, required=True) is None


def test_allocate_uses_type_sequence():
    number = DocumentNumberService(_ds()).allocate_for(
        'transfer_order',
        {'document_type_id': 1, 'transfer_date': '2026-11-06'})
    assert number.startswith('TO-')


def test_missing_sequence_is_silent_by_default():
    service = DocumentNumberService(_ds(with_sequence=False))
    assert service.allocate_for(
        'transfer_order',
        {'document_type_id': 9, 'transfer_date': '2026-11-06'}) is None


def test_missing_sequence_raises_when_required():
    service = DocumentNumberService(_ds(with_sequence=False))
    with pytest.raises(DocumentNumberError) as exc:
        service.allocate_for(
            'transfer_order',
            {'document_type_id': 9, 'transfer_date': '2026-11-06'},
            required=True)
    assert exc.value.rule == 'NUMBER_SEQUENCE_UNAVAILABLE'
    assert exc.value.field_name == 'transfer_order_no'


def test_missing_date_never_hits_sequence():
    service = DocumentNumberService(_ds())
    assert service.allocate_for('transfer_order', {'document_type_id': 1}) is None


def test_shipment_falls_back_to_sequence_code():
    ds = _ds(with_sequence=False)
    ds.execute(
        'INSERT INTO number_sequences '
        '(id, code, pattern, scope_fields, date_field, start_value, '
        'on_exhaust) VALUES '
        "(21, 'TRS', 'TS-{SEQ:4}', '', 'ship_date', 1, 'error')")
    ds.commit()
    number = DocumentNumberService(ds).allocate_for(
        'transfer_shipment', {'ship_date': '2026-11-06'}, required=True)
    assert number.startswith('TS-')


def test_unknown_object_raises():
    with pytest.raises(DocumentNumberError):
        DocumentNumberService(_ds()).allocate_for('no_such_doc', {})


def test_sequence_counters_are_isolated_per_tenant():
    service = DocumentNumberService(_ds(tenants=(1, 2)))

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
    ds = _ds(tenants=(1, 2))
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