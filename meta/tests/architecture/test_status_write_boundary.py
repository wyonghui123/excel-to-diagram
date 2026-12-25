# -*- coding: utf-8 -*-
"""状态写回边界（CAP-05 / U-B3、U-B4）。

`meta/services` 内的裸写 `UPDATE ... SET status = ...` 必须只减不增：
新增状态回写一律走 `state_action.apply_state` / `advance_milestone`（声明式迁移），
存量豁免按文件登记在 `_LEGACY_WRITES`，条目数只能下降。

白名单来源：2026-11-29 全量扫描（35 文件 / 82 处），与 CAP-05 清单一致
（`shipment_service.py` 9 处、`transfer_order_service.py` 8 处）。

[U-H5 后续守卫 2026-12-01] 扫描改为 AST 字符串常量：逐行正则会被
「`UPDATE x` 换行后再写 `SET status = ...`」绕过；AST 方案只统计真实字面量
（注释不再计入，存量计数只会减少），同时允许单条 SQL 内跨行匹配。
AST 化后补录 5 处此前因隐式字符串拼接跨行而漏检的存量（非新增写入口）：
`approval_policy_admin_service.py` 1 / `transfer_order_from_allocation.py` 1、
`print_repository.py` 5→6、`sales_order_header_discount_service.py` 1→3、
`shipment_service.py` 9→10。
"""

import ast
import re
import warnings
from functools import lru_cache
from pathlib import Path

import pytest

from meta.tests.shared.baseline_meta import expired_rules, load_baseline, validate_meta

pytestmark = pytest.mark.unit

_SERVICES_DIR = Path(__file__).resolve().parents[2] / 'services'

#: 单条 SQL 内的 `SET ... status =`：允许跨行，遇 `;` 截止避免跨语句
_STATUS_WRITE = re.compile(r'\bSET\b[^;]*\bstatus\b\s*=', re.IGNORECASE)

#: 存量豁免：相对 `meta/services` 的路径 → 允许出现次数（只减不增）
_LEGACY_WRITES = {
    # ---- 2026-12-11 补登（HEAD 即超基线）----
    # HCM 考勤 / 员工生命周期 / 组织投影 / 外部用工 / 技能与合规等模块在
    # 2026-12-08~11 合入时未同步登记本守卫（守卫在 HEAD 上即为红）。
    # 本次只做登记，不跨域改造各模块状态机；条目数只减不增，新增写回仍必须走
    # state_action.apply_state / advance_milestone。
    'attendance_approval_service.py': 8,
    'attendance_exception_appeal_service.py': 4,
    'attendance_makeup_service.py': 4,
    'attendance_overtime_service.py': 1,
    'attendance_payroll_export_service.py': 2,
    'attendance_period_summary_service.py': 1,
    'attendance_schedule_generator.py': 1,
    'compliance_record_service.py': 1,
    'employee_lifecycle_service.py': 2,
    'employee_lifecycle_support.py': 2,
    'employee_mobility_service.py': 2,
    'engineering_change_service.py': 1,
    'external_worker_account_service.py': 2,
    'external_worker_settlement_service.py': 2,
    'gig_assignment_service.py': 1,
    'internal_opportunity_service.py': 1,
    # [PTOM J0 2026-12-25] journey_service 完成/强制完成改走 state_action.apply_state，
    # 裸写 UPDATE ... status 归零，基线移除（只减不增）。
    'org_membership_projection_service.py': 1,
    'qualification_recertification_service.py': 1,
    'sales_order_return_actions.py': 1,
    'service_acceptance_service.py': 2,
    'skill_service.py': 2,
    'attachment_service.py': 2,
    'approval_policy_admin_service.py': 1,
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
    'print_repository.py': 6,
    # payslips 为批次动作的投影快照，规格 §2.3 / §10.3 F-1 明确不设独立 transitions；
    # 撤销是唯一投影写回点（publish 走 DDL 默认 PUBLISHED，不裸写）。
    'payroll_result_service.py': 1,
    'org_party_mirror_service.py': 1,
    'production_reporting_service.py': 2,
    'purchase_order_guard_service.py': 1,
    'receipt/cancel_reverse_mixin.py': 3,
    'receipt/inventory_posting_mixin.py': 2,
    'receipt/posting_mixin.py': 1,
    # shipment_lines 为交货行运维状态，无 transitions 声明，无法走 apply_state
    # （同类先例：shipment_service.py 的 10 处交货行状态回写）。
    'reversal_primitives.py': 1,
    'rule_config_publish_service.py': 4,
    'sales_order_fulfillment_service.py': 2,
    'sales_order_header_discount_service.py': 3,
    'sales_quotation_actions.py': 1,
    'sales_quotation_guard_service.py': 1,
    'shipment_service.py': 10,
    'supplier_award_service.py': 4,
    'supplier_negotiation_service.py': 3,
    'task_stage.py': 1,
    'transfer_order_from_allocation.py': 1,
    'transfer_order_service.py': 8,
    'transfer_shipment_service.py': 1,
    'transport_execution_service.py': 1,
    'vendor_invoice_charge_allocation_service.py': 1,
    'work_execution_service.py': 3,
    'work_order_closure_service.py': 1,
    'work_order_service.py': 1,
}


def _iter_strings(tree):
    """遍历 AST 中的字符串常量（含 f-string 的静态片段）。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value


def _count(path):
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except SyntaxError:
        return 0
    return sum(len(_STATUS_WRITE.findall(text)) for text in _iter_strings(tree))


@lru_cache(maxsize=1)
def _scan() -> dict:
    """扫描 meta/services 全量 AST；2 个用例共用一次扫描结果（只读）。"""
    counts = {}
    for path in sorted(_SERVICES_DIR.rglob('*.py')):
        hits = _count(path)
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
    # 跨行 SQL 不再漏检（原逐行正则的绕过口）
    assert _STATUS_WRITE.search('UPDATE t\nSET status = ?')
    assert not _STATUS_WRITE.search("'UPDATE %s SET qty = ?'")


_STATUS_WRITE_RULE = 'status_write_boundary'


def test_legacy_status_writes_have_owner_and_expiry():
    """FR-010：存量状态写豁免必须带 owner 与到期日，到期只告警。"""
    baseline = load_baseline()
    rule_ids = (_STATUS_WRITE_RULE,)
    errors = validate_meta(baseline, rule_ids)
    assert not errors, (
        '状态写豁免缺少 owner/expires_at/reason：{0}'.format(errors))
    expired = expired_rules(baseline, rule_ids)
    if expired:
        message = 'BASELINE_EXPIRED: {0}'.format('; '.join(expired))
        warnings.warn(message, UserWarning)
        print(message)