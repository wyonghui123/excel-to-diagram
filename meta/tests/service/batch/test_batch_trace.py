# -*- coding: utf-8 -*-
"""批次双向追溯（FR-008 / Phase B）。

ALLOW_RAW_SQL: 测试替身直接造批次与单据序列关系；仅豁免本文件。

trace_batch 只读，一次返回 {batch, serials, hus, documents, events}；
forward / backward 结果集合一致。
"""

import pytest

pytestmark = pytest.mark.unit

from meta.core.feature_flags import clear_cache, set_flag  # noqa: E402
from meta.services.batch_trace_service import BatchTraceService  # noqa: E402
from meta.tests.hu_test_doubles import (  # noqa: E402
    add_item,
    add_serial,
    build_db,
    ds,
    service,
)


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(autouse=True)
def _reset_flags():
    set_flag('ENABLE_HU_SSOT_HARDENING', True)
    set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', False)
    yield
    clear_cache()


def _prepare(conn):
    add_item(conn)
    ds(conn).execute(
        "INSERT INTO batches (id, batch_no, item_id, org_id) "
        "VALUES (1, 'LOT-1', 900, 1)")
    sn1 = add_serial(conn, serial_no='SN-1', batch_id=1)
    sn2 = add_serial(conn, serial_no='SN-2', batch_id=1)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-T1', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [
        {'item_id': 900, 'serial_id': sn1},
        {'item_id': 900, 'serial_id': sn2},
    ])
    ds(conn).execute(
        "INSERT INTO document_serial_links (doc_type, doc_id, line_id, "
        "serial_id, direction) VALUES ('shipment', 5, 1, ?, 'out')", [sn1])
    return svc, hu['id'], sn1, sn2


def test_trace_forward_returns_chain():
    conn = build_db()
    _svc, hu_id, sn1, sn2 = _prepare(conn)
    result = BatchTraceService(ds(conn)).trace_batch(1)
    assert result['batch']['batch_no'] == 'LOT-1'
    assert sorted(row['id'] for row in result['serials']) == [sn1, sn2]
    assert [row['id'] for row in result['hus']] == [hu_id]
    assert len(result['documents']) == 1
    assert result['documents'][0]['doc_type'] == 'shipment'
    assert result['events']


def test_trace_backward_matches_forward():
    conn = build_db()
    _prepare(conn)
    svc = BatchTraceService(ds(conn))
    forward = svc.trace_batch(1, direction='forward')
    backward = svc.trace_batch(1, direction='backward')
    assert sorted(row['id'] for row in backward['serials']) == sorted(
        row['id'] for row in forward['serials'])
    assert [row['id'] for row in backward['hus']] == [
        row['id'] for row in forward['hus']]


def test_trace_unknown_batch_returns_empty():
    conn = build_db()
    add_item(conn)
    result = BatchTraceService(ds(conn)).trace_batch(999)
    assert result == {'batch': None, 'serials': [], 'hus': [],
                      'documents': [], 'events': []}