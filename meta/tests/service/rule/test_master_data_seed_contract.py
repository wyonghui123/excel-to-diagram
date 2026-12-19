# -*- coding: utf-8 -*-
"""AI-L4 主数据种子契约与 dry-run 规划器测试。"""
from __future__ import annotations

import pytest

from meta.core import master_data_seed_contract as seed

pytestmark = pytest.mark.unit


def _manifest(**overrides):
    data = {
        'seed_code': 'demo_customer_seed',
        'version': '1.0.0',
        'business_object': 'customer',
        'scope': 'platform',
        'conflict_strategy': 'preserve',
        'business_key_fields': ('code',),
        'columns': ('code', 'name'),
    }
    data.update(overrides)
    return data


def test_seed_manifest_validation_defaults_and_errors():
    validated = seed.validate_seed_manifest({
        'seed_code': 'demo_customer_seed',
        'version': '1.0.0',
        'business_object': 'customer',
        'scope': 'platform',
        'business_key_fields': ['code'],
    })
    assert validated['conflict_strategy'] == 'preserve'
    assert validated['business_key_fields'] == ('code',)

    for overrides, code in (
        ({'seed_code': 'Bad Code'}, seed.SEED_CONTRACT_INVALID),
        ({'version': '1.0'}, seed.SEED_CONTRACT_INVALID),
        ({'business_object': ''}, seed.SEED_CONTRACT_INVALID),
        ({'scope': ''}, seed.SEED_CONTRACT_INVALID),
        ({'conflict_strategy': 'replace'}, seed.SEED_CONTRACT_INVALID),
        ({'business_key_fields': ()}, seed.SEED_CONTRACT_INVALID),
        ({'business_key_fields': ('code', 'code')}, seed.SEED_CONTRACT_INVALID),
    ):
        with pytest.raises(seed.SeedContractError) as exc:
            seed.validate_seed_manifest(_manifest(**overrides))
        assert exc.value.code == code


def test_seed_ref_rejects_embedded_rows_and_validates_hash():
    digest = 'a' * 64
    ref = seed.validate_seed_ref({
        'seed_code': 'demo_customer_seed',
        'version': '1.0.0',
        'hash': digest,
        'scope': 'platform',
    })
    assert ref == {
        'seed_code': 'demo_customer_seed',
        'version': '1.0.0',
        'hash': digest,
        'scope': 'platform',
    }
    with pytest.raises(seed.SeedContractError) as embedded:
        seed.validate_seed_ref({
            'seed_code': 'demo_customer_seed', 'version': '1.0.0',
            'hash': digest, 'scope': 'platform', 'rows': [{'code': 'C1'}],
        })
    assert embedded.value.code == seed.SEED_REF_INVALID
    with pytest.raises(seed.SeedContractError) as bad_hash:
        seed.validate_seed_ref({
            'seed_code': 'demo_customer_seed', 'version': '1.0.0',
            'hash': 'short', 'scope': 'platform',
        })
    assert bad_hash.value.code == seed.SEED_REF_INVALID


def test_config_package_seed_isolation():
    assert seed.validate_config_package_seed_isolation(
        ['type_dictionary', 'rule_model']) is True
    with pytest.raises(seed.SeedContractError) as kind_exc:
        seed.validate_config_package_seed_isolation(
            ['type_dictionary', 'master_data_seed'])
    assert kind_exc.value.code == seed.SEED_IN_CONFIG_PACKAGE
    with pytest.raises(seed.SeedContractError) as payload_exc:
        seed.validate_config_package_seed_isolation(
            ['type_dictionary'], {'master_data_seed_refs': []})
    assert payload_exc.value.code == seed.SEED_IN_CONFIG_PACKAGE


def test_plan_seed_import_is_dry_run_and_idempotent():
    rows = [
        {'code': 'C1', 'name': 'Alpha'},
        {'code': 'C2', 'name': 'Beta'},
        {'code': 'C3', 'name': 'Gamma'},
    ]
    existing = [
        {'code': 'C1', 'name': 'Alpha'},
        {'code': 'C2', 'name': 'Old Beta'},
    ]
    result = seed.plan_seed_import(_manifest(), rows, existing)
    assert result['dry_run'] is True
    assert result['applied'] is False
    assert result['write_count'] == 0
    assert result['errors'] == []
    actions = {tuple(item['key']): item['action'] for item in result['plan']}
    assert actions == {
        ('C1',): 'skip', ('C2',): 'preserve', ('C3',): 'insert'}
    assert result['summary']['insert'] == 1
    assert result['summary']['skip'] == 1
    assert result['summary']['preserve'] == 1

    again = seed.plan_seed_import(_manifest(), rows, existing)
    assert again == result

    applied = seed.plan_seed_import(_manifest(), rows, rows)
    assert all(item['action'] == 'skip' for item in applied['plan'])
    assert applied['summary']['insert'] == 0


@pytest.mark.parametrize('strategy,expected', [
    ('update', 'update'),
    ('skip', 'skip'),
    ('manual_merge', 'manual_merge'),
])
def test_plan_seed_import_conflict_strategies(strategy, expected):
    result = seed.plan_seed_import(
        _manifest(conflict_strategy=strategy),
        [{'code': 'C2', 'name': 'New Beta'}],
        [{'code': 'C2', 'name': 'Old Beta'}])
    assert result['plan'][0]['action'] == expected
    assert result['plan'][0]['changed_fields'] == ('name',)


def test_plan_seed_import_row_level_errors():
    rows = [
        {'code': 'C1', 'name': 'Alpha'},
        'not-an-object',
        {'name': 'No Key'},
        {'code': 'C1', 'name': 'Duplicate Key'},
        {'code': 'C2', 'name': 'Unknown Column', 'extra': 1},
    ]
    result = seed.plan_seed_import(_manifest(), rows, [])
    assert result['summary']['total'] == 5
    assert result['summary']['planned'] == 1
    assert result['summary']['error_count'] == 4
    assert [item['row_no'] for item in result['errors']] == [2, 3, 4, 5]
    assert all(item['code'] == seed.SEED_ROW_INVALID
               for item in result['errors'])
