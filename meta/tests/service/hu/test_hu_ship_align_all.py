# -*- coding: utf-8 -*-
"""HU 收货装箱一致性 + 发运内容匹配（PR-2/PR-3，FR-002/FR-003）。

合并自 test_hu_receipt_alignment / test_hu_ship_content。
两者均为 unit 标记，autouse 需开启 HARDENING、关闭 BATCH_SERIAL_HU_ALIGNMENT；
各用例内部按需 _enable(True) 开启对齐校验。

ALLOW_RAW_SQL: 测试替身直接造假收货/交货单据、批次行与 document_hu_links；
仅豁免本文件。
"""

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

from meta.core.feature_flags import clear_cache, set_flag  # noqa: E402
from meta.services.handling_unit_service import (  # noqa: E402
    HandlingUnitError,
    document_links_ready,
)
from meta.tests.hu_test_doubles import (  # noqa: E402
    add_item,
    add_serial,
    build_db,
    ds,
    link_receipt_serial,
    service,
)

LINK_DDL = """
CREATE TABLE IF NOT EXISTS document_hu_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_type TEXT NOT NULL,
    doc_id INTEGER NOT NULL,
    line_id INTEGER,
    hu_id INTEGER NOT NULL,
    direction TEXT NOT NULL,
    link_type TEXT NOT NULL DEFAULT 'packed',
    tentative INTEGER NOT NULL DEFAULT 0,
    qty REAL,
    org_id INTEGER,
    created_at TEXT NOT NULL,
    created_by TEXT,
    updated_at TEXT,
    remark TEXT
)
"""

LINK_INDEX = """
CREATE UNIQUE INDEX IF NOT EXISTS uq_document_hu_link ON document_hu_links(
    doc_type, doc_id, COALESCE(line_id, 0), hu_id, direction)
"""


@pytest.fixture(autouse=True)
def _reset_flags():
    set_flag('ENABLE_HU_SSOT_HARDENING', True)
    set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', False)
    yield
    clear_cache()


def _enable(on=True):
    set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', on)


def _force_param(monkeypatch, svc, code, value):
    original = svc._param

    def fake(param_code, default, org_id=None):
        if param_code == code:
            return value
        return original(param_code, default, org_id=org_id)

    monkeypatch.setattr(svc, '_param', fake)


def _exceptions(conn):
    return [(row['error_code'], row['stage']) for row in ds(conn).query(
        'SELECT error_code, stage FROM hu_exceptions ORDER BY id')]


# ---------------------------------------------------------------------------
# 收货装箱一致性（原 test_hu_receipt_alignment.py）
# ---------------------------------------------------------------------------

def _enable_links(conn):
    ds(conn).execute(LINK_DDL)
    ds(conn).execute(LINK_INDEX)
    assert document_links_ready(ds(conn))


def _receipt_line(conn, qty=1, hu_no='HU-R', lot_no=None, item_id=900):
    ds(conn).execute(
        "INSERT INTO receipts (id, receipt_no, org_id, status) "
        "VALUES (1, 'RC-1', 1, 'posted')")
    ds(conn).execute(
        "INSERT INTO receipt_lines (id, receipt_id, item_id, qty_received, "
        "qty_rejected, lot_no, hu_no, hu_type, putaway_location_id, status) "
        "VALUES (1, 1, ?, ?, 0, ?, ?, 'carton', 7, 'open')",
        [item_id, qty, lot_no, hu_no])


def _links(conn):
    return ds(conn).query(
        'SELECT * FROM document_hu_links ORDER BY id')


# ----------------------------------------------------------------------
# 关闭态：link.qty 仍取净收量（零侵入）
# ----------------------------------------------------------------------
def test_flag_off_keeps_net_received_link_qty():
    conn = build_db()
    add_item(conn)
    _enable_links(conn)
    _receipt_line(conn, qty=1)
    serial_id = add_serial(conn)
    link_receipt_serial(conn, 1, 1, serial_id)
    svc = service(conn)

    result = svc.pack_receipt(1)

    assert result['packed'] == 1
    assert result['skipped_lines'] == []
    links = _links(conn)
    assert len(links) == 1 and links[0]['qty'] == 1


# ----------------------------------------------------------------------
# 开启态：link.qty = 实装量
# ----------------------------------------------------------------------
def test_flag_on_writes_actual_packed_qty():
    conn = build_db()
    add_item(conn)
    _enable_links(conn)
    _receipt_line(conn, qty=2)
    _enable(True)
    svc = service(conn)

    result = svc.pack_receipt(1)

    assert result['packed'] == 1
    links = _links(conn)
    assert len(links) == 1 and links[0]['qty'] == 2
    assert _exceptions(conn) == []


def test_underpack_line_recorded_in_skipped_lines():
    conn = build_db()
    add_item(conn)
    _enable_links(conn)
    _receipt_line(conn, qty=2)
    serial_id = add_serial(conn)  # 只登记 1 个序列，净收 2
    link_receipt_serial(conn, 1, 1, serial_id)
    _enable(True)
    svc = service(conn)

    result = svc.pack_receipt(1)

    assert result['packed'] == 0
    assert result['skipped_lines'] == [
        {'line_id': 1, 'reason': 'CONTENT_INCOMPLETE', 'hu_no': 'HU-R'}]
    assert _links(conn) == []


# ----------------------------------------------------------------------
# 开启态：sealed 复用分支校验 link.qty
# ----------------------------------------------------------------------
def _sealed_hu_with_one_serial(conn):
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-R', 'org_id': 1, 'location_id': 7})
    serial_id = add_serial(conn)
    svc.pack(hu['id'], [{'serial_id': serial_id}])
    svc.seal(hu['id'])
    return svc, hu['id']


def test_sealed_reuse_qty_mismatch_warns(monkeypatch):
    conn = build_db()
    add_item(conn)
    _enable_links(conn)
    _receipt_line(conn, qty=2)
    _enable(True)
    svc, hu_id = _sealed_hu_with_one_serial(conn)
    _force_param(monkeypatch, svc, 'hu.pack.under_pack_mode', 'warn')

    result = svc.pack_receipt(1)

    assert result['packed'] == 1
    assert len(_links(conn)) == 1 and _links(conn)[0]['qty'] == 1
    assert _links(conn)[0]['hu_id'] == hu_id
    assert ('CONTENT_INCOMPLETE', 'pack') in _exceptions(conn)


def test_sealed_reuse_qty_mismatch_block_raises(monkeypatch):
    conn = build_db()
    add_item(conn)
    _enable_links(conn)
    _receipt_line(conn, qty=2)
    _enable(True)
    svc, _hu_id = _sealed_hu_with_one_serial(conn)
    _force_param(monkeypatch, svc, 'hu.pack.under_pack_mode', 'block')

    with pytest.raises(HandlingUnitError) as exc:
        svc.pack_receipt(1)

    assert exc.value.rule == 'HU_PACK_CONTENT_INCOMPLETE'
    assert _links(conn) == []


def test_sealed_reuse_link_idempotent_on_repost():
    conn = build_db()
    add_item(conn)
    _enable_links(conn)
    _receipt_line(conn, qty=1)
    _enable(True)
    svc, _hu_id = _sealed_hu_with_one_serial(conn)

    first = svc.pack_receipt(1)
    second = svc.pack_receipt(1)

    assert first['packed'] == second['packed'] == 1
    links = _links(conn)
    assert len(links) == 1 and links[0]['qty'] == 1


# ----------------------------------------------------------------------
# 开启态：批次缺失的行跳过 / 入队
# ----------------------------------------------------------------------
def test_batch_missing_line_skipped_in_block_mode():
    conn = build_db()
    add_item(conn)
    _enable_links(conn)
    _receipt_line(conn, qty=1, lot_no='NO-SUCH-LOT')
    _enable(True)
    svc = service(conn)

    result = svc.pack_receipt(1)

    assert result['packed'] == 0
    assert result['skipped_lines'] == [
        {'line_id': 1, 'reason': 'HU_BATCH_NOT_FOUND', 'hu_no': 'HU-R'}]
    assert _links(conn) == []
    assert ds(conn).query('SELECT id FROM handling_units') == []


def test_batch_missing_line_packs_in_warn_mode(monkeypatch):
    conn = build_db()
    add_item(conn)
    _enable_links(conn)
    _receipt_line(conn, qty=1, lot_no='NO-SUCH-LOT')
    _enable(True)
    svc = service(conn)
    _force_param(monkeypatch, svc, 'hu.pack.batch_missing_mode', 'warn')

    result = svc.pack_receipt(1)

    assert result['packed'] == 1
    content = ds(conn).query(
        'SELECT batch_id FROM handling_unit_items WHERE content_type = ?',
        ['material'])[0]
    assert content['batch_id'] is None
    assert ('BATCH_UNRESOLVED', 'pack') in _exceptions(conn)


# ----------------------------------------------------------------------
# T7：pack_line 行数量口径可覆盖（收货行无 qty 列）
# ----------------------------------------------------------------------
def test_pack_line_accepts_line_qty_override():
    conn = build_db()
    add_item(conn)
    _enable_links(conn)
    _receipt_line(conn, qty=5)
    _enable(True)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-PL', 'org_id': 1, 'location_id': 7})

    svc.pack_line('receipt', 1, 1, hu['id'], qty=2, line_qty=5)
    assert _links(conn)[0]['qty'] == 2

    with pytest.raises(HandlingUnitError) as exc:
        svc.pack_line('receipt', 1, 1, hu['id'], qty=4, line_qty=5)

    assert exc.value.rule == 'HU_LINK_QTY_EXCEEDED'


# ---------------------------------------------------------------------------
# 发运内容匹配（原 test_hu_ship_content.py）
# ---------------------------------------------------------------------------

def _batch(conn, batch_id=1, batch_no='LOT-1', item_id=900, org_id=1):
    ds(conn).execute(
        'INSERT INTO batches (id, batch_no, item_id, org_id) '
        'VALUES (?, ?, ?, ?)', [batch_id, batch_no, item_id, org_id])


def _sealed_hu(conn, content):
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-S', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], content)
    svc.seal(hu['id'])
    return svc, hu['id']


def _status(conn, hu_id):
    return ds(conn).query(
        'SELECT status FROM handling_units WHERE id = ?', [hu_id])[0]['status']


def _event_count(conn):
    return ds(conn).query(
        'SELECT COUNT(*) AS total FROM hu_transactions')[0]['total']


def _ship(svc, hu_id, contexts=None):
    return svc.ship_hu(hu_id, None, None, line_contexts=contexts)


# ----------------------------------------------------------------------
# 关闭态：不做内容校验（零侵入）
# ----------------------------------------------------------------------
def test_flag_off_skips_content_validation():
    conn = build_db()
    add_item(conn)
    svc, hu_id = _sealed_hu(conn, [{'item_id': 900, 'qty': 2}])

    result = _ship(svc, hu_id, [{'line_id': 1, 'item_id': 901, 'qty': 9}])

    assert result['status'] == 'shipped'
    assert _exceptions(conn) == []


# ----------------------------------------------------------------------
# 开启态：block 抛错，且状态 / 事件不变
# ----------------------------------------------------------------------
def test_item_mismatch_blocks_and_keeps_state():
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc, hu_id = _sealed_hu(conn, [{'item_id': 900, 'qty': 2}])
    events = _event_count(conn)

    with pytest.raises(HandlingUnitError) as exc:
        _ship(svc, hu_id, [{'line_id': 1, 'item_id': 901, 'qty': 2}])

    assert exc.value.rule == 'HU_SHIP_CONTENT_MISMATCH'
    assert _status(conn, hu_id) == 'sealed'
    assert _event_count(conn) == events


def test_batch_mismatch_blocks_ship():
    conn = build_db()
    add_item(conn)
    _enable(True)
    _batch(conn, batch_id=1, batch_no='LOT-1')
    _batch(conn, batch_id=2, batch_no='LOT-2')
    svc, hu_id = _sealed_hu(
        conn, [{'item_id': 900, 'batch_id': 1, 'qty': 2}])

    with pytest.raises(HandlingUnitError) as exc:
        _ship(svc, hu_id, [{'line_id': 1, 'item_id': 900, 'batch_id': 2,
                            'qty': 2}])

    assert exc.value.rule == 'HU_SHIP_BATCH_MISMATCH'
    assert _status(conn, hu_id) == 'sealed'


def test_qty_mismatch_blocks_ship():
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc, hu_id = _sealed_hu(conn, [{'item_id': 900, 'qty': 5}])

    with pytest.raises(HandlingUnitError) as exc:
        _ship(svc, hu_id, [{'line_id': 1, 'item_id': 900, 'qty': 4}])

    assert exc.value.rule == 'HU_SHIP_QTY_MISMATCH'
    assert _status(conn, hu_id) == 'sealed'


def test_material_outside_lines_blocks_ship():
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc, hu_id = _sealed_hu(
        conn, [{'item_id': 900, 'qty': 5}, {'item_id': 901, 'qty': 1}])

    with pytest.raises(HandlingUnitError) as exc:
        _ship(svc, hu_id, [{'line_id': 1, 'item_id': 900, 'qty': 5}])

    assert exc.value.rule == 'HU_SHIP_CONTENT_MISMATCH'


# ----------------------------------------------------------------------
# 开启态：warn 入队；容差；多行拆批次；无批次基准
# ----------------------------------------------------------------------
def test_qty_mismatch_warn_enqueues_and_ships(monkeypatch):
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc, hu_id = _sealed_hu(conn, [{'item_id': 900, 'qty': 5}])
    _force_param(monkeypatch, svc, 'hu.ship.content_match_mode', 'warn')

    result = _ship(svc, hu_id, [{'line_id': 1, 'item_id': 900, 'qty': 4}])

    assert result['status'] == 'shipped'
    assert ('SHIP_CONTENT_MISMATCH', 'ship') in _exceptions(conn)


def test_tolerance_pct_allows_small_diff(monkeypatch):
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc, hu_id = _sealed_hu(conn, [{'item_id': 900, 'qty': 10}])
    _force_param(monkeypatch, svc, 'hu.ship.qty_tolerance_pct', 20)

    result = _ship(svc, hu_id, [{'line_id': 1, 'item_id': 900, 'qty': 9}])

    assert result['status'] == 'shipped'


def test_two_lines_cover_two_batches():
    conn = build_db()
    add_item(conn)
    _enable(True)
    _batch(conn, batch_id=1, batch_no='LOT-1')
    _batch(conn, batch_id=2, batch_no='LOT-2')
    svc, hu_id = _sealed_hu(conn, [
        {'item_id': 900, 'batch_id': 1, 'qty': 5},
        {'item_id': 900, 'batch_id': 2, 'qty': 5}])

    result = _ship(svc, hu_id, [
        {'line_id': 1, 'item_id': 900, 'batch_id': 1, 'qty': 5},
        {'line_id': 2, 'item_id': 900, 'batch_id': 2, 'qty': 5}])

    assert result['status'] == 'shipped'


def test_line_without_batch_compares_item_total_and_warns():
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc, hu_id = _sealed_hu(conn, [{'item_id': 900, 'qty': 2}])

    result = _ship(svc, hu_id, [{'line_id': 1, 'item_id': 900, 'qty': 2}])

    assert result['status'] == 'shipped'
    assert ('SHIP_CONTENT_MISMATCH', 'ship') in _exceptions(conn)


# ----------------------------------------------------------------------
# 单据接线：交货行 → 发运内容
# ----------------------------------------------------------------------
def test_ship_shipment_builds_context_from_lines():
    conn = build_db()
    add_item(conn)
    _enable(True)
    svc, _hu_id = _sealed_hu(conn, [{'item_id': 900, 'qty': 2}])
    ds(conn).execute(
        "INSERT INTO shipments (id, delivery_no, ship_from_location_id, status) "
        "VALUES (1, 'DN-1', 7, 'confirmed')")
    ds(conn).execute(
        "INSERT INTO shipment_lines (id, delivery_id, item_id, qty, hu_no, "
        "status) VALUES (1, 1, 900, 2, 'HU-S', 'confirmed')")

    result = svc.ship_shipment(1)

    assert result['shipped'] == 1