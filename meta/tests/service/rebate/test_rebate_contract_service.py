# -*- coding: utf-8 -*-
"""返利合同服务测试（W1：RB-05 ~ RB-08）。"""
import json
import sqlite3

import pytest

from meta.services.rebate_contract_service import (
    RebateContractError,
    RebateContractService,
)
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables

from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

TABLES = [
    'rebate_contract_type',
    'rebate_contract',
    'rebate_eligibility',
    'rebate_condition',
    'rebate_settlement_calendar',
    'rebate_settlement',
    'rebate_accrual',
    'key_schemas',
    'rate_types',
    'rate_records',
]


@pytest.fixture
def ds():
    conn = _tds.new_compat_conn()
    conn.row_factory = sqlite3.Row
    create_tables(conn, TABLES)
    yield MemDataSource(conn)
    conn.close()


@pytest.fixture
def service(ds):
    return RebateContractService(ds)


def _seed_type(ds, **overrides):
    data = {
        'code': 'RB_STD',
        'name': '标准客户返利',
        'direction': 'customer',
        'default_settlement_basis': 'invoice_date',
        'default_accrual_basis': 'receipt_date',
        'default_accrual_frequency': 'month',
        'default_tier_mode': 'whole_band',
        'default_partial_mode': 'cumulative',
        'default_settlement_method': 'credit_note',
        'default_rounding_mode': 'half_up',
        'default_rounding_scale': 2,
        'approval_required': 0,
        'status': 'active',
    }
    data.update(overrides)
    return ds.insert('rebate_contract_type', data)


def _payload(type_id, **overrides):
    data = {
        'contract_type_id': type_id,
        'code': 'RB-202612-00001',
        'name': '2026 客户返利',
        'partner_id': 1001,
        'currency': 'CNY',
        'valid_from': '2026-01-01',
        'valid_to': '2026-12-31',
        'achievement_mode': 'retrospective',
    }
    data.update(overrides)
    return data


def _released(service, ds, type_id, **overrides):
    contract = service.create_contract(_payload(type_id, **overrides))
    service.transition(contract['id'], 'approve')
    return service.transition(contract['id'], 'release')


def _error_code(service_call):
    with pytest.raises(RebateContractError) as error:
        service_call()
    return error.value.code


# ---------------------------------------------------------------- RB-05

def test_create_sinks_type_defaults(service, ds):
    type_id = _seed_type(
        ds,
        default_tier_mode='progressive',
        default_accrual_frequency='week',
        default_rounding_scale=4,
        approval_required=1,
    )
    contract = service.create_contract(_payload(type_id))

    assert contract['status'] == 'draft'
    assert contract['version'] == 1
    assert contract['parent_version_id'] is None
    assert contract['direction'] == 'customer'
    assert contract['tier_mode'] == 'progressive'
    assert contract['accrual_frequency'] == 'week'
    assert contract['rounding_scale'] == 4
    assert contract['settlement_basis'] == 'invoice_date'
    assert contract['approval_required'] == 1
    assert contract['tax_inclusive'] == 0


def test_type_defaults_are_snapshot_not_reference(service, ds):
    type_id = _seed_type(ds)
    contract = service.create_contract(_payload(type_id))

    ds.update('rebate_contract_type', type_id, {
        'default_tier_mode': 'progressive',
        'default_accrual_frequency': 'quarter',
    })
    updated = service.update_contract(contract['id'], {'name': '改名', 'contract_type_id': type_id})
    assert updated['tier_mode'] == 'whole_band'
    assert updated['accrual_frequency'] == 'month'

    revised = service.revise_contract(contract['id'], {'remark': '变更'})
    assert revised['tier_mode'] == 'whole_band'
    assert revised['accrual_frequency'] == 'month'


def test_create_validates_required_fields(service, ds):
    type_id = _seed_type(ds)
    payload = _payload(type_id)
    payload.pop('name')
    assert _error_code(lambda: service.create_contract(payload)) == 'REQUIRED_FIELD'

    payload = _payload(type_id, contract_type_id=9999)
    assert _error_code(lambda: service.create_contract(payload)) == 'CONTRACT_TYPE_NOT_FOUND'


# ---------------------------------------------------------------- RB-06

def test_state_flow_and_aggregation_gate(service, ds):
    type_id = _seed_type(ds)
    contract = service.create_contract(_payload(type_id))

    assert service.is_aggregatable(contract['id']) is False
    assert _error_code(
        lambda: service.ensure_aggregatable(contract['id'])) == 'CONTRACT_NOT_RELEASED'

    approved = service.transition(contract['id'], 'approve')
    assert approved['status'] == 'approved'
    assert approved['approved_at']

    released = service.transition(contract['id'], 'release')
    assert released['status'] == 'released'
    assert released['released_at']
    assert service.is_aggregatable(contract['id']) is True

    locked = service.transition(contract['id'], 'lock')
    assert locked['status'] == 'locked'
    assert service.is_aggregatable(contract['id']) is False


def test_invalid_transition_and_idempotent_repeat(service, ds):
    type_id = _seed_type(ds)
    contract = service.create_contract(_payload(type_id))

    assert _error_code(
        lambda: service.transition(contract['id'], 'release')) == 'INVALID_STATE_TRANSITION'

    first = service.transition(contract['id'], 'approve')
    second = service.transition(contract['id'], 'approve')
    assert first['id'] == second['id']
    assert second['status'] == 'approved'


def test_revise_creates_new_version_and_locks_old(service, ds):
    type_id = _seed_type(ds)
    contract = _released(service, ds, type_id)

    ds.insert('key_schemas', {
        'code': 'KS_ALL', 'name': '全部', 'key_fields': json.dumps([]),
    })
    # 已发布合同不可再补资格，先造一个新版本再挂配置
    draft_v2 = service.revise_contract(contract['id'], {'remark': '新版'})
    service.save_eligibility({
        'contract_id': draft_v2['id'],
        'match_level': 'all',
        'amount_basis': 'net_value',
    })

    assert draft_v2['version'] == 2
    assert draft_v2['parent_version_id'] == contract['id']
    assert draft_v2['status'] == 'draft'
    assert draft_v2['code'] == contract['code']
    assert draft_v2['achievement_mode'] == contract['achievement_mode']

    old = service.get_contract(contract['id'])
    assert old['status'] == 'locked'

    assert _error_code(
        lambda: service.update_contract(contract['id'], {'name': '改旧版'})) == 'CONTRACT_READONLY'


def test_revise_copies_eligibility_and_condition(service, ds):
    type_id = _seed_type(ds)
    contract = service.create_contract(_payload(type_id))
    ds.insert('key_schemas', {
        'code': 'KS_PROD', 'name': '商品', 'key_fields': json.dumps(['product_id']),
    })
    rate_type_id = ds.insert('rate_types', {
        'code': 'RT_REBATE', 'name': '返利率', 'rate_class': 'discount_surcharge',
    })
    rate_record_id = ds.insert('rate_records', {
        'code': 'RR_REBATE',
        'rate_table_id': 1,
        'key_schema_id': 1,
        'keys': json.dumps({'product_id': 10}),
        'rate_type_id': rate_type_id,
        'scale': json.dumps([{'from': 0, 'to': None, 'rate': 2}]),
    })

    service.save_eligibility({
        'contract_id': contract['id'],
        'match_level': 'all',
        'amount_basis': 'quantity',
    })
    service.save_condition({
        'contract_id': contract['id'],
        'role': 'settlement',
        'rate_type_id': rate_type_id,
        'rate_record_id': rate_record_id,
    })

    revised = service.revise_contract(contract['id'])
    eligibilities = ds.find('rebate_eligibility', {'contract_id': revised['id']})
    conditions = ds.find('rebate_condition', {'contract_id': revised['id']})
    assert len(eligibilities) == 1
    assert eligibilities[0]['amount_basis'] == 'quantity'
    assert len(conditions) == 1
    assert conditions[0]['rate_record_id'] == rate_record_id


def test_revise_blocked_by_settlement(service, ds):
    type_id = _seed_type(ds)
    contract = _released(service, ds, type_id)
    ds.insert('rebate_settlement', {
        'code': 'RS-202612-00001',
        'contract_id': contract['id'],
        'settlement_type': 'partial',
        'period_from': '2026-01-01',
        'period_to': '2026-01-31',
        'contract_version': contract['version'],
        'currency': 'CNY',
        'status': 'draft',
    })

    assert _error_code(
        lambda: service.revise_contract(contract['id'])) == 'CONTRACT_IN_USE'


def test_expire_contracts(service, ds):
    type_id = _seed_type(ds)
    expired_contract = _released(service, ds, type_id, valid_to='2026-06-30')
    draft_contract = service.create_contract(_payload(
        type_id, code='RB-202612-00002', valid_to='2026-06-30'))

    expired = service.expire_contracts('2026-07-01')
    assert [row['id'] for row in expired] == [expired_contract['id']]
    assert service.get_contract(expired_contract['id'])['status'] == 'expired'
    assert service.get_contract(draft_contract['id'])['status'] == 'draft'


# ---------------------------------------------------------------- RB-07

def test_backdate_allows_open_period(service, ds):
    type_id = _seed_type(ds)
    contract = _released(service, ds, type_id)
    ds.insert('rebate_settlement_calendar', {
        'contract_id': contract['id'],
        'seq': 1,
        'settlement_type': 'partial',
        'period_from': '2026-03-01',
        'period_to': '2026-03-31',
        'execution_date': '2026-04-01',
        'status': 'settled',
    })

    result = service.backdate(
        contract['id'], '2026-04-01', '2026-04-30', '客户补单')
    assert result['from_date'] == '2026-04-01'
    assert result['to_date'] == '2026-04-30'


def test_backdate_rejects_settled_period(service, ds):
    type_id = _seed_type(ds)
    contract = _released(service, ds, type_id)
    ds.insert('rebate_settlement_calendar', {
        'contract_id': contract['id'],
        'seq': 1,
        'settlement_type': 'partial',
        'period_from': '2026-03-01',
        'period_to': '2026-03-31',
        'execution_date': '2026-04-01',
        'status': 'settled',
    })

    assert _error_code(lambda: service.backdate(
        contract['id'], '2026-03-15', '2026-04-15', '补单')) == 'BACKDATE_PERIOD_SETTLED'

    ds.insert('rebate_settlement', {
        'code': 'RS-202612-00009',
        'contract_id': contract['id'],
        'settlement_type': 'final',
        'period_from': '2026-01-01',
        'period_to': '2026-02-28',
        'contract_version': contract['version'],
        'currency': 'CNY',
        'status': 'posted',
    })
    assert _error_code(lambda: service.backdate(
        contract['id'], '2026-02-01', '2026-02-10', '补单')) == 'BACKDATE_PERIOD_SETTLED'


def test_backdate_requires_active_contract_and_reason(service, ds):
    type_id = _seed_type(ds)
    draft_contract = service.create_contract(_payload(type_id))
    assert _error_code(lambda: service.backdate(
        draft_contract['id'], '2026-01-01', '2026-01-31', '补单')) == 'CONTRACT_NOT_ACTIVE'

    released = _released(service, ds, type_id, code='RB-202612-00003')
    assert _error_code(lambda: service.backdate(
        released['id'], '2026-01-01', '2026-01-31', '  ')) == 'REASON_REQUIRED'
    assert _error_code(lambda: service.backdate(
        released['id'], '2026-02-01', '2026-01-01', '补单')) == 'INVALID_PERIOD'


# ---------------------------------------------------------------- RB-08

def _key_schema(ds, key_fields, code='KS_TEST'):
    return ds.insert('key_schemas', {
        'code': code,
        'name': '测试键',
        'key_fields': json.dumps(key_fields),
    })


def test_eligibility_validates_key_schema_reference(service, ds):
    type_id = _seed_type(ds)
    contract = service.create_contract(_payload(type_id))

    base = {'contract_id': contract['id'], 'match_level': 'item', 'amount_basis': 'net_value'}
    assert _error_code(lambda: service.save_eligibility(dict(base))) == 'KEY_SCHEMA_REQUIRED'

    missing = dict(base, key_schema_id=9999)
    assert _error_code(lambda: service.save_eligibility(missing)) == 'KEY_SCHEMA_NOT_FOUND'

    key_schema_id = _key_schema(ds, ['product_id'])
    mismatch = dict(base, key_schema_id=key_schema_id, match_values=json.dumps({'sku': 'A'}))
    assert _error_code(lambda: service.save_eligibility(mismatch)) == 'KEY_SCHEMA_MISMATCH'

    ok = dict(base, key_schema_id=key_schema_id,
              match_values=json.dumps({'product_id': 10}))
    row = service.save_eligibility(ok)
    assert _tds.loads_json(row['match_values']) == {'product_id': 10}
    assert row['seq'] == 1


def test_eligibility_allowed_only_before_release(service, ds):
    type_id = _seed_type(ds)
    contract = _released(service, ds, type_id)
    assert _error_code(lambda: service.save_eligibility({
        'contract_id': contract['id'],
        'match_level': 'all',
        'amount_basis': 'net_value',
    })) == 'CONTRACT_READONLY'


def _rate_fixture(ds, scale, rate_type_code='RT_REBATE'):
    key_schema_id = _key_schema(ds, ['product_id'], code='KS_' + rate_type_code)
    rate_type_id = ds.insert('rate_types', {
        'code': rate_type_code, 'name': rate_type_code, 'rate_class': 'discount_surcharge',
    })
    record_id = ds.insert('rate_records', {
        'code': 'RR_' + rate_type_code,
        'rate_table_id': 1,
        'key_schema_id': key_schema_id,
        'keys': json.dumps({'product_id': 10}),
        'rate_type_id': rate_type_id,
        'scale': json.dumps(scale),
    })
    return rate_type_id, record_id


def test_condition_accepts_continuous_scale(service, ds):
    type_id = _seed_type(ds)
    contract = service.create_contract(_payload(type_id))
    rate_type_id, record_id = _rate_fixture(ds, [
        {'from': 0, 'to': 100, 'rate': 1},
        {'from': 100, 'to': None, 'rate': 2},
    ])

    row = service.save_condition({
        'contract_id': contract['id'],
        'role': 'settlement',
        'rate_type_id': rate_type_id,
        'rate_record_id': record_id,
    })
    assert row['role'] == 'settlement'
    assert row['tax_inclusive'] == 0


def test_condition_rejects_scale_gap(service, ds):
    type_id = _seed_type(ds)
    contract = service.create_contract(_payload(type_id))
    rate_type_id, record_id = _rate_fixture(ds, [
        {'from': 0, 'to': 100, 'rate': 1},
        {'from': 150, 'to': None, 'rate': 2},
    ])
    assert _error_code(lambda: service.save_condition({
        'contract_id': contract['id'],
        'role': 'settlement',
        'rate_type_id': rate_type_id,
        'rate_record_id': record_id,
    })) == 'TIER_SCALE_INVALID'


def test_condition_rejects_rate_type_mismatch(service, ds):
    type_id = _seed_type(ds)
    contract = service.create_contract(_payload(type_id))
    rate_type_id, _ = _rate_fixture(ds, [{'from': 0, 'to': None, 'rate': 1}])
    other_type_id, other_record_id = _rate_fixture(
        ds, [{'from': 0, 'to': None, 'rate': 1}], rate_type_code='RT_OTHER')

    assert other_type_id != rate_type_id
    assert _error_code(lambda: service.save_condition({
        'contract_id': contract['id'],
        'role': 'settlement',
        'rate_type_id': rate_type_id,
        'rate_record_id': other_record_id,
    })) == 'RATE_TYPE_MISMATCH'


def test_condition_rejects_tax_inclusive(service, ds):
    type_id = _seed_type(ds)
    contract = service.create_contract(_payload(type_id))
    rate_type_id, record_id = _rate_fixture(ds, [{'from': 0, 'to': None, 'rate': 1}])
    assert _error_code(lambda: service.save_condition({
        'contract_id': contract['id'],
        'role': 'settlement',
        'rate_type_id': rate_type_id,
        'rate_record_id': record_id,
        'tax_inclusive': True,
    })) == 'TAX_INCLUSIVE_UNSUPPORTED'