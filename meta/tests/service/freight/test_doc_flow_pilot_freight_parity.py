# -*- coding: utf-8 -*-
"""[L25 S6] 销售履约试点 parity：发运估算 → 运费单行（旧实现 vs 规则+map_hook）。"""
from __future__ import annotations

import pytest

from meta.core import feature_flags
from meta.core.datasource import get_data_source
from meta.core.rule_provider import get_doc_flow_rule
from meta.migrations import v675__doc_flow_pilot_freight_rule as v675
from meta.services.freight_order_service import (
    FreightOrderError,
    FreightOrderService,
    PILOT_FLAG,
    PILOT_RULE_ID,
)


@pytest.fixture(scope='module')
def db_path(tmp_path_factory, platform_migrated_seed):
    from meta.tests.conftest import _snapshot_db

    path = tmp_path_factory.mktemp('freight_pilot') / 'pilot.db'
    _snapshot_db(platform_migrated_seed, path)
    # 幂等确保试点规则就绪（全量迁移若已执行则为 updated）
    assert v675.migrate(str(path)) is True
    return path


@pytest.fixture()
def ds(db_path):
    return get_data_source('sqlite', path=str(db_path))


@pytest.fixture()
def service(ds):
    return FreightOrderService(ds)


@pytest.fixture(autouse=True)
def reset_flag():
    feature_flags.set_flag(PILOT_FLAG, False)
    yield
    feature_flags.set_flag(PILOT_FLAG, False)


def _insert_delivery(ds, *, delivery_no, status='shipped', weight=120,
                     trips=2, estimate=200):
    from meta.core.meta_repository import MetaRepository

    return MetaRepository(ds, 'delivery').insert({
        'delivery_no': delivery_no,
        'doc_type': 'sales_delivery',
        'direction': 'outbound',
        'title_transfer_point': 'shipment',
        'status': status,
        'chargeable_weight': weight,
        'trip_count': trips,
        'estimated_freight_amount': estimate,
        'created_at': '2026-12-11 09:00:00',
        'updated_at': '2026-12-11 09:00:00',
    })


def _normalized(service, created, delivery_no):
    order = service.get(created['id'])
    header_keys = ('delivery_id', 'org_id', 'currency_id',
                   'chargeable_weight', 'trip_count', 'status',
                   'total_amount', 'carrier_id', 'carrier_name',
                   'carrier_party_id')
    header = {k: order.get(k) for k in header_keys}
    header['delivery_id'] = '<DELIVERY_ID>'
    lines = [{
        'line_no': line['line_no'],
        'description': str(line['description']).replace(delivery_no, '<NO>'),
        'qty': round(float(line['qty']), 4),
        'unit_price': round(float(line['unit_price']), 4),
        'amount': round(float(line['amount']), 4),
        'rate_record_id': line.get('rate_record_id'),
    } for line in order['lines']]
    estimate = created.get('estimate')
    return {
        'status': created['status'],
        'delivery_no': str(created.get('delivery_no') or '').replace(
            delivery_no, '<NO>'),
        'freight_no_prefix': str(created['freight_no'])[:4],
        'estimate': estimate,
        'line_count': len(created['lines']),
        'header': header,
        'lines': lines,
    }


def _run_pair(service, ds, payload=None, *, weight=120, trips=2,
              estimate=200, tag='A'):
    payload = dict(payload or {})
    old_id = _insert_delivery(
        ds, delivery_no='DLV-P-%s-OLD' % tag,
        weight=weight, trips=trips, estimate=estimate)
    feature_flags.set_flag(PILOT_FLAG, False)
    old_created = service.create_from_delivery(old_id, dict(payload))
    old_norm = _normalized(service, old_created, 'DLV-P-%s-OLD' % tag)

    new_id = _insert_delivery(
        ds, delivery_no='DLV-P-%s-NEW' % tag,
        weight=weight, trips=trips, estimate=estimate)
    feature_flags.set_flag(PILOT_FLAG, True)
    new_created = service.create_from_delivery(new_id, dict(payload))
    new_norm = _normalized(service, new_created, 'DLV-P-%s-NEW' % tag)
    return old_norm, new_norm


def test_pilot_rule_registered_and_flag_default_off(ds):
    rule = get_doc_flow_rule(ds, PILOT_RULE_ID)
    assert rule is not None
    assert rule['status'] == 'active'
    assert rule['source_bo'] == 'delivery'
    assert rule['target_bo'] == 'freight_order_line'
    assert rule['source_qty_field'] == 'chargeable_weight'
    assert rule['target_qty_field'] == 'qty'
    assert rule['pool'] == 'billing'
    assert rule['map_hook'] == 'doc_flow.hook.delivery_freight_line_map'
    assert feature_flags.is_enabled(PILOT_FLAG) is False


def test_parity_default_payload(service, ds):
    old, new = _run_pair(service, ds, tag='D')
    assert old == new
    assert old['lines'][0]['qty'] == pytest.approx(240.0)
    assert old['lines'][0]['unit_price'] == pytest.approx(round(200 / 240, 4))
    assert old['lines'][0]['amount'] == 0.0


def test_parity_payload_overrides(service, ds):
    payload = {
        'chargeable_weight': 50,
        'trip_count': 3,
        'estimated_freight_amount': 120,
        'freight_date': '2026-12-12 08:00:00',
        'carrier_name': '顺丰',
    }
    old, new = _run_pair(service, ds, payload, tag='O')
    assert old == new
    assert old['header']['chargeable_weight'] == pytest.approx(50.0)
    assert old['header']['trip_count'] == 3
    assert old['lines'][0]['qty'] == pytest.approx(150.0)
    assert old['lines'][0]['unit_price'] == pytest.approx(0.8)
    assert old['lines'][0]['rate_record_id'] is None


def test_parity_zero_estimate_fallback(service, ds):
    old, new = _run_pair(service, ds, weight=0, trips=0, estimate=0, tag='Z')
    assert old == new
    assert old['lines'][0]['qty'] == pytest.approx(1.0)
    assert old['lines'][0]['unit_price'] == 0.0
    assert '未给' in old['lines'][0]['description']


def test_unshipped_delivery_error_parity(service, ds):
    delivery_id = _insert_delivery(
        ds, delivery_no='DLV-P-REL', status='released')
    for enabled in (False, True):
        feature_flags.set_flag(PILOT_FLAG, enabled)
        with pytest.raises(FreightOrderError) as exc:
            service.create_from_delivery(delivery_id)
        assert exc.value.rule == 'FRT_DELIVERY_STATE'


def test_rollback_by_flag_off_restores_legacy(service, ds):
    delivery_id = _insert_delivery(ds, delivery_no='DLV-P-ROLLBACK')
    feature_flags.set_flag(PILOT_FLAG, True)
    new_created = service.create_from_delivery(delivery_id)
    assert new_created['freight_no'].startswith('FRT-')
    feature_flags.set_flag(PILOT_FLAG, False)
    delivery_id2 = _insert_delivery(ds, delivery_no='DLV-P-ROLLBACK2')
    legacy = service.create_from_delivery(delivery_id2)
    assert _normalized(service, new_created, 'DLV-P-ROLLBACK') == \
        _normalized(service, legacy, 'DLV-P-ROLLBACK2')


def test_pilot_rule_missing_fail_closed(tmp_path, platform_migrated_seed):
    from meta.tests.conftest import _snapshot_db

    path = tmp_path / 'missing_rule.db'
    _snapshot_db(platform_migrated_seed, path)
    assert v675.migrate(str(path)) is True
    assert v675.rollback(str(path)) is True
    assert v675.verify(str(path)) is False

    ds = get_data_source('sqlite', path=str(path))
    service = FreightOrderService(ds)
    delivery_id = _insert_delivery(ds, delivery_no='DLV-P-NORULE')
    feature_flags.set_flag(PILOT_FLAG, True)
    try:
        with pytest.raises(FreightOrderError) as exc:
            service.create_from_delivery(delivery_id)
        assert exc.value.rule == 'FRT_RULE_UNAVAILABLE'
    finally:
        feature_flags.set_flag(PILOT_FLAG, False)


def test_v675_migration_verify_idempotent_and_rollback(tmp_path,
                                                       platform_migrated_seed):
    from meta.tests.conftest import _snapshot_db

    path = tmp_path / 'v675.db'
    _snapshot_db(platform_migrated_seed, path)
    assert v675.migrate(str(path)) is True
    assert v675.verify(str(path)) is True
    assert v675.migrate(str(path)) is True
    assert v675.verify(str(path)) is True
    assert v675.rollback(str(path)) is True
    assert v675.verify(str(path)) is False
    assert v675.migrate(str(path)) is True
    assert v675.verify(str(path)) is True
