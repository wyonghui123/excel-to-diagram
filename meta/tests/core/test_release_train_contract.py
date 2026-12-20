# -*- coding: utf-8 -*-
"""AI-L8 发布列车纯契约测试（N-1 兼容矩阵 / expand-contract / flag / 弃用窗口）。"""
from __future__ import annotations

from datetime import date

import pytest

from meta.core import release_train_contract as rt

pytestmark = pytest.mark.unit


def test_compatibility_matrix_and_n_minus_1_positive():
    matrix = rt.compatibility_matrix('0.9.5')
    assert matrix['core_version'] == '0.9.5'
    assert matrix['n_minus_1_core_version'] == '0.9.4'
    assert matrix['supported_core_versions'] == ('0.9.4', '0.9.5')
    assert matrix['migration_phases'] == ('expand', 'migrate', 'contract')
    assert set(matrix['feature_flags']) == set(rt.RELEASE_FEATURE_FLAGS)
    assert rt.previous_release_version('1.0.0') == '0.0.0'
    assert rt.previous_release_version('1.2.3') == '1.2.2'
    ok = rt.validate_n_minus_1_compatibility(
        ['0.9.4', '0.9.5'], current_core_version='0.9.5',
        package_format_version='1.0.0')
    assert ok['targets'] == ('0.9.4', '0.9.5')


def test_n_minus_1_rejects_out_of_window_and_bad_format():
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_n_minus_1_compatibility(
            ['0.8.0'], current_core_version='0.9.5')
    assert exc_info.value.code == rt.RELEASE_N_MINUS_1_UNSUPPORTED
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_n_minus_1_compatibility(
            ['0.9.5'], current_core_version='0.9.5',
            package_format_version='2.0.0')
    assert exc_info.value.code == rt.RELEASE_PACKAGE_FORMAT_UNSUPPORTED
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.parse_release_version('1.0')
    assert exc_info.value.code == rt.RELEASE_VERSION_INVALID


def test_migration_sequence_positive_expand_migrate_contract():
    declarations = [
        {'id': 'm1_expand', 'phase': 'expand', 'release_version': '0.9.5',
         'chain_id': 'c1', 'description': 'add column'},
        {'id': 'm1_migrate', 'phase': 'migrate', 'release_version': '0.9.5',
         'chain_id': 'c1', 'depends_on': ['m1_expand']},
        {'id': 'm1_contract', 'phase': 'contract', 'release_version': '0.9.6',
         'chain_id': 'c1', 'depends_on': ['m1_expand']},
    ]
    normalized = rt.validate_migration_sequence(declarations)
    assert [item['phase'] for item in normalized] == [
        'expand', 'migrate', 'contract']


def test_migration_sequence_rejects_contract_without_expand():
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_migration_sequence([
            {'id': 'drop_col', 'phase': 'contract',
             'release_version': '0.9.6'},
        ])
    assert exc_info.value.code == (
        rt.RELEASE_MIGRATION_CONTRACT_WITHOUT_EXPAND)


def test_migration_sequence_rejects_same_release_contract():
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_migration_sequence([
            {'id': 'add_col', 'phase': 'expand', 'release_version': '0.9.6',
             'chain_id': 'c1'},
            {'id': 'drop_col', 'phase': 'contract', 'release_version': '0.9.6',
             'chain_id': 'c1', 'depends_on': ['add_col']},
        ])
    assert exc_info.value.code == rt.RELEASE_MIGRATION_CONTRACT_SAME_RELEASE


def test_migration_single_step_and_order_negative():
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_migration_declaration({
            'id': 'm1', 'phases': ['expand', 'contract'],
            'release_version': '0.9.6'})
    assert exc_info.value.code == rt.RELEASE_MIGRATION_SINGLE_STEP_BREAKING
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_migration_declaration({
            'id': 'm1', 'phase': 'expand', 'release_version': '0.9.6',
            'breaking': True})
    assert exc_info.value.code == rt.RELEASE_MIGRATION_EXPAND_BREAKING
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_migration_sequence([
            {'id': 'drop_col', 'phase': 'contract',
             'release_version': '0.9.6', 'chain_id': 'c1',
             'depends_on': ['add_col']},
            {'id': 'add_col', 'phase': 'expand', 'release_version': '0.9.5',
             'chain_id': 'c1'},
        ])
    assert exc_info.value.code == rt.RELEASE_MIGRATION_ORDER_INVALID
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_migration_declaration({
            'id': 'm1', 'phase': 'shrink', 'release_version': '0.9.6'})
    assert exc_info.value.code == rt.RELEASE_MIGRATION_PHASE_INVALID


def test_deprecation_window_positive_and_negative():
    window = rt.validate_deprecation_window({
        'deprecated_since': '2026-12-01',
        'deprecated_until': '2027-03-01',
        'replacement': 'acme.industry.erp@2.0.0',
        'deprecation_reason': '新版本替代',
    }, today=date(2026, 12, 20))
    assert window['window_days'] == 90
    assert window['remaining_days'] == 71
    assert window['expired'] is False
    expired = rt.validate_deprecation_window({
        'deprecated_since': '2026-01-01',
        'deprecated_until': '2026-02-01',
        'replacement': 'x',
    }, today='2026-12-20')
    assert expired['expired'] is True
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_deprecation_window({
            'deprecated_since': '2026-03-01',
            'deprecated_until': '2026-02-01',
            'replacement': 'x',
        })
    assert exc_info.value.code == rt.RELEASE_DEPRECATION_WINDOW_INVALID
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_deprecation_window({
            'deprecated_since': '2026-03-01',
            'deprecated_until': '2026-04-01',
        })
    assert exc_info.value.code == rt.RELEASE_DEPRECATION_WINDOW_INVALID


def test_feature_flag_vocab_defaults_and_fail_closed():
    for name, definition in rt.RELEASE_FEATURE_FLAGS.items():
        assert definition['default'] is False, name
    assert rt.validate_feature_flag(
        'ENABLE_RELEASE_TRAIN_GATES')['state'] == 'off'
    assert rt.validate_feature_flag(
        'ENABLE_RELEASE_TRAIN_GATES', 'on')['state'] == 'on'
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_feature_flag('UNKNOWN_FLAG')
    assert exc_info.value.code == rt.RELEASE_FEATURE_FLAG_UNKNOWN
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_feature_flag('ENABLE_RELEASE_TRAIN_GATES', 'maybe')
    assert exc_info.value.code == rt.RELEASE_FEATURE_FLAG_STATE_INVALID


def test_validate_release_train_positive_and_negative():
    record = {
        'schema_version': '1.0',
        'train': '2026.12',
        'core_version': '0.9.5',
        'n_minus_1_core_version': '0.9.4',
        'package_format_version': '1.0.0',
        'feature_flags': {'ENABLE_RELEASE_TRAIN_GATES': 'off'},
        'deprecation_windows': {
            'acme.industry.erp': {
                'deprecated_since': '2026-12-01',
                'deprecated_until': '2027-03-01',
                'replacement': 'acme.industry.erp@2.0.0',
            },
        },
        'migrations': [
            {'id': 'e1', 'phase': 'expand', 'release_version': '0.9.5',
             'chain_id': 'c1'},
            {'id': 'c1c', 'phase': 'contract', 'release_version': '0.9.6',
             'chain_id': 'c1', 'depends_on': ['e1']},
        ],
    }
    result = rt.validate_release_train(record)
    assert result['train'] == '2026.12'
    assert result['feature_flags']['ENABLE_RELEASE_TRAIN_GATES'] == 'off'
    assert len(result['migrations']) == 2
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_release_train(dict(record, n_minus_1_core_version='0.8.0'))
    assert exc_info.value.code == rt.RELEASE_N_MINUS_1_UNSUPPORTED
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_release_train(dict(record, schema_version='2.0'))
    assert exc_info.value.code == rt.RELEASE_TRAIN_SCHEMA_UNSUPPORTED
    with pytest.raises(rt.ReleaseTrainError) as exc_info:
        rt.validate_release_train(dict(record, feature_flags={'X': 'on'}))
    assert exc_info.value.code == rt.RELEASE_FEATURE_FLAG_UNKNOWN


def test_error_codes_are_unique_and_prefixed():
    assert len(rt.RELEASE_TRAIN_ERROR_CODES) == len(
        set(rt.RELEASE_TRAIN_ERROR_CODES))
    assert all(code.startswith('RELEASE_') for code in
               rt.RELEASE_TRAIN_ERROR_CODES)

# --- P2 PG 兼容（批 55 lite）: 仅默认租户上下文（无平台种子克隆）---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
