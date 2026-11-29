# -*- coding: utf-8 -*-
"""状态写回边界（CAP-05 / U-B3、U-B4）。

`meta/services` 内的裸写 `UPDATE ... SET status = ...` 必须只减不增：
新增状态回写一律走 `state_action.apply_state` / `advance_milestone`（声明式迁移），
存量豁免按文件登记在 `_LEGACY_WRITES`，条目数只能下降。

白名单来源：2026-11-29 全量扫描（35 文件 / 82 处），与 CAP-05 清单一致
（`shipment_service.py` 9 处、`transfer_order_service.py` 8 处）。
"""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_SERVICES_DIR = Path(__file__).resolve().parents[2] / 'services'

#: 单行内的 `SET ... status =`（不跨语句，避免把文档串当 SQL）
_STATUS_WRITE = re.compile(r'\bSET\b[^;\n]*\bstatus\b\s*=', re.IGNORECASE)

#: 存量豁免：相对 `meta/services` 的路径 → 允许出现次数（只减不增）
_LEGACY_WRITES = {
    'attachment_service.py': 2,
    'asset_task_service.py': 1,
    'audit_retry_worker.py': 2,
    'case_service.py': 1,
    'configuration_price_service.py': 2,
    'customer_invoice/lifecycle_mixin.py': 1,
    'customer_invoice/persistence_mixin.py': 1,
    'import_staging_service.py': 2,
    'internal_iso_pairing_service.py': 1,
    'inventory_reservation_service.py': 7,
    'pricing_service.py': 1,
    'print_repository.py': 5,
    'org_party_mirror_service.py': 1,
    'production_reporting_service.py': 2,
    'purchase_order_guard_service.py': 1,
    'quality_inspection_service.py': 3,
    'receipt/cancel_reverse_mixin.py': 3,
    'receipt/inventory_posting_mixin.py': 2,
    'receipt/posting_mixin.py': 1,
    'rule_config_publish_service.py': 4,
    'sales_order_fulfillment_service.py': 2,
    'sales_order_header_discount_service.py': 1,
    'sales_quotation_actions.py': 1,
    'sales_quotation_guard_service.py': 1,
    'shipment_service.py': 9,
    'supplier_award_service.py': 5,
    'supplier_negotiation_service.py': 3,
    'task_stage.py': 1,
    'transfer_order_service.py': 8,
    'transfer_shipment_service.py': 1,
    'transport_execution_service.py': 1,
    'vendor_invoice_charge_allocation_service.py': 1,
    'work_execution_service.py': 3,
    'work_order_closure_service.py': 1,
    'work_order_service.py': 1,
}


def _scan() -> dict:
    counts = {}
    for path in sorted(_SERVICES_DIR.rglob('*.py')):
        hits = len(_STATUS_WRITE.findall(path.read_text(encoding='utf-8')))
        if hits:
            counts[path.relative_to(_SERVICES_DIR).as_posix()] = hits
    return counts


def test_no_new_bare_status_writes():
    actual = _scan()
    added = sorted(set(actual) - set(_LEGACY_WRITES))
    assert not added, (
        '禁止新增裸写 SET status，请改走 state_action.apply_state：{0}'.format(added))


def test_legacy_status_writes_never_increase():
    actual = _scan()
    grew = {
        name: (allowed, actual.get(name, 0))
        for name, allowed in _LEGACY_WRITES.items()
        if actual.get(name, 0) > allowed
    }
    assert not grew, '存量豁免只减不增（文件: (允许, 实际)）：{0}'.format(grew)


def test_scan_pattern_self_test():
    assert _STATUS_WRITE.search("'UPDATE %s SET status = ?, updated_at = ?'")
    assert not _STATUS_WRITE.search("'UPDATE %s SET qty = ?'")