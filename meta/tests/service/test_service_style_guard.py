# -*- coding: utf-8 -*-
"""服务层数据访问 / 状态投影 风格守卫（防漂移）。

背景
----
两处通用化能力（见 ``meta/core/status_projection.py`` 与 ``meta/services/status_reducers.py``）
是“约定”，若无强制手段，后续新 BO / 新领域服务会重新写裸 SQL、或手工拼父状态，导致漂移。
本测试把约定固化为 **不允许新增违规** 的守卫：

1. ``test_no_new_raw_execute_write``
   —— ``meta/services`` 下通过 ``.execute(<字面量 SQL>)`` 直接写库（INSERT / UPDATE / DELETE）
   的次数不得超过基线。**新文件默认基线为 0**；存量文件只允许“持平或减少”。
   可走 ``ds.insert`` / ``ds.update`` 的简单单表增改应改走抽象；
   若确需原生 SQL（``COALESCE`` 首次写入语义、``WHERE`` 非主键、跨表/聚集等），
   保持现状即可（已计入基线）。

2. ``test_parent_status_written_only_in_allowlist``
   —— ``work_order_operations.status`` / ``batches.quality_status`` 的裸 ``UPDATE``
   只允许出现在白名单文件（投影框架 / 既有合法写入口）。
   新模块要改这两个父状态，必须改走
   ``apply_projection(...)`` / ``reduce_statuses(...)``，不得手写 ``UPDATE ... status``。

维护
----
- 减少裸写后无需改基线（只校验“不超过”）。
- 确需在存量文件新增原生写（且有正当理由）时，更新 ``_RAW_SQL_BASELINE`` 并注明原因。
- 若新增文件确实无法走 ``ds.*``（例如执行 DDL / 多表聚集），在基线里登记其文件与数量并注释原因。

说明：本文件本身包含 raw-SQL 关键字（用于检测），故声明 ALLOW_RAW_SQL 以免被
conftest 的 raw-SQL 守卫整体 skip。
"""
import ast
import os
import re

import pytest

pytestmark = pytest.mark.unit

_SERVICES_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'services',
)

# 存量裸写基线：{文件名: 允许的最大 .execute 字面量写次数}
# 生成方式见模块说明；数值为引入守卫时的现状快照（2026-11-27）。
_RAW_SQL_BASELINE = {
    'approval_policy_admin_service.py': 6,
    'asset_task_service.py': 3,
    'association_service.py': 1,
    'attachment_service.py': 4,
    'attribute_promotion_service.py': 5,
    'audit_hash_chain.py': 4,
    'audit_retry_worker.py': 3,
    'case_service.py': 4,
    'change_event_archive.py': 6,
    'condition_permission_service.py': 6,
    'confirmation_token_service.py': 4,
    'consignment_consumption_service.py': 1,
    'consignment_settlement_service.py': 2,
    'customer_consignment_service.py': 3,
    'customer_invoice_service.py': 8,
    'data_permission_service.py': 1,
    'deletion_service.py': 4,
    'demand_trace_service.py': 3,
    'enum_type_crud.py': 3,
    'handling_unit_service.py': 29,
    'import_staging_service.py': 3,
    'internal_iso_pairing_service.py': 2,
    'inventory_adjustment_service.py': 1,
    'inventory_count_service.py': 3,
    'inventory_document_sequence.py': 2,
    'inventory_posting_service.py': 8,
    'inventory_reservation_service.py': 9,
    'menu_auto_generator.py': 1,
    'menu_permission_service.py': 3,
    'notification_inbox_service.py': 1,
    'org_function_service.py': 2,
    'org_service.py': 5,
    'owner_transfer_service.py': 1,
    'permission_bundle_service.py': 3,
    'permission_cache.py': 2,
    'permission_migration.py': 4,
    'permission_service.py': 4,
    'permission_set_consistency_audit.py': 1,
    'permission_set_service.py': 8,
    'permission_sync_service.py': 1,
    'print_repository.py': 3,
    'production_reporting_service.py': 5,
    'project_structure_baseline_service.py': 3,
    'purchase_order_fulfillment_service.py': 3,
    'receipt_service.py': 11,
    'rule_config_publish_service.py': 1,
    'rule_hold_service.py': 2,
    'sales_order_fulfillment_service.py': 5,
    'sales_quotation_amount_service.py': 2,
    'sales_quotation_pricing_service.py': 2,
    'serial_number_service.py': 21,
    'shipment_service.py': 9,
    'subflow_template_store.py': 3,
    'supplier_award_service.py': 7,
    'supplier_negotiation_service.py': 1,
    'task_dependency_service.py': 2,
    'task_group_service.py': 1,
    'territory_guard_service.py': 1,
    'token_blacklist_service.py': 1,
    'trace_link_service.py': 4,
    'transfer_order_from_allocation.py': 1,
    'transfer_order_service.py': 14,
    'transfer_shipment_service.py': 3,
    'transport_appointment_service.py': 4,
    'transport_execution_service.py': 6,
    'wave_allocation_service.py': 2,
    'wave_template_service.py': 2,
    'work_execution_service.py': 3,
    # 存量裸写（工单关闭时取消未开始排程，一次 UPDATE 同改 status + updated_at）。
    # 引入守卫时漏登基线，本次补登为快照值；后续收敛可改走 ds.update。
    'work_order_closure_service.py': 1,
    'work_order_service.py': 10,
}

# 允许直接写父状态（投影框架 + 既有合法写入口）的文件
_PARENT_STATUS_ALLOW = {
    'operation_status_projection.py',
    'quality_rollup.py',
    'quality_inspection_service.py',
    'status_reducers.py',
}

# 字面量写 SQL：INSERT / UPDATE / DELETE（含 %s 模板表名）
_WRITE_RE = re.compile(
    r'(?:INSERT\s+INTO|DELETE\s+FROM)\s+(?:\w+|%s)'
    r'|UPDATE\s+(?:\w+|%s)\s+SET',
    re.IGNORECASE,
)
# 父状态裸写：UPDATE <父表> SET ... (quality_)status =
_PARENT_STATUS_RE = re.compile(
    r'UPDATE\s+(?:work_order_operations|batches)\s+SET\b[\s\S]{0,200}?'
    r'(?:quality_)?status\s*=',
    re.IGNORECASE,
)


def _service_files():
    for name in sorted(os.listdir(_SERVICES_DIR)):
        if name.endswith('.py'):
            yield name, os.path.join(_SERVICES_DIR, name)


def _parse(path):
    with open(path, 'r', encoding='utf-8') as handle:
        source = handle.read()
    try:
        return ast.parse(source)
    except SyntaxError:
        return None


_TREE_CACHE = {}


def _tree(name, path):
    """按文件名缓存 AST，两个用例共享一次解析。"""
    if name not in _TREE_CACHE:
        _TREE_CACHE[name] = _parse(path)
    return _TREE_CACHE[name]


def _literal_sql(node):
    """取 ``.execute`` 首参的字面量 SQL（Constant / JoinedStr / ``%`` 模板左值）。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return ''.join(
            value.value for value in node.values
            if isinstance(value, ast.Constant) and isinstance(value.value, str))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        return _literal_sql(node.left)
    return None


def _count_raw_writes(tree):
    total = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == 'execute' and node.args:
            text = _literal_sql(node.args[0])
            if text and _WRITE_RE.search(text):
                total += 1
    return total


def _writes_parent_status(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if _PARENT_STATUS_RE.search(node.value):
                return True
    return False


def test_no_new_raw_execute_write():
    """不允许新增裸 ``.execute`` 字面量写；存量不得超过基线。"""
    offenders = {}
    for name, path in _service_files():
        tree = _tree(name, path)
        if tree is None:
            continue
        count = _count_raw_writes(tree)
        allowed = _RAW_SQL_BASELINE.get(name, 0)
        if count > allowed:
            offenders[name] = (count, allowed)
    assert not offenders, (
        '检测到新增裸写 SQL（.execute 字面量 INSERT/UPDATE/DELETE），请改走 '
        'ds.insert / ds.update；确需原生 SQL（COALESCE / 非主键 WHERE / 跨表聚集）'
        '时更新 _RAW_SQL_BASELINE 并注明原因。违规文件(实际, 基线)：\n'
        + '\n'.join('%s: %s > %s' % (k, v[0], v[1])
                    for k, v in sorted(offenders.items()))
    )


def test_parent_status_written_only_in_allowlist():
    """父状态列只允许在投影框架 / 既有合法写入口文件中裸写。"""
    offenders = []
    for name, path in _service_files():
        if name in _PARENT_STATUS_ALLOW:
            continue
        tree = _tree(name, path)
        if tree is None:
            continue
        if _writes_parent_status(tree):
            offenders.append(name)
    assert not offenders, (
        '检测到绕过投影框架直接写 work_order_operations.status / '
        'batches.quality_status，请改用 apply_projection(...) / '
        'reduce_statuses(...)。违规文件：%s' % ', '.join(sorted(offenders))
    )
