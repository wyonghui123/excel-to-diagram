# -*- coding: utf-8 -*-
"""全渠道 O1 · 架构守卫 / 单一事实源（SSOT）静态检查（O1-T6）。"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from meta.migrations import v580__omni_policy_metadata as v580

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
SERVICE_FILES = [
    REPO_ROOT / 'meta' / 'services' / 'omni_common.py',
    REPO_ROOT / 'meta' / 'services' / 'omni_policy_service.py',
    REPO_ROOT / 'meta' / 'services' / 'omni_atp_service.py',
    REPO_ROOT / 'meta' / 'services' / 'omni_profile_service.py',
    REPO_ROOT / 'meta' / 'api' / 'omni_api.py',
]
SCHEMA_FILES = [
    REPO_ROOT / 'meta' / 'schemas' / 'location_fulfillment_profile.yaml',
    REPO_ROOT / 'meta' / 'schemas' / 'inventory_policy.yaml',
    REPO_ROOT / 'meta' / 'schemas' / 'order_processing_rule.yaml',
    REPO_ROOT / 'meta' / 'schemas' / 'rule_hit_log.yaml',
]

FORBIDDEN_TABLES = (
    'omni_orders', 'omni_order_lines', 'omni_inventory', 'channel_stock',
    'omni_member', 'omni_member_account', 'omni_return_orders',
    'settlement_rule', 'omni_settlement', 'omni_settlement_rule',
)


def test_no_second_fact_tables_declared():
    joined = '\n'.join(v580.TABLE_SQLS)
    yaml_ids = set()
    for path in SCHEMA_FILES:
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
        yaml_ids.add(data['id'])
        yaml_ids.add(data['table_name'])
    assert yaml_ids == {
        'location_fulfillment_profile', 'location_fulfillment_profiles',
        'inventory_policy', 'inventory_policies',
        'order_processing_rule', 'order_processing_rules',
        'rule_hit_log', 'rule_hit_logs',
    }
    for forbidden in FORBIDDEN_TABLES:
        assert forbidden not in joined, forbidden
        assert forbidden not in yaml_ids, forbidden
    assert len(v580.TABLES) == 4
    assert not any(name.startswith('member_') for name in v580.TABLES)


def test_reservation_writes_delegated_to_inventory_service():
    write_patterns = [
        r'UPDATE\s+inventory_reservations',
        r'INSERT\s+INTO\s+inventory_reservations',
        r'DELETE\s+FROM\s+inventory_reservations',
        r'UPDATE\s+inventory_locks',
        r'INSERT\s+INTO\s+inventory_locks',
    ]
    for path in SERVICE_FILES:
        text = path.read_text(encoding='utf-8')
        for pattern in write_patterns:
            assert re.search(pattern, text, re.IGNORECASE) is None, \
                '%s 直接写预占/锁表: %s' % (path.name, pattern)
    policy_text = (REPO_ROOT / 'meta' / 'services' /
                   'omni_policy_service.py').read_text(encoding='utf-8')
    atp_text = (REPO_ROOT / 'meta' / 'services' /
                'omni_atp_service.py').read_text(encoding='utf-8')
    assert 'sync_reservation' in policy_text
    assert 'sync_reservation' in atp_text
    assert 'release_reservation' in policy_text


def test_atp_formula_single_point():
    formula_owners = []
    for path in SERVICE_FILES:
        text = path.read_text(encoding='utf-8')
        if 'atp_base' in text or 'platform_report_qty' in text:
            formula_owners.append(path.name)
    assert formula_owners == ['omni_atp_service.py']
    # 全渠道服务不得写死平台/门店分支
    for path in SERVICE_FILES:
        text = path.read_text(encoding='utf-8')
        assert 'platform ==' not in text, path.name
        assert 'if store_id ==' not in text, path.name


def test_rule_engine_has_no_script_eval_and_no_platform_branches():
    for path in SERVICE_FILES:
        text = path.read_text(encoding='utf-8')
        assert 'eval(' not in text, path.name
        assert 'exec(' not in text, path.name
    dsl_text = (REPO_ROOT / 'meta' / 'core' /
                'omni_rules_dsl.py').read_text(encoding='utf-8')
    assert 'eval(' not in dsl_text
    assert 'MAX_DEPTH' in dsl_text and 'MAX_LEAVES' in dsl_text


def test_channel_superset_and_blueprint_registered():
    policy = yaml.safe_load(SCHEMA_FILES[1].read_text(encoding='utf-8'))
    channel_field = [field for field in policy['fields']
                     if field['id'] == 'channel'][0]
    assert channel_field['enum_values'] == [
        'all', 'b2b', 'retail', 'ecommerce']
    server_text = (REPO_ROOT / 'meta' / 'server.py').read_text(
        encoding='utf-8')
    assert 'omni_bp' in server_text
    assert 'omni_compat_bp' in server_text
