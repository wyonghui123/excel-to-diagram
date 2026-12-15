# -*- coding: utf-8 -*-
"""B5 声明补口守卫：supplier_negotiation 审批注册 / 5 个对象种子登记 / 迁移种子。"""
import sys
from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from meta.migrations.v580__numbering_sequences_b3 import NUMBER_SEQUENCES  # noqa: E402
from meta.migrations.v581__b5_seed_closure import (  # noqa: E402
    RETAIL_PERMISSIONS, SUPPLIER_SOURCING_MENU,
)

REGISTERED_OBJECTS = (
    'consignment_settlement', 'delivery', 'quality_inspection',
    'return_shipment', 'vendor_invoice',
)


def _require(object_id):
    path = _ROOT / 'meta' / 'schemas' / ('%s.yaml' % object_id)
    return yaml.safe_load(path.read_text(encoding='utf-8'))


def test_supplier_negotiation_declares_approval_block():
    data = _require('supplier_negotiation')
    approval = data.get('approval') or {}
    assert approval.get('table') == 'supplier_negotiations'
    assert approval.get('title_field') == 'negotiation_no'
    policies = (data.get('seeds') or {}).get('approval') or []
    assert any(item.get('code') == 'SN_AWARD' for item in policies)


def test_five_objects_registered_in_seed_requirements():
    path = _ROOT / 'meta' / 'config' / 'bo_seed_requirements.yaml'
    config = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    requirements = config.get('requirements') or {}
    for object_id in REGISTERED_OBJECTS:
        entry = requirements.get(object_id)
        assert entry, object_id
        assert entry.get('types'), object_id
        assert 'numbering' in entry, object_id


def test_b5_migration_seed_payloads_complete():
    assert len(RETAIL_PERMISSIONS) == 8
    assert all(code.startswith('retail:') for code, _n, _r in RETAIL_PERMISSIONS)
    assert SUPPLIER_SOURCING_MENU.get('menu_code') == 'supplier-sourcing'
    codes = {row[0] for row in NUMBER_SEQUENCES}
    assert 'WORK_PLAN_NO' in codes
    assert len(NUMBER_SEQUENCES) == 8
