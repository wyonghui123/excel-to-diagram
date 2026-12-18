# ALLOW_RAW_SQL: 用例在内存库自建 locations / receipts / tasks 与 v565 门店收货确认表
# -*- coding: utf-8 -*-
"""零售 R2：门店收货确认（store_receipt_service）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §4.4.12 / §7 R2 /
      §12.3 服务落点

硬验收（R2 ③ 的收货侧）：差异必须生成 ``tasks``，不允许静默确认；
收货数量事实仍在 receipts / receipt_lines，本表只存店侧确认与差异。
"""

import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

from meta.migrations.v565__retail_store_inventory_works import TABLE_NOTE_SQL  # noqa: E402
from meta.services.retail_common import RetailError  # noqa: E402
from meta.services.store_receipt_service import StoreReceiptService  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

STORE_ID = 10
OTHER_STORE_ID = 13
EMPLOYEE_ID = 7
RECEIPT_POSTED_ID = 1
RECEIPT_DRAFT_ID = 2
RECEIPT_OTHER_STORE_ID = 3
RECEIVED_AT = '2026-12-14 09:30:00'

LOCATIONS_DDL = """
CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    location_type TEXT,
    warehouse_role TEXT,
    status TEXT DEFAULT 'active',
    tenant_id INTEGER
)
"""

RECEIPTS_DDL = """
CREATE TABLE IF NOT EXISTS receipts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_no TEXT,
    status TEXT,
    deliver_to_location_id INTEGER,
    source_doc_type TEXT,
    source_doc_id INTEGER,
    tenant_id INTEGER
)
"""

TASKS_DDL = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    origin_key TEXT,
    title TEXT,
    description TEXT,
    type TEXT,
    status TEXT,
    priority TEXT,
    executor_type TEXT,
    assign_policy TEXT,
    inputs TEXT,
    doc_ref TEXT,
    doc_ref_type TEXT,
    doc_ref_id TEXT,
    created_by TEXT,
    created_at TEXT,
    tenant_id INTEGER
)
"""


def _build_env():
    conn = _p2_mem_conn()
    conn.execute(LOCATIONS_DDL)
    conn.execute(RECEIPTS_DDL)
    conn.execute(TASKS_DDL)
    conn.execute(TABLE_NOTE_SQL)
    ds = MemDataSource(conn)
    for loc_id in (STORE_ID, OTHER_STORE_ID):
        ds.insert('locations', {
            'id': loc_id, 'code': 'L%s' % loc_id, 'name': '地点%s' % loc_id,
            'location_type': 'warehouse', 'warehouse_role': 'store',
            'status': 'active', 'tenant_id': 1})
    ds.insert('receipts', {
        'id': RECEIPT_POSTED_ID, 'receipt_no': 'RC-001', 'status': 'posted',
        'deliver_to_location_id': STORE_ID,
        'source_doc_type': 'transfer_order', 'source_doc_id': 88,
        'tenant_id': 1})
    ds.insert('receipts', {
        'id': RECEIPT_DRAFT_ID, 'receipt_no': 'RC-002', 'status': 'draft',
        'deliver_to_location_id': STORE_ID, 'tenant_id': 1})
    ds.insert('receipts', {
        'id': RECEIPT_OTHER_STORE_ID, 'receipt_no': 'RC-003', 'status': 'posted',
        'deliver_to_location_id': OTHER_STORE_ID, 'tenant_id': 1})
    return {'conn': conn, 'ds': ds, 'service': StoreReceiptService(ds)}


@pytest.fixture
def env():
    context = _build_env()
    yield context
    context['conn'].close()


def _payload(receipt_id=RECEIPT_POSTED_ID, store_id=STORE_ID, **overrides):
    payload = {
        'receipt_id': receipt_id,
        'store_id': store_id,
        'received_by_employee_id': EMPLOYEE_ID,
        'received_at': RECEIVED_AT,
    }
    payload.update(overrides)
    return payload


def _error_code(exc_info):
    return exc_info.value.code


def _task_rows(env):
    return env['ds'].query('SELECT * FROM tasks')


def test_create_note_is_draft_with_zero_variance(env):
    note = env['service'].create_note(_payload())
    assert note['receipt_id'] == RECEIPT_POSTED_ID
    assert note['status'] == 'draft'
    assert note['variance_qty'] == 0
    assert note['variance_amount'] == 0
    assert note['dispute_task_id'] is None


def test_create_note_rejects_duplicate_receipt(env):
    env['service'].create_note(_payload())
    with pytest.raises(RetailError) as exc_info:
        env['service'].create_note(_payload())
    assert _error_code(exc_info) == 'RECEIPT_NOTE_DUPLICATE'


def test_create_note_requires_posted_receipt(env):
    with pytest.raises(RetailError) as exc_info:
        env['service'].create_note(_payload(receipt_id=RECEIPT_DRAFT_ID))
    assert _error_code(exc_info) == 'RECEIPT_NOT_POSTED'


def test_create_note_rejects_store_mismatch(env):
    with pytest.raises(RetailError) as exc_info:
        env['service'].create_note(_payload(receipt_id=RECEIPT_OTHER_STORE_ID))
    assert _error_code(exc_info) == 'RECEIPT_NOTE_STORE_MISMATCH'


def test_confirm_without_variance_is_confirmed_and_immutable(env):
    note = env['service'].create_note(_payload())
    confirmed = env['service'].confirm_note(note['id'], actor='tester')
    assert confirmed['status'] == 'confirmed'
    assert _task_rows(env) == []

    with pytest.raises(RetailError) as exc_info:
        env['service'].confirm_note(note['id'], actor='tester')
    assert _error_code(exc_info) == 'RECEIPT_NOTE_IMMUTABLE'


def test_confirm_with_variance_creates_dispute_task(env):
    note = env['service'].create_note(_payload())
    disputed = env['service'].confirm_note(
        note['id'], {'variance_qty': -2, 'variance_amount': -36.5},
        actor='tester')
    assert disputed['status'] == 'disputed'
    assert disputed['variance_qty'] == -2
    assert disputed['variance_amount'] == -36.5
    assert disputed['dispute_task_id']

    tasks = _task_rows(env)
    assert len(tasks) == 1
    assert tasks[0]['id'] == disputed['dispute_task_id']
    assert tasks[0]['origin_key'] == 'retail_receipt_note:%s' % note['id']
    assert tasks[0]['doc_ref_type'] == 'store_receipt_note'
    assert tasks[0]['status'] == 'pending'


def test_dispute_task_is_idempotent_by_origin_key(env):
    note = env['service'].create_note(_payload())
    first = env['service'].confirm_note(
        note['id'], {'variance_qty': 1}, actor='tester')
    again = env['service']._ensure_dispute_task(
        env['service'].require_note(note['id']),
        env['service'].require_receipt(RECEIPT_POSTED_ID), 1, 0, 'tester')
    assert again == first['dispute_task_id']
    assert len(_task_rows(env)) == 1

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
