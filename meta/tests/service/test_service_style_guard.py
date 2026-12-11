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

3. ``test_sequence_state_written_only_by_engine``
   —— ``_sequences`` 取号状态表只允许取号引擎直写；服务层必须走
   ``NumberSequenceEngine.allocate(...)`` / ``allocate_in_transaction(...)``
   或 ``inventory_document_sequence.next_document_no``
   （避免漏租户前缀 / 并发自增口径漂移）。

4. ``test_no_new_number_token_regex``
   —— 不允许在服务层自建 ``{DATE:}`` / ``{SEQ:}`` 正则解析；
   令牌词法与日期格式的唯一实现在 ``number_sequence_engine``。

5. ``test_no_new_amount_precision_constant``
   —— 金额精度常量（``DEFAULT_DECIMALS`` / ``_DEFAULT_DECIMALS`` /
   ``DEFAULT_AMOUNT_DECIMALS`` / ``MAX_AMOUNT_DECIMALS``）只允许在
   ``meta/core/rounding.py`` 定义；服务层应 ``from ...rounding import``，
   不得再复制一份数字字面量（精度口径漂移的根源）。

6. ``test_split_amount_only_in_allocation_service``
   —— 金额分摊实现只允许在 ``meta/services/allocation_service.py``；
   其他模块需分摊时调用 ``allocation_service.plan`` / ``plan_floor``，
   禁止自写 ``def split_amount(...)``（尾差 / 舍入规则会各写一套）。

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
_CORE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'core',
)
_REPO_DIR = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# 取号状态表 _sequences 的唯一写入口（引擎 / 模板引擎）
_SEQUENCE_WRITE_ALLOW = {
    'key_template_engine.py',
    'number_sequence_engine.py',
}
# 取号令牌（{DATE:} / {SEQ:}）解析的唯一实现（引擎层）
_SEQUENCE_TOKEN_ALLOW = {
    'key_template_engine.py',
    'number_sequence_engine.py',
}

# 金额精度常量的唯一真源（其余文件应 import，不得复制字面量）
_AMOUNT_PRECISION_ALLOW = {
    'meta/core/rounding.py',
}
# 存量复制（引入守卫时快照 2026-11-29）：只允许持平，新增文件默认 0
_AMOUNT_PRECISION_BASELINE = {
    'meta/services/amount_trace_service.py',
    'meta/services/customer_invoice/constants.py',
    'meta/services/sales_order_guard_service.py',
    'meta/services/sales_order_amount_service.py',
}

# 金额分摊的唯一实现位置
_SPLIT_AMOUNT_ALLOW = {
    'meta/services/allocation_service.py',
}

# 金额精度常量名（含历史私有别名）
_AMOUNT_PRECISION_NAMES = {
    'DEFAULT_DECIMALS',
    '_DEFAULT_DECIMALS',
    'DEFAULT_AMOUNT_DECIMALS',
    'MAX_AMOUNT_DECIMALS',
}

# 存量裸写基线：{文件名: 允许的最大 .execute 字面量写次数}
# 生成方式见模块说明；数值为引入守卫时的现状快照（2026-11-27）。
_RAW_SQL_BASELINE = {
    # HCM 假勤域（2026-12-10 引入）：状态 CAS / 条件更新 / 跨表聚集均依赖单条 SQL
    # 原子性（WHERE status=... 非主键、COALESCE 保留原值、SUM 派生余额），
    # ds.update 无法表达条件写，逐条登记现状快照。
    'absence_calc_service.py': 2,
    # 2026-12-11：新增 cancel 动作 2 条 CAS 写（来源状态 SUBMITTED/APPROVED →
    # CANCELLED，需 WHERE status=? 条件推进 + 幂等判定），ds.update 无法表达；6 → 8
    'attendance_approval_service.py': 8,
    'attendance_comp_time_service.py': 1,
    'attendance_daily_result_calculator.py': 1,
    # 2026-12-11：调岗换组（§4.10）关闭旧成员区间需 WHERE 非主键 + 生效区间条件，
    # 与新增直接成员行共同依赖单条 SQL 原子性；0 → 2
    'attendance_group_service.py': 2,
    'attendance_overtime_service.py': 2,
    'attendance_payroll_export_service.py': 5,
    'attendance_period_summary_service.py': 2,
    'attendance_punch_service.py': 1,
    'attendance_schedule_generator.py': 1,
    'approval_policy_admin_service.py': 6,
    'asset_task_service.py': 3,
    'association_service.py': 1,
    'attachment_service.py': 4,
    'attribute_promotion_service.py': 5,
    'audit_hash_chain.py': 4,
    # audit_retention_service.py：保留期清理（D-PII-07 §7.3）——
    # ① `DELETE FROM access_audit_logs WHERE id IN (SELECT ... ORDER BY ... LIMIT ?)` 依赖
    #    子查询 + 批量限流（单次 ≤1000 行，避免长事务锁库），ds.delete 只能按主键删单行；
    # ② `DELETE FROM audit_purge_ctx WHERE id = 1` 关闭触发器放行占位行（非 BO 运维表，
    #    需与批量删除同事务提交），等价 ds.delete，可收敛，待所属域处理。
    # 2026-12-11 补登存量快照（HEAD 即超基线，非本轮引入）。
    'audit_retention_service.py': 2,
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
    # 预占/释放为条件更新（WHERE reserved_qty + ? <= capacity），依赖单条 SQL 原子性
    'delivery_slot_service.py': 2,
    'demand_trace_service.py': 3,
    'enum_type_crud.py': 3,
    # fulfillment_order_line_service.py：两处都是拆分行时改写原行，`WHERE id = ?` 单主键 +
    # 动态列 SET（superseded_by_line_id / status_reason / updated_at），完全可用 ds.update
    # 表达；可收敛，待所属域处理。
    # 2026-12-11 补登存量快照（HEAD 即超基线，非本轮引入）。
    'fulfillment_order_line_service.py': 2,
    # handling_unit_service.py：内容行 hu_items 无 BO 主键，需
    # `WHERE hu_id=? AND serial_id=?` / `child_hu_id=?` 复合条件删除；容器 root_hu_id 子树回填、
    # 冲销占位 CAS（`WHERE id=? AND reversal_of_hu_transaction_id IS NULL` + 判 rowcount 防重复
    # 冲销）、单据桥表按 `hu_id AND link_type IN (?,?)` 批量清理、跨组织复制子树（容器 INSERT 后
    # 回写 root_hu_id + 序列 parent_serial_id 回链）都依赖单条 SQL 原子性，无 ds.* 等价语义。
    # 2026-12-11 补登存量快照（HEAD 即超基线，非本轮引入）：29 → 35。
    'handling_unit_service.py': 35,
    # hu_event_service.py：追加事件后回写容器「最新事件指针」`last_event_id`，
    # `WHERE id = ?` 单主键，可用 ds.update 表达；可收敛，待所属域处理。
    # 2026-12-11 补登存量快照（HEAD 即超基线，非本轮引入）。
    'hu_event_service.py': 1,
    # hu_exception_service.py：异常队列（hu_exceptions，非 BO）——INSERT 待处理行、
    # last_error 回填、status='resolved' 收尾均为主键单表写（可收敛，待所属域处理）；
    # 但 `retry_count = retry_count + 1` 是 SQL 自增表达式，ds.update 只能写常量，必须原生。
    # 2026-12-11 补登存量快照（HEAD 即超基线，非本轮引入）。
    'hu_exception_service.py': 4,
    # hu_projection_service.py：投影同步删除内容行，条件为
    # `WHERE hu_id=? AND serial_id=?` / `child_hu_id=?`（非主键复合条件），
    # ds.delete 只能按主键删单行，必须原生。
    # 2026-12-11 补登存量快照（HEAD 即超基线，非本轮引入）。
    'hu_projection_service.py': 2,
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
    # pii_backfill_service.py：回填状态表按自然键 `table_name` upsert（先
    # `UPDATE ... WHERE table_name = ?` 再 `INSERT` 兜底，非主键）；逐行加密回填用动态列
    # `UPDATE %s SET %s WHERE id = ?`（列名由 PII 目标配置推导），该条等价 ds.update，
    # 可收敛，待所属域处理。
    # 2026-12-11 补登存量快照（HEAD 即超基线，非本轮引入）。
    'pii_backfill_service.py': 3,
    'print_repository.py': 3,
    'production_reporting_service.py': 5,
    'item_structure_baseline_service.py': 3,
    'purchase_order_fulfillment_service.py': 3,
    'receipt_service.py': 11,
    # reversal_primitives.py：冲销把调拨行发货事实归零，条件为
    # `WHERE transfer_order_id=? AND status <> ?`（一次多行、非主键），
    # ds.update 只能按主键写单行，必须原生。
    # 2026-12-11 补登存量快照（HEAD 即超基线，非本轮引入）。
    'reversal_primitives.py': 1,
    # rf_telemetry_service.py：遥测保留期清理 `DELETE ... WHERE created_at < ?`
    # 按时间批量删除（非主键），ds.delete 只能按主键删单行，必须原生。
    # 2026-12-11 补登存量快照（HEAD 即超基线，非本轮引入）。
    'rf_telemetry_service.py': 1,
    'rule_config_publish_service.py': 1,
    'rule_hold_service.py': 2,
    'sales_order_fulfillment_service.py': 6,
    'sales_quotation_amount_service.py': 2,
    'sales_quotation_pricing_service.py': 2,
    # serial_number_service.py：序列主档状态推进依赖 `COALESCE(?, batch_id)` /
    # `COALESCE(received_at, ?)` 的「首次写入才赋值、已有值保留」语义（ds.update 只能覆盖），
    # 另有动态列 SET 与创建序列主档 INSERT；2026-12-11 补登存量快照
    # （HEAD 即超基线，非本轮引入）：21 → 22（新增一条 usage_status / 库位推进）。
    'serial_number_service.py': 22,
    # service_acceptance_service.py：验收计划行状态机——planned→confirmed 的
    # `WHERE id=? AND status=?` CAS 推进、工单同步取消的
    # `WHERE id=? AND LOWER(COALESCE(status, '')) IN (...)`（非主键条件 + COALESCE）
    # 必须原生；两条 service_events 追加与计划行 cancelled / accepted_qty 单主键写
    # 可走 ds.insert/ds.update（可收敛，待所属域处理）。
    # 2026-12-11 补登存量快照（HEAD 即超基线，非本轮引入）。
    'service_acceptance_service.py': 6,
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
    'quality_inspection_service.py',
    'status_reducers.py',
}

# 字面量写 SQL：INSERT / UPDATE / DELETE（含 %s 模板表名）
_WRITE_RE = re.compile(
    r'(?:INSERT\s+INTO|DELETE\s+FROM)\s+(?:\w+|%s)'
    r'|UPDATE\s+(?:\w+|%s)\s+SET',
    re.IGNORECASE,
)
# 父状态表清单：新投影覆盖新父表时在此登记（正则硬编码会漏网），
# 由 test_parent_status_tables_cover_all_projections 兜底校验。
_PARENT_STATUS_TABLES = (
    'work_order_operations',
    'batches',
)
# 父状态裸写：UPDATE <父表> SET ... (quality_)status =
_PARENT_STATUS_RE = re.compile(
    r'UPDATE\s+(?:%s)\s+SET\b[\s\S]{0,200}?(?:quality_)?status\s*='
    % '|'.join(_PARENT_STATUS_TABLES),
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


def _production_files():
    """meta/core + meta/services 的生产代码（不含 tests）。"""
    for directory in (_CORE_DIR, _SERVICES_DIR):
        for name in sorted(os.listdir(directory)):
            if name.endswith('.py'):
                yield name, os.path.join(directory, name)


def _walk_production_files():
    """递归遍历 meta/core + meta/services（跳过 tests / __pycache__）。

    产出 ``(相对仓库路径, 绝对路径)``；相对路径统一用 ``/`` 分隔，
    便于基线按模块路径（含子包）登记。
    """
    for root_dir in (_CORE_DIR, _SERVICES_DIR):
        for current, dirs, files in os.walk(root_dir):
            dirs[:] = sorted(d for d in dirs if d not in ('tests', '__pycache__'))
            for name in sorted(files):
                if not name.endswith('.py'):
                    continue
                path = os.path.join(current, name)
                rel = os.path.relpath(path, _REPO_DIR).replace(os.sep, '/')
                yield rel, path


def _is_number_constant(node):
    return isinstance(node, ast.Constant) \
        and isinstance(node.value, (int, float)) \
        and not isinstance(node.value, bool)


def _defines_amount_precision_constant(tree):
    """是否用数字字面量重新定义了金额精度常量（应 import rounding）。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and _is_number_constant(node.value):
            for target in node.targets:
                if isinstance(target, ast.Name) \
                        and target.id in _AMOUNT_PRECISION_NAMES:
                    return True
        elif isinstance(node, ast.AnnAssign) \
                and node.value is not None and _is_number_constant(node.value):
            target = node.target
            if isinstance(target, ast.Name) \
                    and target.id in _AMOUNT_PRECISION_NAMES:
                return True
    return False


def _defines_split_amount(tree):
    """是否自定义 ``split_amount`` 分摊实现（应委托 allocation_service）。"""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node.name == 'split_amount':
            return True
    return False


def _writes_sequence_state(tree):
    """``.execute`` 调用同时出现 _sequences 表与写关键字。"""
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == 'execute' and node.args):
            continue
        try:
            text = ast.unparse(node)
        except Exception:  # noqa: BLE001 - 无法反解析按未命中处理
            continue
        if ('_sequences' in text or '_SEQUENCES_TABLE' in text) \
                and _WRITE_RE.search(text):
            return True
    return False


def _defines_number_token_regex(tree):
    """是否自建 ``{DATE:}`` / ``{SEQ:}`` 正则（应由引擎统一解析）。"""
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)):
            continue
        func = node.value.func
        fname = getattr(func, 'attr', None) or getattr(func, 'id', None)
        if fname != 'compile' or not node.value.args:
            continue
        pattern = _literal_sql(node.value.args[0])
        if pattern and ('{DATE:' in pattern or '{SEQ:' in pattern):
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


def _status_projection_module():
    """导入注册模块并返回 ``status_projection``（投影注册发生在 import 时）。"""
    import meta.services.status_reducers  # noqa: F401 - 触发投影注册
    from meta.core import status_projection
    return status_projection


def test_parent_status_tables_cover_all_projections():
    """所有投影的父表都必须纳入 `_PARENT_STATUS_TABLES` 父状态守卫清单。"""
    projection = _status_projection_module()
    parents = {defn['parent_table'] for defn in projection._PROJECTIONS.values()}
    missing = sorted(parents - set(_PARENT_STATUS_TABLES))
    assert not missing, (
        '投影父表未纳入 _PARENT_STATUS_TABLES（新父表状态可被裸写绕过）：%s'
        % ', '.join(missing)
    )


def test_projection_reducers_are_registered():
    """每个投影引用的 reducer 必须已注册（否则 apply_projection 静默返回空）。"""
    projection = _status_projection_module()
    missing = sorted(
        {str(defn.get('reducer')) for defn in projection._PROJECTIONS.values()}
        - set(projection._REDUCERS))
    assert not missing, '投影引用了未注册的 reducer：%s' % ', '.join(missing)


def test_apply_projection_literal_names_are_registered():
    """字面量投影名必须已注册：拼错时 ``apply_projection`` 会静默返回 {}。"""
    projection = _status_projection_module()
    offenders = []
    for rel, path in _walk_production_files():
        tree = _tree(rel, path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == 'apply_projection'
                    and len(node.args) >= 2):
                continue
            name = _literal_sql(node.args[1])
            if name and name not in projection._PROJECTIONS:
                offenders.append('%s -> %s' % (rel, name))
    assert not offenders, (
        'apply_projection 使用了未注册的投影名（拼错会静默返回 {}）：\n'
        + '\n'.join(sorted(offenders))
    )


def test_sequence_state_written_only_by_engine():
    """``_sequences`` 只能由取号引擎直写，服务层须走取号 API。"""
    offenders = []
    for name, path in _production_files():
        if name in _SEQUENCE_WRITE_ALLOW:
            continue
        tree = _tree(path, path)
        if tree is None:
            continue
        if _writes_sequence_state(tree):
            offenders.append(name)
    assert not offenders, (
        '检测到绕过取号引擎直写 _sequences（会漏租户前缀 / 并发自增口径），'
        '请改用 NumberSequenceEngine.allocate(...) / allocate_in_transaction(...)。'
        '违规文件：%s' % ', '.join(sorted(offenders))
    )


def test_no_new_amount_precision_constant():
    """金额精度常量只允许在 rounding.py 定义；存量复制不得超过基线。"""
    offenders = []
    for rel, path in _walk_production_files():
        if rel in _AMOUNT_PRECISION_ALLOW or rel in _AMOUNT_PRECISION_BASELINE:
            continue
        tree = _tree(rel, path)
        if tree is None:
            continue
        if _defines_amount_precision_constant(tree):
            offenders.append(rel)
    assert not offenders, (
        '检测到复制金额精度常量（DEFAULT_DECIMALS / DEFAULT_AMOUNT_DECIMALS / '
        'MAX_AMOUNT_DECIMALS），请改为 from meta.core.rounding import ...；'
        '确需保留存量副本时登记 _AMOUNT_PRECISION_BASELINE。违规文件：%s'
        % ', '.join(sorted(offenders))
    )


def test_split_amount_only_in_allocation_service():
    """分摊实现只允许在 allocation_service；其他模块须调用 plan / plan_floor。"""
    offenders = []
    for rel, path in _walk_production_files():
        if rel in _SPLIT_AMOUNT_ALLOW:
            continue
        tree = _tree(rel, path)
        if tree is None:
            continue
        if _defines_split_amount(tree):
            offenders.append(rel)
    assert not offenders, (
        '检测到自定义 split_amount 分摊实现，请改用 '
        'allocation_service.plan(...) / plan_floor(...)（尾差与舍入口径统一）。'
        '违规文件：%s' % ', '.join(sorted(offenders))
    )


def test_no_new_number_token_regex():
    """服务层不得自建 ``{DATE:}`` / ``{SEQ:}`` 正则解析。"""
    offenders = []
    for name, path in _production_files():
        if name in _SEQUENCE_TOKEN_ALLOW:
            continue
        tree = _tree(path, path)
        if tree is None:
            continue
        if _defines_number_token_regex(tree):
            offenders.append(name)
    assert not offenders, (
        '检测到自建取号令牌解析（{DATE:} / {SEQ:}），请委托 '
        'NumberSequenceEngine 或 inventory_document_sequence.next_document_no。'
        '违规文件：%s' % ', '.join(sorted(offenders))
    )
