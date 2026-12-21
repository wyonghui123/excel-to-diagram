# -*- coding: utf-8 -*-
"""质量检验服务单测（T7 / W3）。

覆盖:
  · resolve_plan 命中与无命中
  · create_manual 建单 / 快照 / 冻结 / 未完结唯一
  · save_results + complete（pass/fail）
  · cancel 恢复质量状态并释放未完结键
  · create_from_receipt 幂等
  · 服务物料拒绝
"""

import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.services.quality_decision import QualityError
from meta.services.quality_inspection_service import QualityInspectionService
from meta.tests.shared.quality_fixtures import (
    QUALITY_TABLES,
    batch_quality_status,
    insert_inspection,
    manual_payload,
    receipt_line,
    seed_quality_fixture,
    set_batch_quality_status,
)
from meta.tests.shared.schema_subset import create_tables
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def conn():
    connection = _tds.new_compat_conn()
    create_tables(connection, QUALITY_TABLES)
    seed_quality_fixture(connection)
    connection.commit()
    yield connection
    connection.close()


def _manual_payload(**overrides):
    return manual_payload(**overrides)


def _batch_status(conn, batch_id=1):
    return batch_quality_status(conn, batch_id)


def _serial_status(conn, serial_id=1):
    return conn.execute('SELECT quality_status FROM serial_numbers WHERE id=?',
                        (serial_id,)).fetchone()[0]


# ── 计划解析 ────────────────────────────────────────────────────────

def test_resolve_plan_hit(conn):
    service = QualityInspectionService(conn)
    plan = service.resolve_plan(org_id=1, item_id=1, inspection_type='receiving')
    assert plan['plan_id'] == 1
    assert plan['matched_reason'] == 'item'
    # [资产主数据 v627 T06] 排位因设备锚点插入整体后移：item=7
    assert plan['specificity_rank'] == 7


def test_resolve_plan_returns_none_for_other_item(conn):
    service = QualityInspectionService(conn)
    assert service.resolve_plan(org_id=1, item_id=999,
                               inspection_type='receiving') is None


def test_plan_hold_approve_obsolete_cycle(conn):
    """计划状态写入走 apply_state：approved → on_hold → approved → obsolete。"""
    service = QualityInspectionService(conn)
    assert service.hold_plan(1)['status'] == 'on_hold'
    # [资产主数据 v627 T06] scope key 含 equipment_id 段（7 段）
    assert service.approve_plan(1, user_id=7) == {
        'status': 'approved', 'version': 2,
        'approved_scope_key': '1|1|*|*|*|*|receiving'}
    assert service.obsolete_plan(1)['status'] == 'obsolete'
    row = conn.execute(
        'SELECT status, approved_scope_key FROM inspection_plans WHERE id=1'
    ).fetchone()
    assert row[0] == 'obsolete'
    assert row[1] is None


def test_no_plan_policy_default_block(conn):
    service = QualityInspectionService(conn)
    assert service.no_plan_policy(1) == 'block'


# ── 建单 ────────────────────────────────────────────────────────────

def test_create_manual_snapshots_and_freezes(conn):
    service = QualityInspectionService(conn)
    result = service.create_manual(_manual_payload())
    assert result['quality_status_before'] == 'unrestricted'
    inspection = service._require_inspection(result['inspection_id'])
    assert inspection['status'] == 'pending'
    assert inspection['lot_qty'] == 10
    assert inspection['plan_id'] == 2
    assert inspection['active_scope_key'] == '1|1|batch:1'
    assert inspection['source_key'].startswith('manual:')
    assert _batch_status(conn) == 'inspection'

    lines = service._lines(result['inspection_id'])
    assert len(lines) == 1
    assert lines[0]['characteristic_code'] == 'CH-DIM'
    assert float(lines[0]['lower_limit']) == 4.0


def test_create_manual_rejects_service_item(conn):
    service = QualityInspectionService(conn)
    with pytest.raises(QualityError) as exc:
        service.create_manual(_manual_payload(item_id=2))
    assert exc.value.code == 'QUALITY_SERVICE_ITEM'


def test_create_manual_rejects_second_active(conn):
    service = QualityInspectionService(conn)
    service.create_manual(_manual_payload())
    with pytest.raises(QualityError) as exc:
        service.create_manual(_manual_payload())
    assert exc.value.code == 'QUALITY_DUPLICATE_ACTIVE'


def test_create_manual_requires_anchor(conn):
    service = QualityInspectionService(conn)
    with pytest.raises(QualityError) as exc:
        service.create_manual(_manual_payload(batch_id=None))
    assert exc.value.code == 'QUALITY_NO_INVENTORY_ANCHOR'


# ── 录入 / 判定 ─────────────────────────────────────────────────────

def test_complete_pass_releases_and_frees_scope(conn):
    service = QualityInspectionService(conn)
    created = service.create_manual(_manual_payload())
    inspection_id = created['inspection_id']
    service.start(inspection_id)

    line = service._lines(inspection_id)[0]
    saved = service.save_results(inspection_id, [
        {'id': line['id'], 'result_value': '5', 'result_note': '合格'}])
    assert saved['result'] == 'pass'

    verdict = service.complete(inspection_id, 'accept')
    assert verdict == {'status': 'accepted', 'result': 'pass',
                       'disposition': 'accept', 'case_id': None}
    inspection = service._require_inspection(inspection_id)
    assert inspection['active_scope_key'] is None
    assert _batch_status(conn) == 'unrestricted'

    # 终态后可再建（未完结键已释放）
    again = service.create_manual(_manual_payload())
    assert again['inspection_id'] != inspection_id


def test_complete_fail_scrap_blocks_material(conn):
    service = QualityInspectionService(conn)
    created = service.create_manual(_manual_payload())
    inspection_id = created['inspection_id']
    service.start(inspection_id)
    line = service._lines(inspection_id)[0]
    service.save_results(inspection_id, [{'id': line['id'], 'result_value': '9'}])

    verdict = service.complete(inspection_id, 'scrap', '尺寸超差报废')
    assert verdict['status'] == 'rejected'
    assert verdict['result'] == 'fail'
    assert _batch_status(conn) == 'blocked'


def test_lot_complete_syncs_batch_serials(conn):
    """lot 处置：批次级检验冻结批内序列，判定后同步放行。"""
    service = QualityInspectionService(conn)
    inspection_id = service.create_manual(_manual_payload())['inspection_id']
    assert _serial_status(conn) == 'inspection'
    service.start(inspection_id)
    line = service._lines(inspection_id)[0]
    service.save_results(inspection_id, [{'id': line['id'], 'result_value': '5'}])
    service.complete(inspection_id, 'accept')
    assert _serial_status(conn) == 'unrestricted'
    assert _batch_status(conn) == 'unrestricted'


def test_serial_inspection_rolls_up_batch_status(conn):
    """序列级检验：批次状态按批内序列汇总（rejected → blocked）。"""
    service = QualityInspectionService(conn)
    created = service.create_manual(_manual_payload(batch_id=None, serial_id=1))
    inspection_id = created['inspection_id']
    assert _serial_status(conn) == 'inspection'
    service.start(inspection_id)
    line = service._lines(inspection_id)[0]
    service.save_results(inspection_id, [{'id': line['id'], 'result_value': '9'}])

    verdict = service.complete(inspection_id, 'rework', '尺寸超差返工')
    assert verdict['status'] == 'rejected'
    assert _serial_status(conn) == 'blocked'
    assert _batch_status(conn) == 'blocked'


def test_batch_open_inspection_guard_skips_rollup(conn):
    """批次自身有未完结批次级检验时，序列汇总只算不覆盖批次状态。"""
    from meta.services.quality_rollup import recompute_batch_quality

    set_batch_quality_status(conn, 'blocked')
    insert_inspection(conn, inspection_no='QIN-202611-900099',
                      status='in_progress', batch_id=1, serial_id=None)
    computed = recompute_batch_quality(conn, 1)
    assert computed == 'unrestricted'
    assert _batch_status(conn) == 'blocked'


class _FakeCaseService:
    def __init__(self):
        self.calls = []

    def open_case(self, payload, actor='', commit=True):
        self.calls.append(payload)
        return {'id': 777}


def test_complete_fail_opens_quality_case(conn):
    service = QualityInspectionService(conn)
    inspection_id = service.create_manual(_manual_payload())['inspection_id']
    service.start(inspection_id)
    line = service._lines(inspection_id)[0]
    service.save_results(inspection_id, [{'id': line['id'], 'result_value': '9'}])

    fake = _FakeCaseService()
    verdict = service.complete(inspection_id, 'scrap', '尺寸超差报废',
                               user_id=1, case_service=fake)
    assert verdict['status'] == 'rejected'
    assert verdict['case_id'] == 777
    assert fake.calls[0]['case_type_code'] == 'QUALITY'
    assert fake.calls[0]['source_object_type'] == 'inspection'
    assert fake.calls[0]['source_object_id'] == str(inspection_id)


def test_complete_requires_note_for_non_accept(conn):
    service = QualityInspectionService(conn)
    inspection_id = service.create_manual(_manual_payload())['inspection_id']
    service.start(inspection_id)
    line = service._lines(inspection_id)[0]
    service.save_results(inspection_id, [{'id': line['id'], 'result_value': '9'}])
    with pytest.raises(QualityError) as exc:
        service.complete(inspection_id, 'scrap', '短')
    assert exc.value.code == 'QUALITY_DISPOSITION_INVALID'


def test_complete_blocks_when_required_blank(conn):
    service = QualityInspectionService(conn)
    inspection_id = service.create_manual(_manual_payload())['inspection_id']
    service.start(inspection_id)
    with pytest.raises(QualityError) as exc:
        service.complete(inspection_id, 'accept')
    assert exc.value.code == 'QUALITY_LINE_INCOMPLETE'


def test_complete_rejects_pending(conn):
    service = QualityInspectionService(conn)
    inspection_id = service.create_manual(_manual_payload())['inspection_id']
    with pytest.raises(QualityError) as exc:
        service.complete(inspection_id, 'accept')
    assert exc.value.code == 'QUALITY_STATE_INVALID'


# ── 取消 ────────────────────────────────────────────────────────────

def test_cancel_restores_status_and_scope(conn):
    service = QualityInspectionService(conn)
    inspection_id = service.create_manual(_manual_payload())['inspection_id']
    assert _batch_status(conn) == 'inspection'
    result = service.cancel(inspection_id, '录错批次')
    assert result['quality_status_restored'] == 'unrestricted'
    assert _batch_status(conn) == 'unrestricted'
    assert service._require_inspection(inspection_id)['active_scope_key'] is None
    service.create_manual(_manual_payload())


# ── 收货幂等 ────────────────────────────────────────────────────────

def test_create_from_receipt_is_idempotent(conn):
    service = QualityInspectionService(conn)
    rows = [receipt_line()]
    first = service.create_from_receipt(100, lines=rows)
    assert len(first['created']) == 1
    second = service.create_from_receipt(100, lines=rows)
    assert second['created'] == []
    assert second['duplicates'] == first['created']


def test_create_from_receipt_skips_service_lines(conn):
    service = QualityInspectionService(conn)
    rows = [receipt_line(line_id=12, item_id=2, batch_id=None, net_qty=1,
                         receipt_no='GR-2')]
    result = service.create_from_receipt(101, lines=rows)
    assert result == {'created': [], 'skipped': [12], 'duplicates': []}


def test_void_for_source_cancels_open_inspections(conn):
    service = QualityInspectionService(conn)
    rows = [receipt_line(line_id=13, receipt_no='GR-3')]
    created = service.create_from_receipt(102, lines=rows)
    result = service.void_for_source('receipt', 102)
    assert result == {'voided': 1}
    assert service._require_inspection(created['created'][0])['status'] == 'cancelled'
    assert _batch_status(conn) == 'unrestricted'
