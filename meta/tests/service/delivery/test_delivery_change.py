# -*- coding: utf-8 -*-
"""test_delivery_change.py

T17 变更窗口（spec §2.7.15.3 G6 / §2.7.21.8 D U8）

覆盖：
  T1 三阶段判定：A 未出面单 / B 已出面单未交接 / C 已交接（箱 shipped_at / 交付单 shipped）；
  T2 提交门禁：A 允许改址；B 允许 reroute 改址但禁改数量；C 拒绝本地改址；
     已发货交付行（shipped_qty>0）禁改数量；
  T3 面单作废重建：B 阶段作废源箱（status=void + voided_at），旧面单号写入
     change_requests.external_ref_no，交付单 tracking_no 清空，rebuild_required=True；
  T4 生效前复核：before_change_apply 对 B 阶段 reroute 先作废面单；提交后已交接则拒绝；
  T5 承运商回执只写 external_ref_no / external_status。
"""
import os
import sys

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, PROJECT_ROOT)

from meta.core.hook_registry import register_hook
from meta.core.models import FieldType, MetaField, MetaObject

from meta.core.table_name_validator import register_table_name
from meta.services import delivery_change_service as delivery_change_module
from meta.services.change_request_service import (
    CRL_TABLE,
    CR_TABLE,
    ChangeRequestError,
    after_status_change,
)
from meta.services.delivery_change_service import (
    REASON_INTERCEPT,
    REASON_REROUTE,
    REASON_RETURN_TO_SENDER,
    STAGE_EDITABLE,
    STAGE_INTERCEPT_ONLY,
    STAGE_VOID_AND_REBUILD,
    DeliveryChangeError,
    DeliveryChangeService,
    before_change_apply,
)

DDL = {
    'deliveries': """
        CREATE TABLE IF NOT EXISTS deliveries (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            delivery_no      TEXT,
            status           TEXT,
            to_address_text  TEXT,
            tracking_no      TEXT,
            shipped_at       TEXT,
            delivery_slot_id INTEGER,
            carrier_name     TEXT,
            service_level    TEXT,
            updated_at       TEXT
        )
    """,
    'delivery_lines': """
        CREATE TABLE IF NOT EXISTS delivery_lines (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            delivery_id  INTEGER,
            line_no      TEXT,
            planned_qty  REAL,
            shipped_qty  REAL
        )
    """,
    'handling_units': """
        CREATE TABLE IF NOT EXISTS handling_units (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            delivery_id  INTEGER,
            hu_no        TEXT,
            status       TEXT,
            tracking_no  TEXT,
            shipped_at   TEXT,
            voided_at    TEXT,
            updated_at   TEXT
        )
    """,
    CR_TABLE: """
        CREATE TABLE IF NOT EXISTS change_requests (
            id                 INTEGER PRIMARY KEY AUTOINCREMENT,
            target_object_type TEXT NOT NULL,
            target_object_id   TEXT NOT NULL,
            target_revision_no INTEGER NOT NULL DEFAULT 0,
            status             TEXT NOT NULL DEFAULT 'draft',
            reason_code        TEXT,
            summary            TEXT,
            external_ref_no    TEXT,
            external_status    TEXT,
            created_at         TEXT
        )
    """,
    CRL_TABLE: """
        CREATE TABLE IF NOT EXISTS change_request_lines (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            change_request_id INTEGER NOT NULL,
            line_key          TEXT,
            field_name        TEXT NOT NULL,
            old_value         TEXT,
            new_value         TEXT
        )
    """,
    'carrier_capability': """
        CREATE TABLE IF NOT EXISTS carrier_capability (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            carrier_name   TEXT NOT NULL,
            service_level  TEXT NOT NULL DEFAULT 'standard',
            capability     TEXT NOT NULL,
            status         TEXT NOT NULL DEFAULT 'active',
            effective_from TEXT,
            effective_to   TEXT,
            created_at     TEXT,
            updated_at     TEXT
        )
    """,
}


class RegistryStub:
    def __init__(self, objects=()):
        self._objects = list(objects)

    def get(self, object_id):
        for obj in self._objects:
            if obj.id == object_id:
                return obj
        return None

    def all(self):
        return list(self._objects)


def _delivery_object():
    return MetaObject(
        id='delivery',
        name='交付单',
        table_name='deliveries',
        fields=[
            MetaField(id='id', name='ID', field_type=FieldType.INTEGER,
                      db_column='id', required=True),
            MetaField(id='delivery_no', name='交付单号',
                      field_type=FieldType.STRING, db_column='delivery_no'),
            MetaField(id='status', name='状态',
                      field_type=FieldType.STRING, db_column='status'),
            MetaField(id='to_address_text', name='收货地址',
                      field_type=FieldType.STRING, db_column='to_address_text'),
            MetaField(id='tracking_no', name='运单号',
                      field_type=FieldType.STRING, db_column='tracking_no'),
            MetaField(id='shipped_at', name='发货时间',
                      field_type=FieldType.STRING, db_column='shipped_at'),
        ],
    )


@pytest.fixture
def ds(tmp_path):
    from meta.tests import test_db_support as _tds
    data_source = _tds.new_compat_conn()
    from meta.core.task_schema import ensure_task_tables

    for name, ddl in DDL.items():
        data_source.execute(ddl)
        register_table_name(name)
    register_table_name('tasks')
    ensure_task_tables(data_source)
    yield data_source
    data_source.disconnect()


@pytest.fixture(autouse=True)
def registry_stub(monkeypatch):
    monkeypatch.setenv('INSTANCE_CODE', 'SZ01')
    register_hook('delivery.change_service', delivery_change_module, replace=True)
    monkeypatch.setattr('meta.core.models.registry', RegistryStub([_delivery_object()]))


def _delivery(ds, **overrides):
    data = {
        'delivery_no': 'DN-1',
        'status': 'released',
        'to_address_text': '旧地址',
        'tracking_no': None,
        'shipped_at': None,
        'carrier_name': 'SF-EXPRESS',
        'service_level': 'standard',
        'updated_at': '2026-12-09 10:00:00',
    }
    data.update(overrides)
    return ds.insert('deliveries', data)


def _hu(ds, delivery_id, **overrides):
    data = {
        'delivery_id': delivery_id,
        'hu_no': 'HU-1',
        'status': 'sealed',
        'tracking_no': None,
        'shipped_at': None,
        'voided_at': None,
        'updated_at': '2026-12-09 10:00:00',
    }
    data.update(overrides)
    return ds.insert('handling_units', data)


def _line(ds, delivery_id, **overrides):
    data = {'delivery_id': delivery_id, 'line_no': '1', 'planned_qty': 10, 'shipped_qty': 0}
    data.update(overrides)
    return ds.insert('delivery_lines', data)


def _make_cr(ds, delivery_id, *, reason_code=REASON_REROUTE,
             target_revision_no=0, status='draft'):
    return ds.insert(CR_TABLE, {
        'target_object_type': 'delivery',
        'target_object_id': str(delivery_id),
        'target_revision_no': target_revision_no,
        'status': status,
        'reason_code': reason_code,
        'created_at': '2026-12-09 10:00:00',
    })


def _add_line(ds, cr_id, field_name, *, line_key=None, new_value='新地址'):
    ds.insert(CRL_TABLE, {
        'change_request_id': cr_id,
        'line_key': line_key,
        'field_name': field_name,
        'old_value': None,
        'new_value': new_value,
    })


def _capability(ds, *, carrier_name='SF-EXPRESS', service_level='standard',
                capability='intercept', status='active',
                effective_from='2026-01-01', effective_to=None):
    return ds.insert('carrier_capability', {
        'carrier_name': carrier_name,
        'service_level': service_level,
        'capability': capability,
        'status': status,
        'effective_from': effective_from,
        'effective_to': effective_to,
        'created_at': '2026-12-09 10:00:00',
        'updated_at': '2026-12-09 10:00:00',
    })


def _submit(ds, cr_id):
    row = ds.find_by_id(CR_TABLE, cr_id)
    before = dict(row)
    after = dict(row, status='submitted', submitted_by='u-sub')
    after_status_change(ds, before, after, {'actor': 'u-sub'})


class TestClassifyStage:
    def test_a_editable_without_label(self, ds):
        delivery_id = _delivery(ds)
        info = DeliveryChangeService(ds).classify_stage(delivery_id)
        assert info['stage'] == STAGE_EDITABLE
        assert info['predicate'] == 'no_label'

    def test_b_label_printed_not_handed_over(self, ds):
        delivery_id = _delivery(ds)
        _hu(ds, delivery_id, tracking_no='SF0001')
        info = DeliveryChangeService(ds).classify_stage(delivery_id)
        assert info['stage'] == STAGE_VOID_AND_REBUILD
        assert info['predicate'] == 'tracking_no'

    def test_b_by_header_tracking_no(self, ds):
        delivery_id = _delivery(ds, tracking_no='SF0002')
        info = DeliveryChangeService(ds).classify_stage(delivery_id)
        assert info['stage'] == STAGE_VOID_AND_REBUILD

    def test_c_hu_shipped(self, ds):
        delivery_id = _delivery(ds)
        _hu(ds, delivery_id, tracking_no='SF0003', shipped_at='2026-12-09 11:00:00')
        info = DeliveryChangeService(ds).classify_stage(delivery_id)
        assert info['stage'] == STAGE_INTERCEPT_ONLY

    def test_c_delivery_shipped(self, ds):
        delivery_id = _delivery(ds, status='shipped')
        info = DeliveryChangeService(ds).classify_stage(delivery_id)
        assert info['stage'] == STAGE_INTERCEPT_ONLY


class TestSubmissionGate:
    def test_a_allow_address_change(self, ds):
        delivery_id = _delivery(ds)
        cr_id = _make_cr(ds, delivery_id)
        _add_line(ds, cr_id, 'to_address_text')

        _submit(ds, cr_id)

        assert len(ds.find('tasks')) == 1

    def test_b_allow_reroute_address(self, ds):
        delivery_id = _delivery(ds)
        _hu(ds, delivery_id, tracking_no='SF1001')
        cr_id = _make_cr(ds, delivery_id)
        _add_line(ds, cr_id, 'to_address_text')

        _submit(ds, cr_id)

        assert len(ds.find('tasks')) == 1

    def test_b_reject_qty_change(self, ds):
        delivery_id = _delivery(ds)
        _hu(ds, delivery_id, tracking_no='SF1002')
        cr_id = _make_cr(ds, delivery_id)
        _add_line(ds, cr_id, 'planned_qty')

        with pytest.raises(ChangeRequestError) as ei:
            _submit(ds, cr_id)

        assert ei.value.code == 'DELIVERY_QTY_LOCKED'
        assert ds.find('tasks') == []

    def test_b_reject_shipped_line_qty_change(self, ds):
        delivery_id = _delivery(ds)
        _hu(ds, delivery_id, tracking_no='SF1003')
        line_id = _line(ds, delivery_id, shipped_qty=3)
        cr_id = _make_cr(ds, delivery_id)
        _add_line(ds, cr_id, 'planned_qty', line_key=str(line_id))

        with pytest.raises(ChangeRequestError) as ei:
            _submit(ds, cr_id)

        assert ei.value.code == 'DELIVERY_LINE_SHIPPED_LOCKED'
        assert ds.find('tasks') == []

    def test_c_reject_local_address_change(self, ds):
        delivery_id = _delivery(ds, status='shipped')
        cr_id = _make_cr(ds, delivery_id)
        _add_line(ds, cr_id, 'to_address_text')

        with pytest.raises(ChangeRequestError) as ei:
            _submit(ds, cr_id)

        assert ei.value.code == 'DELIVERY_SHIPPED_LOCKED'
        assert ds.find('tasks') == []

    def test_c_reject_return_to_sender(self, ds):
        delivery_id = _delivery(ds)
        _hu(ds, delivery_id, tracking_no='SF1004', shipped_at='2026-12-09 11:00:00')
        cr_id = _make_cr(ds, delivery_id, reason_code=REASON_RETURN_TO_SENDER)
        _add_line(ds, cr_id, 'to_address_text')

        with pytest.raises(ChangeRequestError) as ei:
            _submit(ds, cr_id)

        assert ei.value.code == 'CHANGE_WINDOW_CLOSED'


class TestVoidAndRebuild:
    def test_void_labels_voids_hu_and_keeps_old_tracking(self, ds):
        delivery_id = _delivery(ds, tracking_no='SF2000')
        hu_id = _hu(ds, delivery_id, tracking_no='SF2001')
        cr_id = _make_cr(ds, delivery_id)

        result = DeliveryChangeService(ds).void_labels(
            delivery_id, change_request_id=cr_id)

        assert result['stage'] == STAGE_VOID_AND_REBUILD
        assert result['voided_hu_ids'] == [hu_id]
        assert result['old_tracking_nos'] == ['SF2000', 'SF2001']
        assert result['rebuild_required'] is True

        hu = ds.find_by_id('handling_units', hu_id)
        assert hu['status'] == 'void'
        assert hu['voided_at']
        header = ds.find_by_id('deliveries', delivery_id)
        assert not header.get('tracking_no')
        cr = ds.find_by_id(CR_TABLE, cr_id)
        assert cr['external_ref_no'] == 'SF2000,SF2001'
        assert cr['external_status'] == 'label_voided'

    def test_void_labels_refuses_handed_over(self, ds):
        delivery_id = _delivery(ds)
        _hu(ds, delivery_id, tracking_no='SF2002', shipped_at='2026-12-09 11:00:00')

        with pytest.raises(DeliveryChangeError) as ei:
            DeliveryChangeService(ds).void_labels(delivery_id)

        assert ei.value.code == 'CHANGE_WINDOW_CLOSED'

    def test_void_labels_noop_before_label(self, ds):
        delivery_id = _delivery(ds)
        result = DeliveryChangeService(ds).void_labels(delivery_id)
        assert result['stage'] == STAGE_EDITABLE
        assert result['rebuild_required'] is False


class TestBeforeApply:
    def test_before_apply_voids_for_reroute_at_b(self, ds):
        delivery_id = _delivery(ds)
        _hu(ds, delivery_id, tracking_no='SF3000')
        cr_id = _make_cr(ds, delivery_id, status='approved')
        _add_line(ds, cr_id, 'to_address_text')

        result = before_change_apply(ds, ds.find_by_id(CR_TABLE, cr_id))

        assert result['stage'] == STAGE_VOID_AND_REBUILD
        assert result['voided_hu_ids']
        cr = ds.find_by_id(CR_TABLE, cr_id)
        assert cr['external_ref_no'] == 'SF3000'
        assert cr['external_status'] == 'label_voided'

    def test_before_apply_rejects_after_handover(self, ds):
        delivery_id = _delivery(ds, status='shipped')
        cr_id = _make_cr(ds, delivery_id, status='approved')
        _add_line(ds, cr_id, 'to_address_text')

        with pytest.raises(DeliveryChangeError) as ei:
            before_change_apply(ds, ds.find_by_id(CR_TABLE, cr_id))

        assert ei.value.code == 'DELIVERY_SHIPPED_LOCKED'

    def test_before_apply_ignores_non_delivery(self, ds):
        assert before_change_apply(ds, {'target_object_type': 'sales_order'}) == {}

    def test_record_carrier_result(self, ds):
        delivery_id = _delivery(ds)
        cr_id = _make_cr(ds, delivery_id, status='approved')

        updates = DeliveryChangeService(ds).record_carrier_result(
            cr_id, external_ref_no='SF9000', external_status='intercepting')

        assert updates['external_ref_no'] == 'SF9000'
        assert updates['external_status'] == 'intercepting'
        assert updates['billed'] is False
        cr = ds.find_by_id(CR_TABLE, cr_id)
        assert cr['external_ref_no'] == 'SF9000'
        assert cr['external_status'] == 'intercepting'


class TestCarrierCapability:
    """T27：C 阶段拦截/改派必须命中承运商能力配置，且成功才计费。"""

    def test_c_intercept_allowed_when_capability_active(self, ds):
        delivery_id = _delivery(ds, status='shipped')
        _capability(ds, capability='intercept')
        cr_id = _make_cr(ds, delivery_id, reason_code=REASON_INTERCEPT)
        _add_line(ds, cr_id, 'summary', new_value='拦截')

        summary = DeliveryChangeService(ds).validate_submission(
            ds.find_by_id(CR_TABLE, cr_id), ds.find(CRL_TABLE, {'change_request_id': cr_id}))

        assert summary['stage'] == STAGE_INTERCEPT_ONLY
        assert summary['carrier_capability']['capability'] == 'intercept'
        _submit(ds, cr_id)
        assert len(ds.find('tasks')) == 1

    def test_c_intercept_rejected_without_capability(self, ds):
        delivery_id = _delivery(ds, status='shipped')
        cr_id = _make_cr(ds, delivery_id, reason_code=REASON_INTERCEPT)
        _add_line(ds, cr_id, 'summary', new_value='拦截')

        with pytest.raises(ChangeRequestError) as ei:
            _submit(ds, cr_id)

        assert ei.value.code == 'CARRIER_CAPABILITY_MISSING'
        assert ds.find('tasks') == []

    def test_c_intercept_rejected_when_capability_inactive(self, ds):
        delivery_id = _delivery(ds, status='shipped')
        _capability(ds, capability='intercept', status='inactive')
        cr_id = _make_cr(ds, delivery_id, reason_code=REASON_INTERCEPT)
        _add_line(ds, cr_id, 'summary', new_value='拦截')

        with pytest.raises(ChangeRequestError) as ei:
            _submit(ds, cr_id)

        assert ei.value.code == 'CARRIER_CAPABILITY_MISSING'

    def test_c_intercept_rejected_when_capability_expired(self, ds):
        delivery_id = _delivery(ds, status='shipped')
        _capability(ds, capability='intercept',
                    effective_from='2026-01-01', effective_to='2026-06-30')
        cr_id = _make_cr(ds, delivery_id, reason_code=REASON_INTERCEPT)
        _add_line(ds, cr_id, 'summary', new_value='拦截')

        with pytest.raises(ChangeRequestError) as ei:
            _submit(ds, cr_id)

        assert ei.value.code == 'CARRIER_CAPABILITY_MISSING'

    def test_c_reroute_requires_redirect_capability(self, ds):
        delivery_id = _delivery(ds, status='shipped')
        _capability(ds, capability='intercept')
        cr_id = _make_cr(ds, delivery_id, reason_code=REASON_REROUTE)
        _add_line(ds, cr_id, 'summary', new_value='改派')

        with pytest.raises(ChangeRequestError) as ei:
            _submit(ds, cr_id)

        assert ei.value.code == 'CARRIER_CAPABILITY_MISSING'

    def test_c_reroute_allowed_with_redirect_capability(self, ds):
        delivery_id = _delivery(ds, status='shipped')
        _capability(ds, capability='redirect')
        cr_id = _make_cr(ds, delivery_id, reason_code=REASON_REROUTE)
        _add_line(ds, cr_id, 'summary', new_value='改派')

        _submit(ds, cr_id)

        assert len(ds.find('tasks')) == 1

    def test_c_rejected_when_carrier_missing(self, ds):
        delivery_id = _delivery(ds, status='shipped', carrier_name=None)
        _capability(ds, capability='intercept')
        cr_id = _make_cr(ds, delivery_id, reason_code=REASON_INTERCEPT)
        _add_line(ds, cr_id, 'summary', new_value='拦截')

        with pytest.raises(ChangeRequestError) as ei:
            _submit(ds, cr_id)

        assert ei.value.code == 'CARRIER_NOT_ASSIGNED'

    def test_bill_only_on_successful_result(self, ds):
        delivery_id = _delivery(ds)
        cr_id = _make_cr(ds, delivery_id, status='approved')
        service = DeliveryChangeService(ds)

        success = service.record_carrier_result(
            cr_id, external_ref_no='SF9100', external_status='completed',
            fee_amount=19.45, currency='CNY')
        assert success['billed'] is True
        assert success['fee_amount'] == 19.45

        failed = service.record_carrier_result(
            cr_id, external_ref_no='SF9100', external_status='rejected',
            fee_amount=19.45, currency='CNY')
        assert failed['billed'] is False
        assert failed['fee_amount'] == 0.0

    def test_accepted_intermediate_not_billed(self, ds):
        delivery_id = _delivery(ds)
        cr_id = _make_cr(ds, delivery_id, status='approved')

        result = DeliveryChangeService(ds).record_carrier_result(
            cr_id, external_ref_no='SF9200', external_status='accepted',
            fee_amount=8.0)

        assert result['billed'] is False
        assert result['fee_amount'] == 0.0