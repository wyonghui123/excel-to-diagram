# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 架构守卫测试只执行内存库 append-only 触发器验证与 SQL 关键字扫描，不触碰业务数据
"""全渠道 O1 · 架构守卫 / 单一事实源（SSOT）静态检查（O1-T6）。"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
import yaml

from meta.migrations import v586__omni_policy_metadata as v586
from meta.migrations import v587__ecommerce_channel_metadata as v587
from meta.migrations import v588__omni_fulfillment_seed as v588
from meta.migrations import v589__ecommerce_delivery_restriction as v589
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
SERVICE_FILES = [
    REPO_ROOT / 'meta' / 'services' / 'omni_common.py',
    REPO_ROOT / 'meta' / 'services' / 'omni_policy_service.py',
    REPO_ROOT / 'meta' / 'services' / 'omni_atp_service.py',
    REPO_ROOT / 'meta' / 'services' / 'omni_profile_service.py',
    REPO_ROOT / 'meta' / 'api' / 'omni_api.py',
]
NEW_SERVICE_FILES = [
    REPO_ROOT / 'meta' / 'services' / 'omni_pickup_service.py',
    REPO_ROOT / 'meta' / 'services' / 'omni_promise_service.py',
    REPO_ROOT / 'meta' / 'services' / 'omni_store_fulfillment_service.py',
    REPO_ROOT / 'meta' / 'services' / 'omni_order_rule_service.py',
    REPO_ROOT / 'meta' / 'services' / 'channel_rule_service.py',
    REPO_ROOT / 'meta' / 'services' / 'channel_inventory_sync_service.py',
    REPO_ROOT / 'meta' / 'services' / 'delivery_restriction_service.py',
]
ALL_SERVICE_FILES = SERVICE_FILES + NEW_SERVICE_FILES
SCHEMA_FILES = [
    REPO_ROOT / 'meta' / 'schemas' / 'location_fulfillment_profile.yaml',
    REPO_ROOT / 'meta' / 'schemas' / 'inventory_policy.yaml',
    REPO_ROOT / 'meta' / 'schemas' / 'order_processing_rule.yaml',
    REPO_ROOT / 'meta' / 'schemas' / 'rule_hit_log.yaml',
]
B2C_SCHEMA_FILES = [
    REPO_ROOT / 'meta' / 'schemas' / 'channel_shop.yaml',
    REPO_ROOT / 'meta' / 'schemas' / 'channel_inbound_event.yaml',
    REPO_ROOT / 'meta' / 'schemas' / 'channel_order_raw.yaml',
    REPO_ROOT / 'meta' / 'schemas' / 'channel_order_ext.yaml',
    REPO_ROOT / 'meta' / 'schemas' / 'channel_listing.yaml',
    REPO_ROOT / 'meta' / 'schemas' / 'delivery_restriction.yaml',
]

FORBIDDEN_TABLES = (
    'omni_orders', 'omni_order_lines', 'omni_inventory', 'channel_stock',
    'omni_member', 'omni_member_account', 'omni_return_orders',
    'settlement_rule', 'omni_settlement', 'omni_settlement_rule',
)


def test_no_second_fact_tables_declared():
    joined = '\n'.join(v586.TABLE_SQLS)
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
    assert len(v586.TABLES) == 4
    assert not any(name.startswith('member_') for name in v586.TABLES)


def test_reservation_writes_delegated_to_inventory_service():
    write_patterns = [
        r'UPDATE\s+inventory_reservations',
        r'INSERT\s+INTO\s+inventory_reservations',
        r'DELETE\s+FROM\s+inventory_reservations',
        r'UPDATE\s+inventory_locks',
        r'INSERT\s+INTO\s+inventory_locks',
        r'UPDATE\s+inventory_balances',
        r'INSERT\s+INTO\s+inventory_balances',
    ]
    for path in ALL_SERVICE_FILES:
        text = path.read_text(encoding='utf-8')
        for pattern in write_patterns:
            assert re.search(pattern, text, re.IGNORECASE) is None, \
                '%s 直接写预占/锁/余额表: %s' % (path.name, pattern)
    policy_text = (REPO_ROOT / 'meta' / 'services' /
                   'omni_policy_service.py').read_text(encoding='utf-8')
    atp_text = (REPO_ROOT / 'meta' / 'services' /
                'omni_atp_service.py').read_text(encoding='utf-8')
    promise_text = (REPO_ROOT / 'meta' / 'services' /
                    'omni_promise_service.py').read_text(encoding='utf-8')
    assert 'sync_reservation' in policy_text
    assert 'sync_reservation' in atp_text
    assert 'release_reservation' in policy_text
    assert 'sync_reservation' in promise_text
    assert 'rebuild_reservation' in promise_text
    assert 'release_reservation' in promise_text


def test_atp_formula_single_point():
    formula_patterns = [
        r'qty_on_hand\s*[-+*/]',
        r'def\s+compute_atp\s*\(',
        r'active_reservations\s*=',
    ]
    for path in ALL_SERVICE_FILES:
        if path.name == 'omni_atp_service.py':
            continue
        text = path.read_text(encoding='utf-8')
        for pattern in formula_patterns:
            assert re.search(pattern, text) is None, \
                '%s 重复实现 ATP 公式: %s' % (path.name, pattern)
    # 全渠道服务不得写死平台/门店分支
    for path in ALL_SERVICE_FILES:
        text = path.read_text(encoding='utf-8')
        assert 'platform ==' not in text, path.name
        assert 'if store_id ==' not in text, path.name


def test_all_new_tables_frozen_whitelist():
    ddl = '\n'.join(
        list(v586.TABLE_SQLS) + list(v587.TABLE_SQLS) + list(v589.TABLE_SQLS))
    names = set(re.findall(
        r'CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-z_][a-z0-9_]*)',
        ddl, re.IGNORECASE))
    expected = {
        'location_fulfillment_profiles', 'inventory_policies',
        'order_processing_rules', 'rule_hit_logs',
        'channel_shops', 'channel_inbound_events', 'channel_order_raws',
        'channel_order_exts', 'channel_listings', 'delivery_restrictions',
    }
    assert len(names) == 10
    assert names == expected
    for forbidden in FORBIDDEN_TABLES:
        assert forbidden not in names, forbidden
    yaml_ids = set()
    for path in B2C_SCHEMA_FILES:
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
        yaml_ids.add(data['table_name'])
    assert yaml_ids <= names


def test_task_kinds_declared_and_decision_key_pointer():
    task = yaml.safe_load(
        (REPO_ROOT / 'meta' / 'schemas' / 'task.yaml').read_text(
            encoding='utf-8'))
    field = [item for item in task['fields']
             if item['id'] == 'task_kind'][0]
    declared = {item['value'] for item in field['enum_values']}
    # S5：24 告警类 task_kind 已退役至 alert_event.alert_type（v588 种子中的 6 值同步退役）
    retired = {
        'atp_calibrate', 'offline_conflict', 'channel_off_shelf',
        'store_short_pick', 'promise_recalc', 'pickup_slot_release'}
    required = {row[0] for row in v588.TASK_KIND_SEED} - retired
    assert required <= declared
    assert not (retired & declared), sorted(retired & declared)
    promise_text = (REPO_ROOT / 'meta' / 'services' /
                    'omni_promise_service.py').read_text(encoding='utf-8')
    assert 'redispatch:%s:%s' not in promise_text
    assert "decision_key or ('rule:0:v0:%s' % location_id)" in promise_text


def test_rule_engine_has_no_script_eval_and_no_platform_branches():
    for path in SERVICE_FILES:
        text = path.read_text(encoding='utf-8')
        assert 'eval(' not in text, path.name
        assert 'exec(' not in text, path.name
    dsl_text = (REPO_ROOT / 'meta' / 'core' /
                'omni_rules_dsl.py').read_text(encoding='utf-8')
    assert 'eval(' not in dsl_text
    assert 'MAX_DEPTH' in dsl_text and 'MAX_LEAVES' in dsl_text


def test_omni_services_do_not_import_channel_modules():
    """G-GEN-1: meta/services/omni_*.py 禁止 import channel_* / meta.services.channel_*。"""
    services_dir = REPO_ROOT / 'meta' / 'services'
    omni_files = sorted(services_dir.glob('omni_*.py'))
    assert omni_files, 'omni_* 服务文件缺失'
    offenders = []
    for path in omni_files:
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            modules = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ''
                modules = [base]
                if base == 'meta.services':
                    modules.extend(
                        '%s.%s' % (base, alias.name)
                        for alias in node.names)
            for module in modules:
                if any(part.startswith('channel_')
                       for part in module.split('.')):
                    offenders.append((path.name, module))
    assert not offenders, 'omni_* 反向依赖 channel_*: %s' % sorted(set(offenders))


def test_plan_fulfillment_delegates_routing_without_first_fit():
    """G-GEN-2: plan_fulfillment 委托 intake_order/decide；禁 first_fit/warehouse_stock。"""
    rule_text = (REPO_ROOT / 'meta' / 'services' /
                 'omni_order_rule_service.py').read_text(encoding='utf-8')
    shell_text = (REPO_ROOT / 'meta' / 'services' /
                  'channel_rule_service.py').read_text(encoding='utf-8')
    for name, text in (('omni_order_rule_service.py', rule_text),
                       ('channel_rule_service.py', shell_text)):
        assert 'first_fit' not in text, name
        assert 'warehouse_stock' not in text, name
        assert '_allocations_for_line' not in text, name
    assert 'intake_order' in rule_text
    assert 'OmniOrderFlowService' in rule_text
    # 仅 omni_routing_service 允许 UPDATE fulfillment_order_lines.location_id
    for path in sorted((REPO_ROOT / 'meta' / 'services').glob('*.py')):
        if path.name == 'omni_routing_service.py':
            continue
        text = path.read_text(encoding='utf-8')
        for match in re.finditer(
                r'UPDATE\s+fulfillment_order_lines\s+SET\b([^\'"]*)',
                text, re.IGNORECASE):
            assert not re.search(r'\blocation_id\s*=', match.group(1),
                                 re.IGNORECASE), path.name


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


def test_g_gen_3_omni_after_sale_ssot():
    """G-GEN-3: 售后不直写事实表（委托 CaseService / BO），退款端口缺失 fail-closed。"""
    service_text = (REPO_ROOT / 'meta' / 'services' /
                    'omni_after_sale_service.py').read_text(encoding='utf-8')
    protected = ('sales_orders', 'retail_returns', 'inventory_balances',
                 'inventory_transactions', 'cases')
    for table in protected:
        patterns = (
            r'INSERT\s+INTO\s+%s\b' % table,
            r'UPDATE\s+%s\b' % table,
            r'DELETE\s+FROM\s+%s\b' % table,
            r"_insert\(\s*['\"]%s['\"]" % table,
            r"_update\(\s*['\"]%s['\"]" % table,
        )
        for pattern in patterns:
            assert re.search(pattern, service_text, re.IGNORECASE) is None, \
                'omni_after_sale_service.py 直接写 %s: %s' % (table, pattern)
    # 仅允许直写 tasks / audit_logs
    assert re.search(r"_insert\(\s*['\"]tasks['\"]", service_text, re.IGNORECASE)
    assert re.search(r"_update\(\s*['\"]tasks['\"]", service_text, re.IGNORECASE)
    assert re.search(r"_insert\(\s*['\"]audit_logs['\"]",
                     service_text, re.IGNORECASE)
    # 案例头必须委托 CaseService
    assert '_case_service()' in service_text
    for call in ('open_case(', 'set_stage(', 'cancel_case(', 'touch_case('):
        assert call in service_text, call
    # 退款端口：服务端注入 + 缺失 fail-closed
    server_text = (REPO_ROOT / 'meta' / 'server.py').read_text(
        encoding='utf-8')
    assert 'refund_port=get_refund_port()' in server_text
    api_text = (REPO_ROOT / 'meta' / 'api' /
                'omni_after_sale_api.py').read_text(encoding='utf-8')
    assert re.search(r'def init_services\([^)]*refund_port', api_text)
    assert 'refund_port is None' in service_text
    assert 'AFTER_SALE_REFUND_PORT_UNAVAILABLE' in service_text


def _delivery_writer_modules():
    """扫描 meta/services 中写 deliveries/shipments 的模块集合。"""
    services_dir = REPO_ROOT / 'meta' / 'services'
    direct = re.compile(
        r'(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+["\'`]?'
        r'(?:deliveries|shipments)\b'
        r'|\.(?:insert|update|delete|save|batch_save)\(\s*'
        r'["\'](?:deliveries|shipments)["\']',
        re.IGNORECASE)
    alias_def = re.compile(
        r'\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*'
        r'["\'](?:deliveries|shipments)["\']')
    resolver = re.compile(
        r'MetadataResolver\.table_name\(\s*["\']shipment["\']\s*\)')
    writers = {}
    for path in sorted(services_dir.rglob('*.py')):
        text = path.read_text(encoding='utf-8')
        hits = []
        if direct.search(text):
            hits.append('direct')
        for alias in sorted(set(alias_def.findall(text))):
            if re.search(
                    r'\.(?:insert|update|delete|save|batch_save)\(\s*%s\b'
                    % re.escape(alias), text):
                hits.append('api:%s' % alias)
            if re.search(
                    r'(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+'
                    r'%s[^\n]*(?:\n[^\n]*){0,8}%\s*\(?\s*'
                    + re.escape(alias) + r'\b',
                    text, re.IGNORECASE):
                hits.append('sql:%s' % alias)
        if resolver.search(text) and re.search(
                r'INSERT\s+INTO\s+%s', text, re.IGNORECASE):
            hits.append('resolver')
        if hits:
            writers[str(path.relative_to(services_dir)).replace('\\', '/')] = \
                hits
    return writers


def test_g_gen_4_channel_waybill_single_writer():
    """G-GEN-4: 写 deliveries/shipments 模块集合快照；waybill 禁直写两表。"""
    writers = _delivery_writer_modules()
    expected = {
        'case_executors/case_service_grc.py',
        'case_executors/delivery_discrepancy.py',
        'delivery_change_service.py',
        'handling_unit_service.py',
        'omni_order_flow_service.py',
        'serial_number_service.py',
        'retail_return_posting.py',
        'shipment_service.py',
        'subcontract_service.py',
        'transfer_shipment_service.py',
    }
    assert set(writers) == expected, writers
    waybill_text = (REPO_ROOT / 'meta' / 'services' /
                    'channel_waybill_service.py').read_text(encoding='utf-8')
    assert 'channel_waybill_service.py' not in writers
    for table in ('deliveries', 'shipments'):
        patterns = (
            r'INSERT\s+INTO\s+%s\b' % table,
            r'UPDATE\s+%s\b' % table,
            r'DELETE\s+FROM\s+%s\b' % table,
            r'\.(?:insert|update|delete|save|batch_save)\(\s*'
            r'["\']%s["\']' % table,
        )
        for pattern in patterns:
            assert re.search(pattern, waybill_text, re.IGNORECASE) is None, \
                'channel_waybill_service.py 直接写 %s: %s' % (table, pattern)
    assert '_upsert_delivery' not in waybill_text
    assert '_find_delivery' not in waybill_text
    # 面单/发货落库统一委托 OmniOrderFlowService
    assert 'self.flow.record_delivery(' in waybill_text
    assert 'self.flow.report_shipment(' in waybill_text
    flow_text = (REPO_ROOT / 'meta' / 'services' /
                 'omni_order_flow_service.py').read_text(encoding='utf-8')
    assert 'def record_delivery(' in flow_text
    assert len(re.findall(r'INSERT\s+INTO\s+deliveries\b',
                          flow_text, re.IGNORECASE)) == 1
    assert len(re.findall(r'UPDATE\s+deliveries\b',
                          flow_text, re.IGNORECASE)) == 1


def test_g_gen_5_order_change_through_change_requests():
    """G-GEN-5: 取消/改址/拦截仅经 change_requests；渠道服务只做薄适配。"""
    channel_text = (REPO_ROOT / 'meta' / 'services' /
                    'channel_order_change_service.py').read_text(
                        encoding='utf-8')
    omni_path = (REPO_ROOT / 'meta' / 'services' /
                 'omni_order_change_service.py')
    assert omni_path.exists()
    omni_text = omni_path.read_text(encoding='utf-8')
    # 渠道服务禁止直接改订单状态为取消 / 直接释放预占 / 直接写 change_requests
    forbidden = (
        r'UPDATE\s+sales_orders\b',
        r'apply_state\s*\(',
        r'\.release_order_locks\s*\(',
        r'\.release_hold\s*\(',
        r'(?:_insert_row|_update_row)\(\s*CR_TABLE',
    )
    for pattern in forbidden:
        assert re.search(pattern, channel_text, re.IGNORECASE) is None, \
            'channel_order_change_service.py 越权: %s' % pattern
    # 渠道服务委托 OMS 域统一变更服务
    assert 'OmniOrderChangeService' in channel_text
    assert 'self.omni.cancel_order(' in channel_text
    assert 'self.omni.request_address_change(' in channel_text
    assert 'self.omni.record_change_result(' in channel_text
    # OMS 域服务统一经 change_requests 闭环（取消 target=sales_order，改址 target=delivery）
    assert re.search(r'(?m)^(?:from|import)\s+.*\bchannel_', omni_text) is None
    assert 'CR_TABLE' in omni_text
    assert re.search(r'_insert_row\(\s*CR_TABLE', omni_text)
    assert re.search(r'_update_row\(\s*CR_TABLE', omni_text)
    assert "'sales_order'" in omni_text
    assert "'delivery'" in omni_text
    assert "'change_requests'" in omni_text or 'change_requests' in omni_text
    assert 'release_order_locks(' in omni_text
    assert 'release_hold(' in omni_text
    assert 'apply_state(' in omni_text
    # 三阶段门禁由交付域判定（OMS 域服务不重复实现）
    assert 'delivery_change.classify_stage(' in omni_text
    assert 'delivery_change.validate_request(' in omni_text


def test_b2b_confirm_hooks_unified_intake():
    """C2-T1: B2B 确认入口挂接统一 intake，与平台单共用规则链路。"""
    guard_text = (REPO_ROOT / 'meta' / 'services' /
                  'sales_order_guard_interceptor.py').read_text(
                      encoding='utf-8')
    flow_text = (REPO_ROOT / 'meta' / 'services' /
                 'omni_order_flow_service.py').read_text(encoding='utf-8')
    seed_text = (REPO_ROOT / 'meta' / 'migrations' /
                 'v588__omni_fulfillment_seed.py').read_text(encoding='utf-8')
    # 确认钩子调用统一 intake 并显式声明 b2b 渠道
    assert 'OmniOrderFlowService' in guard_text
    assert re.search(
        r'intake_order\([^)]*channel\s*=\s*[\'"]b2b[\'"]',
        guard_text, re.DOTALL)
    # intake 支持 channel 注入，供 review/route/redispatch 规则命中
    assert re.search(
        r'def intake_order\([^)]*channel\b', flow_text, re.DOTALL)
    assert "ctx['channel']" in flow_text or 'ctx.setdefault(\'channel\'' \
        in flow_text
    # 默认规则种子覆盖 review/route/redispatch 且归 B2B 渠道
    for key, rule_type in (
            ('B2B_REVIEW_FALLBACK', 'review'),
            ('B2B_ROUTE_DEFAULT', 'route'),
            ('B2B_REDISPATCH_DEFAULT', 'redispatch')):
        assert re.search(
            r"%s'[^\n]*'%s'" % (key, rule_type), seed_text)


def _branch_nodes(text):
    tree = ast.parse(text)
    return [node for node in ast.walk(tree)
            if isinstance(node, (ast.If, ast.For, ast.While, ast.Try))]


def test_g_gen_1_compat_shells_deprecated_and_thin():
    """G-GEN-1: 兼容壳只转发、无 SQL/分支，且标注 deprecated + 下线计划。"""
    sql_patterns = (
        r'\bSELECT\b', r'\bINSERT\s+INTO\b', r'\bUPDATE\b',
        r'\bDELETE\s+FROM\b',
    )
    for name in ('channel_rule_service.py', 'channel_exception_service.py'):
        text = (REPO_ROOT / 'meta' / 'services' / name).read_text(
            encoding='utf-8')
        assert 'deprecated' in text.lower(), name
        assert '下线计划' in text, name
        assert not _branch_nodes(text), '%s 含分支逻辑' % name
        for pattern in sql_patterns:
            assert re.search(pattern, text, re.IGNORECASE) is None, \
                '%s 含 SQL 语句: %s' % (name, pattern)
    rule_text = (REPO_ROOT / 'meta' / 'services' /
                 'channel_rule_service.py').read_text(encoding='utf-8')
    assert 'OmniOrderRuleService' in rule_text
    exc_text = (REPO_ROOT / 'meta' / 'services' /
                'channel_exception_service.py').read_text(encoding='utf-8')
    assert 'OmniReadModelService' in exc_text
    api_text = (REPO_ROOT / 'meta' / 'api' /
                'ecommerce_api.py').read_text(encoding='utf-8')
    for func in ('ecommerce_orders', 'ecommerce_exceptions'):
        match = re.search(
            r'def %s\(\):\s*\n\s*"""(.*?)"""' % func, api_text, re.DOTALL)
        assert match, func
        doc = match.group(1)
        assert 'deprecated' in doc.lower() and '下线计划' in doc, func
        assert 'allowed_shop_ids=_allowed_shop_ids()' in api_text


def test_g_gen_2_channel_services_do_not_write_protected_facts():
    """G-GEN-2: 渠道服务/适配器不得直写履约/退货/库存/案例事实表。"""
    services_dir = REPO_ROOT / 'meta' / 'services'
    protected = (
        'deliveries', 'shipments', 'retail_returns', 'inventory_balances',
        'inventory_transactions', 'cases', 'sales_order_returns',
        'sales_return_orders')
    names = '|'.join(protected)
    statement = re.compile(
        r'\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+'
        r'["\'`]?(?:%s)\b' % names, re.IGNORECASE)
    api_write = re.compile(
        r'\.(?:insert|update|delete|save|batch_save)\(\s*'
        r'["\'](?:%s)["\']' % names, re.IGNORECASE)
    offenders = []
    sales_order_inserters = set()
    for path in sorted(services_dir.rglob('*.py')):
        is_channel = path.name.startswith('channel_')
        is_adapter = 'adapters' in path.parts
        if not (is_channel or is_adapter):
            continue
        text = path.read_text(encoding='utf-8')
        if statement.search(text) or api_write.search(text):
            offenders.append(path.name)
        if is_channel:
            if re.search(r'\bINSERT\s+INTO\s+sales_orders\b', text,
                         re.IGNORECASE):
                sales_order_inserters.add(path.name)
            assert re.search(r'\bUPDATE\s+sales_orders\b', text,
                             re.IGNORECASE) is None, \
                '%s 直接 UPDATE sales_orders' % path.name
    assert not offenders, '渠道服务直写受保护事实表: %s' % offenders
    # 初始平台单销售单落库由映射服务承担（唯一入口），其余渠道服务不得插入
    assert sales_order_inserters <= {'channel_order_map_service.py'}
    # C4-T3: 平台客服入口只做薄委托，不含任何写 SQL
    c4_text = (REPO_ROOT / 'meta' / 'api' /
               'ecommerce_c4_routes.py').read_text(encoding='utf-8')
    for pattern in (r'\bINSERT\s+INTO\b', r'\bUPDATE\s+\w+\s+SET\b',
                    r'\bDELETE\s+FROM\b'):
        assert re.search(pattern, c4_text, re.IGNORECASE) is None, pattern


def test_g_gen_6_order_read_model_single_and_exception_center():
    """G-GEN-6: 订单读模型唯一为 OmniReadModelService，兼容壳仅委托。"""
    rm_text = (REPO_ROOT / 'meta' / 'services' /
               'omni_read_model_service.py').read_text(encoding='utf-8')
    assert 'class OmniReadModelService' in rm_text
    assert 'READ_ONLY = True' in rm_text
    for token in ('def sources(', 'def orders(', 'def exceptions('):
        assert token in rm_text, token
    for pattern in (r'\bINSERT\s+INTO\b', r'\bUPDATE\b',
                    r'\bDELETE\s+FROM\b'):
        assert re.search(pattern, rm_text, re.IGNORECASE) is None, pattern
    assert 'tenant_clause' in rm_text and 'allowed_shop_ids' in rm_text
    for token in ('channel_order_raws', 'channel_inbound_events', 'tasks'):
        assert token in rm_text, token
    shell_text = (REPO_ROOT / 'meta' / 'services' /
                  'channel_exception_service.py').read_text(
                      encoding='utf-8')
    assert 'OmniReadModelService' in shell_text
    assert 'def orders(' in shell_text and 'def exceptions(' in shell_text
    services_dir = REPO_ROOT / 'meta' / 'services'
    for path in sorted(services_dir.glob('channel_*.py')):
        if path.name == 'channel_exception_service.py':
            continue
        text = path.read_text(encoding='utf-8')
        assert not re.search(r'^\s*def orders\(', text, re.M), path.name


def test_g_gen_7_price_single_source_no_test_injection():
    """G-GEN-7: 取价只读内部价表/统一取价，platform_price 仅镜像。"""
    text = (REPO_ROOT / 'meta' / 'services' /
            'channel_inventory_sync_service.py').read_text(encoding='utf-8')
    assert re.search(r'def [^\n]*\([^)]*\binternal_price\b', text) is None
    assert 'PricingDeterminationService' in text
    assert 'rate_records' in text and 'rate_tables' in text
    for pattern in (r'\bINSERT\s+INTO\s+rate_', r'\bUPDATE\s+rate_',
                    r'\bDELETE\s+FROM\s+rate_'):
        assert re.search(pattern, text, re.IGNORECASE) is None, pattern
    for func in ('_resolve_price', '_internal_price',
                 '_price_from_determination', '_price_from_rate_record'):
        match = re.search(
            r'\n    def %s\(.*?(?=\n    def |\Z)' % func, text, re.DOTALL)
        assert match, func
        assert 'platform_price' not in match.group(0), \
            '%s 不得以 platform_price 作为取价来源' % func
    test_text = (REPO_ROOT / 'meta' / 'tests' / 'ecommerce' /
                 'test_channel_inventory_sync.py').read_text(
                     encoding='utf-8')
    assert 'internal_price=' not in test_text
    assert not re.search(r'sync_listing\([^)]*\binternal_price\b', test_text)
    assert 'follow_rate_table' in test_text and 'rate_records' in test_text


def test_g_gen_8_platform_review_validates_before_review_single_path():
    """G-GEN-8: 平台审单薄壳不复制逻辑，validate 先于 review 且阻断零副作用。"""
    shell_text = (REPO_ROOT / 'meta' / 'services' /
                  'channel_rule_service.py').read_text(encoding='utf-8')
    assert 'OmniOrderRuleService' in shell_text
    assert 'self._impl.review_order_with_validation(' in shell_text
    assert 'self._impl.review_order(' not in shell_text
    for token in ('evaluate_rules', 'validate_condition',
                  'validate_action', 'log_rule_hit'):
        assert token not in shell_text, token
    impl_text = (REPO_ROOT / 'meta' / 'services' /
                 'omni_order_rule_service.py').read_text(encoding='utf-8')
    run_match = re.search(
        r'\n    def run_order_rules\(.*?(?=\n    def |\Z)', impl_text,
        re.DOTALL)
    assert run_match, 'run_order_rules'
    run_body = run_match.group(0)
    assert 'self.validate_order(' in run_body
    assert 'self.review_order(' in run_body
    assert run_body.index('self.validate_order(') < \
        run_body.index('self.review_order(')
    platform_match = re.search(
        r'\n    def review_order_with_validation\(.*?(?=\n    def |\Z)',
        impl_text, re.DOTALL)
    assert platform_match, 'review_order_with_validation'
    assert 'self.run_order_rules(' in platform_match.group(0)
    api_text = (REPO_ROOT / 'meta' / 'api' /
                'ecommerce_api.py').read_text(encoding='utf-8')
    review_match = re.search(
        r'def review_channel_order\(.*?(?=\n@|\ndef |\Z)', api_text,
        re.DOTALL)
    assert review_match, 'review_channel_order'
    review_body = review_match.group(0)
    for token in ('VALIDATION_REJECTED', 'VALIDATION_HOLD',
                  'RULE_FIELD_MISSING', 'status=409'):
        assert token in review_body, token
    assert 'ChannelRuleService(_ds()).review_order(' in review_body
    # C4-T3: 平台代理下单入口引用 intake_order(source='agent', operator_id)
    c4_text = (REPO_ROOT / 'meta' / 'api' /
               'ecommerce_c4_routes.py').read_text(encoding='utf-8')
    for token in ('/orders/<int:order_id>/agent-intake', '.agent_intake(',
                  "operator_id=body.get('operator_id')",
                  'VALIDATION_REJECTED', 'VALIDATION_HOLD',
                  'RULE_FIELD_MISSING', 'status=409'):
        assert token in c4_text, token
    shell_text = (REPO_ROOT / 'meta' / 'services' /
                  'channel_exception_service.py').read_text(encoding='utf-8')
    assert "source='agent'" in shell_text and 'operator_id' in shell_text


def test_g_gen_8_validation_block_zero_side_effects_and_reject_delegates():
    """G-GEN-8: 阻断/挂起零副作用；reject 委托领域取消，不直写销售单状态。"""
    rule_text = (REPO_ROOT / 'meta' / 'services' /
                 'omni_order_rule_service.py').read_text(encoding='utf-8')
    reject_match = re.search(
        r'\n    def _validate_reject\(.*?(?=\n    def |\Z)', rule_text,
        re.DOTALL)
    assert reject_match, '_validate_reject'
    reject_body = reject_match.group(0)
    assert 'OmniOrderChangeService' in reject_body
    assert '.cancel_order(' in reject_body
    for pattern in (r'UPDATE\s+sales_orders', r'INSERT\s+INTO\s+sales_orders',
                    r"status\s*=\s*'cancelled'"):
        assert re.search(pattern, reject_body, re.IGNORECASE) is None, pattern
    flow_text = (REPO_ROOT / 'meta' / 'services' /
                 'omni_order_flow_service.py').read_text(encoding='utf-8')
    intake_match = re.search(
        r'\n    def intake_order\(.*?(?=\n    def |\Z)', flow_text,
        re.DOTALL)
    assert intake_match, 'intake_order'
    intake_body = intake_match.group(0)
    block_idx = intake_body.index(
        "str(validation.get('status')) != 'allowed'")
    route_idx = intake_body.index('self.routing.decide(')
    assert block_idx < route_idx
    assert "'routed': False" in intake_body
    assert 'decision_key' not in intake_body
    for token in ("'source': source", "'operator_id': operator_id",
                  'AGENT_OPERATOR_REQUIRED', 'http_status=400'):
        assert token in intake_body, token


def test_g_gen_10_skip_idempotent_and_rule_hit_append_only():
    """G-GEN-10: 无 validate 规则幂等 skipped 日志；rule_hit_logs 只追加。"""
    policy_text = (REPO_ROOT / 'meta' / 'services' /
                   'omni_policy_service.py').read_text(encoding='utf-8')
    for pattern in (r'\bUPDATE\s+rule_hit_logs\b',
                    r'\bDELETE\s+FROM\s+rule_hit_logs\b'):
        assert re.search(pattern, policy_text, re.IGNORECASE) is None, pattern
    log_match = re.search(
        r'\n    def log_rule_hit\(.*?(?=\n    def |\Z)', policy_text,
        re.DOTALL)
    assert log_match, 'log_rule_hit'
    log_body = log_match.group(0)
    assert 'INSERT OR IGNORE INTO rule_hit_logs' in log_body
    assert 'ON CONFLICT' in log_body or 'SELECT id FROM rule_hit_logs' \
        in log_body
    rule_text = (REPO_ROOT / 'meta' / 'services' /
                 'omni_order_rule_service.py').read_text(encoding='utf-8')
    validate_match = re.search(
        r'\n    def validate_order\(.*?(?=\n    def |\Z)', rule_text,
        re.DOTALL)
    assert validate_match, 'validate_order'
    validate_body = validate_match.group(0)
    assert "'skipped'" in validate_body
    assert "'NO_VALIDATE_RULE'" in validate_body
    assert '0, 0, \'validate\'' in validate_body
    assert "False, 'skipped'" in validate_body


def test_g_gen_11_after_sale_delegates_evidence_and_approval():
    """G-GEN-11: after_sale 新动作不直写库存/财务；缺证据/审批拒执行。"""
    dsl_text = (REPO_ROOT / 'meta' / 'core' /
                'omni_rules_dsl.py').read_text(encoding='utf-8')
    for action_name in ('chargeback_deduction',
                        'early_refund_on_first_scan'):
        assert action_name in dsl_text, action_name
    text = (REPO_ROOT / 'meta' / 'services' /
            'omni_after_sale_service.py').read_text(encoding='utf-8')
    for pattern in (r'\bINSERT\s+INTO\s+inventory_',
                    r'\bUPDATE\s+inventory_',
                    r'\bDELETE\s+FROM\s+inventory_',
                    r'\bUPDATE\s+sales_orders\b'):
        assert re.search(pattern, text, re.IGNORECASE) is None, pattern
    chargeback = re.search(
        r'\n    def _evaluate_chargeback\(.*?(?=\n    def |\Z)', text,
        re.DOTALL)
    assert chargeback, '_evaluate_chargeback'
    cb_body = chargeback.group(0)
    for token in ('AFTER_SALE_CHARGEBACK_NO_EVIDENCE', "'pending'",
                  'approvals', 'chargeback_deduction'):
        assert token in cb_body, token
    early = re.search(
        r'\n    def early_refund_on_first_scan\(.*?(?=\n    def |\Z)', text,
        re.DOTALL)
    assert early, 'early_refund_on_first_scan'
    early_body = early.group(0)
    for token in ('APPROVAL_REQUIRED', 'AFTER_SALE_EARLY_REFUND_BLOCKED',
                  'self.refund_port is None'):
        assert token in early_body, token
    # C4-T3: 平台售后桥透传 warranty_status（无数据 none）走统一 after_sale
    bridge_text = (REPO_ROOT / 'meta' / 'services' /
                   'channel_after_sale_bridge.py').read_text(encoding='utf-8')
    assert "'warranty_status'" in bridge_text and "'none'" in bridge_text
    for key in ('is_quality_issue', 'buyer_tier', 'return_rate',
                'return_count_90d', 'disposition_suggested'):
        assert "'%s'" % key in bridge_text, key
    shell_text = (REPO_ROOT / 'meta' / 'services' /
                  'channel_exception_service.py').read_text(encoding='utf-8')
    for token in ('def agent_intake(', 'request_compensation',
                  'def case_360(', 'OmniOrderFlowService',
                  'OmniReadModelService'):
        assert token in shell_text, token


def test_t5_case360_readonly_and_compensation_budget_approval():
    """O-C4-T5: case 360 只读聚合 + 补偿预算复用审批阈值（不建表）。"""
    rm_text = (REPO_ROOT / 'meta' / 'services' /
               'omni_read_model_service.py').read_text(encoding='utf-8')
    assert 'def case_360(' in rm_text
    case_match = re.search(
        r'\n    def case_360\(.*?(?=\n    def |\Z)', rm_text, re.DOTALL)
    assert case_match, 'case_360'
    case_body = case_match.group(0)
    for table in ('sales_orders', 'cases', 'channel_order_exts',
                  'sales_order_lines'):
        assert table in case_body or table in rm_text, table
    for pattern in (r'\bINSERT\s+INTO\b', r'\bUPDATE\b',
                    r'\bDELETE\s+FROM\b'):
        assert re.search(pattern, case_body, re.IGNORECASE) is None, pattern
    assert 'allowed_shop_ids' in case_body
    flow_text = (REPO_ROOT / 'meta' / 'services' /
                 'omni_order_flow_service.py').read_text(encoding='utf-8')
    comp_match = re.search(
        r'\n    def request_compensation\(.*?(?=\n    def |\Z)', flow_text,
        re.DOTALL)
    assert comp_match, 'request_compensation'
    comp_body = comp_match.group(0)
    for token in ('approvals', 'write_audit', 'BUDGET_AMOUNT_EXCEEDED',
                  'BUDGET_COUNT_EXCEEDED', 'BUYER_RISK_FORCED_APPROVAL',
                  'reship_flow', 'refund_credit_entry'):
        assert token in flow_text, token
    for pattern in (r'\bINSERT\s+INTO\s+inventory_',
                    r'\bUPDATE\s+inventory_',
                    r'\bDELETE\s+FROM\s+inventory_',
                    r'UPDATE\s+sales_orders\s+SET\s+(net_amount|gross_amount|'
                    r'unit_price)'):
        assert re.search(pattern, flow_text, re.IGNORECASE) is None, pattern
    assert 'DEFAULT_COMPENSATION_THRESHOLD' in flow_text
    assert 'approval_threshold_params' in flow_text
    assert "'delegated'" in comp_body or 'delegated' in comp_body


def test_g_gen_9_routing_dry_run_zero_side_effect_and_force_rejected():
    """G-GEN-9: dry_run/preview 零副作用；force_location_id 越权/硬过滤失败拒绝。"""
    route_text = (REPO_ROOT / 'meta' / 'services' /
                  'omni_routing_service.py').read_text(encoding='utf-8')
    run_match = re.search(
        r'\n    def _run\(.*?(?=\n    def |\Z)', route_text, re.DOTALL)
    assert run_match, '_run'
    run_body = run_match.group(0)
    for token in ("options.get('dry_run')", "options.get('preview')",
                  'effective_commit = bool(commit and not simulate)',
                  "options.get('force_location_id')",
                  'ROUTE_FORCE_LOCATION_INFEASIBLE',
                  'OMNI_DATA_SCOPE_DENIED', 'decision_cost_gap',
                  'excluded_best', 'policy_reason'):
        assert token in run_body, token
    assert 'if effective_commit:' in run_body
    assert run_body.index('ROUTE_FORCE_LOCATION_INFEASIBLE') \
        < run_body.index('_log_decision(')
    assert run_body.index('if effective_commit:') \
        < run_body.index('_log_decision(')
    assert run_body.index('if effective_commit:') \
        < run_body.index('_write_line_decision(')
    decide_match = re.search(
        r'\n    def decide\(.*?(?=\n    def |\Z)', route_text, re.DOTALL)
    assert decide_match, 'decide'
    assert 'options' in decide_match.group(0)
    read_model = (REPO_ROOT / 'meta' / 'services' /
                  'omni_read_model_service.py').read_text(encoding='utf-8')
    kpi_match = re.search(
        r'\n    def routing_decision_kpi\(.*?(?=\n    def |\Z)',
        read_model, re.DOTALL)
    assert kpi_match, 'routing_decision_kpi'
    attr_match = re.search(
        r'\n    def routing_decision_attributions\(.*?(?=\n    def |\Z)',
        read_model, re.DOTALL)
    assert attr_match, 'routing_decision_attributions'
    for pattern in (r'\bINSERT\s+INTO\b', r'\bUPDATE\b',
                    r'\bDELETE\s+FROM\b'):
        assert re.search(pattern, attr_match.group(0),
                         re.IGNORECASE) is None, pattern
    api_text = (REPO_ROOT / 'meta' / 'api' / 'omni_api.py').read_text(
        encoding='utf-8')
    api_match = re.search(
        r'\ndef _routing_impl\(.*?(?=\ndef |\n@|\n# ---|\Z)',
        api_text, re.DOTALL)
    assert api_match, '_routing_impl'
    api_body = api_match.group(0)
    for token in ('force_location_id', '_ensure_location_scope',
                  'dry_run', 'allowed_location_ids'):
        assert token in api_body, token


def test_g_gen_o4_orders_do_not_store_member_detail():
    """O4-T6 架构守卫：订单域不写会员明细（积分/等级/身份只归会员域）。"""
    member_tables = ('member_accounts', 'member_identities',
                     'member_growth_ledgers', 'member_tiers',
                     'member_consents', 'member_merge_logs')
    write_re = re.compile(
        r'(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+(%s)\b'
        % '|'.join(member_tables), re.IGNORECASE)
    orm_write_re = re.compile(
        r'\.(insert|update|delete|execute)\(\s*[\'"](%s)[\'"]'
        % '|'.join(member_tables), re.IGNORECASE)
    order_files = sorted(
        p for p in (REPO_ROOT / 'meta' / 'services').glob('*.py')
        if p.name.startswith(('omni_', 'channel_'))
        and not p.name.startswith('omni_member'))
    assert order_files
    for path in order_files:
        text = path.read_text(encoding='utf-8')
        assert write_re.search(text) is None, path.name
        assert orm_write_re.search(text) is None, path.name
    # 订单扩展迁移不得给订单/交易表加会员明细列
    for path in sorted((REPO_ROOT / 'meta' / 'migrations').glob(
            'v58[0-9]__omni_*.py')):
        text = path.read_text(encoding='utf-8')
        assert re.search(
            r'ALTER\s+TABLE\s+(sales_orders|retail_transactions|'
            r'sales_order_lines)\s+ADD\s+COLUMN\s+\w*(member|points|tier|growth)',
            text, re.IGNORECASE) is None, path.name


def test_g_gen_o4_member_does_not_reuse_customer_accounts():
    """O4-T6 架构守卫：会员域不复用 customer_accounts（独立 member_* + parties）。"""
    member_files = sorted(
        p for p in (REPO_ROOT / 'meta' / 'services').glob('member_*.py'))
    assert member_files
    for path in member_files:
        text = path.read_text(encoding='utf-8')
        assert 'customer_accounts' not in text, path.name
    v593_text = (REPO_ROOT / 'meta' / 'migrations' /
                 'v593__omni_member_metadata.py').read_text(encoding='utf-8')
    assert 'customer_accounts' not in v593_text
    assert 'CREATE TABLE IF NOT EXISTS member_accounts' in v593_text
    assert 'party_id' in v593_text
    api_text = (REPO_ROOT / 'meta' / 'api' / 'member_api.py').read_text(
        encoding='utf-8')
    assert 'customer_accounts' not in api_text


def test_m1_guard_member_accounts_has_no_attribution_cache_columns():
    """M1 守卫: 归属唯一真源为 member_attributions，member_accounts 禁缓存列。"""
    forbidden = ('current_shop_id', 'current_staff_ref', 'attribution_status')
    account_yaml = yaml.safe_load(
        (REPO_ROOT / 'meta' / 'schemas' / 'member_account.yaml').read_text(
            encoding='utf-8'))
    field_ids = {str(item.get('id')) for item in account_yaml.get('fields') or []}
    assert not (field_ids & set(forbidden))
    schema_text = (REPO_ROOT / 'meta' / 'schemas' /
                   'generated_schema.sql').read_text(encoding='utf-8')
    statements = schema_text.split(';')
    account_ddl = next(
        (statement for statement in statements if re.search(
            r'CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+member_accounts\b',
            statement, re.IGNORECASE)), None)
    assert account_ddl, 'generated_schema.sql 缺少 member_accounts DDL'
    for column in forbidden:
        assert re.search(r'\b%s\b' % column, account_ddl,
                         re.IGNORECASE) is None, column
    for path in sorted((REPO_ROOT / 'meta' / 'migrations').glob('v5*.py')):
        text = path.read_text(encoding='utf-8')
        for column in forbidden:
            pattern = (r'ALTER\s+TABLE\s+member_accounts\s+ADD\s+COLUMN\s+'
                       r'["\']?%s\b' % column)
            assert re.search(pattern, text, re.IGNORECASE) is None, \
                (path.name, column)


def test_m1_guard_member_domain_never_references_customer_accounts():
    """M1 守卫: 会员域（服务/API/迁移/元数据）不引用 customer_accounts。"""
    paths = []
    paths.extend(sorted(
        (REPO_ROOT / 'meta' / 'services').glob('member_*.py')))
    paths.extend(sorted((REPO_ROOT / 'meta' / 'api').glob('member*.py')))
    paths.append(REPO_ROOT / 'meta' / 'migrations' /
                 'v593__omni_member_metadata.py')
    paths.append(REPO_ROOT / 'meta' / 'migrations' /
                 'v595__omni_member_attribution.py')
    paths.extend(sorted(
        (REPO_ROOT / 'meta' / 'schemas').glob('member_*.yaml')))
    assert paths
    for path in paths:
        assert path.exists(), path
        text = path.read_text(encoding='utf-8')
        assert 'customer_accounts' not in text, path.name


def test_m1_guard_retail_order_domain_never_reads_member_attributions():
    """M1 守卫: 零售/订单域不 JOIN/读取 member_attributions，只经归属服务。"""
    services = REPO_ROOT / 'meta' / 'services'
    api = REPO_ROOT / 'meta' / 'api'
    targets = [
        path for path in sorted(services.glob('*.py'))
        if path.name.startswith(
            ('retail_', 'omni_order', 'channel_', 'sales_order', 'order_'))
    ]
    targets.extend(
        path for path in sorted(api.glob('*.py'))
        if path.name.startswith(
            ('retail', 'omni_', 'channel_', 'sales_order', 'ecommerce')))
    assert targets
    for path in targets:
        text = path.read_text(encoding='utf-8')
        assert 'member_attributions' not in text, path.name
    retail_text = (services / 'retail_transaction_service.py').read_text(
        encoding='utf-8')
    assert 'MemberAttributionService' in retail_text


def test_m1_guard_member_attributions_append_only_triggers():
    """M1 守卫: member_attributions 存在 append-only BEFORE UPDATE/DELETE 触发器。"""
    from meta.migrations import v595__omni_member_attribution as v595
    conn = _p2_mem_conn()
    try:
        for sql in list(v595.TABLE_SQLS) + list(v595.INDEX_SQLS):
            conn.execute(sql)
        assert len(v595.APPEND_ONLY_TRIGGERS) == 2
        for _, sql in v595.APPEND_ONLY_TRIGGERS:
            conn.execute(sql)
        conn.execute(
            "INSERT INTO member_attributions (member_id, action, shop_id, "
            "channel, source_doc_type, biz_key, occurred_at, created_at) "
            "VALUES (1, 'bind', 7, 'pos', 'manual', 'k1', "
            "'2026-12-16 00:00:00', '2026-12-16 00:00:00')")
        for statement in (
                "UPDATE member_attributions SET reason = 'x' WHERE biz_key = 'k1'",
                "DELETE FROM member_attributions WHERE biz_key = 'k1'"):
            raised = None
            try:
                conn.execute(statement)
            except Exception as exc:  # noqa: BLE001 - PG 为 RaiseException，SQLite 为 IntegrityError
                raised = exc
            assert raised is not None
            assert 'append-only' in str(raised)
    finally:
        conn.close()
    v595_text = (REPO_ROOT / 'meta' / 'migrations' /
                 'v595__omni_member_attribution.py').read_text(encoding='utf-8')
    assert 'BEFORE UPDATE ON member_attributions' in v595_text
    assert 'BEFORE DELETE ON member_attributions' in v595_text
    assert 'member_attributions is append-only' in v595_text

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
