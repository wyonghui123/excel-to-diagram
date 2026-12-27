# -*- coding: utf-8 -*-
"""菜单分层归位（L0–L5 架构对齐）

单一事实源：菜单的顶层分组由业务对象(BO)所属架构层决定，而不是由历史
`system_menus` 声明里的 parent 决定。本模块被两处复用：

  1. `meta/migrations/v434__menu_structure_normalize.py` —— 一次性校正现有库
  2. `meta/scripts/init_menu_permissions.py` 的步骤 7.6.5 —— 每次启动收敛

规则：
  · 顶层只保留 GROUPS 声明的分组菜单（show_in_sidebar=1，parent_menu=''；当前 16 个）
  · 其余菜单一律 show_in_sidebar=0，parent_menu=<所属分组>
  · 历史聚合 hub（master-data / pricing-* / user-permission / system /
    warehouse-execution）在子菜单被上提后置为 is_active=0，避免第三层
  · 示例应用与指向不存在 BO 的僵尸菜单置为 is_active=0

注意：本模块只做 UPDATE/INSERT，不 commit，由调用方提交。
"""
from __future__ import annotations

import json
import re

#: 顶层分组（dashboard 命中工作台；销售/采购复用既有声明菜单 code）
GROUPS = (
    {'code': 'dashboard', 'name': '工作台', 'sort': 0,
     'icon': 'Home', 'color': '#3b82f6'},
    {'code': 'project-task-center', 'name': '项目与任务', 'sort': 10,
     'icon': 'Calendar', 'color': '#6366f1'},
    {'code': 'crm', 'name': '客户经营', 'sort': 15,
     'icon': 'Avatar', 'color': '#f43f5e'},
    {'code': 'sales', 'name': '销售履约', 'sort': 20,
     'icon': 'ShoppingCart', 'color': '#10b981'},
    # [retail R0 2026-12-14] 零售（门店与 POS）独立顶层分组：门店/班次/促销/交易/日结
    {'code': 'retail-operations', 'name': '零售运营', 'sort': 25,
     'icon': 'Shop', 'color': '#ec4899'},
    {'code': 'procurement', 'name': '采购履约', 'sort': 30,
     'icon': 'ShoppingBag', 'color': '#f59e0b'},
    {'code': 'inventory-transfer', 'name': '库存与调拨', 'sort': 40,
     'icon': 'Box', 'color': '#0ea5e9'},
    {'code': 'production-execution', 'name': '生产与作业执行', 'sort': 50,
     'icon': 'SetUp', 'color': '#8b5cf6'},
    {'code': 'party-master', 'name': '客商主数据', 'sort': 60,
     'icon': 'User', 'color': '#14b8a6'},
    # [v501 2026-12-11] HCM 域拆两个顶层分组：人事主体 vs 考勤假勤，
    #   与 BO 前缀、权限集（HR 专员 / 考勤专员）天然对齐
    {'code': 'hr-core', 'name': '人事管理', 'sort': 65,
     'icon': 'User', 'color': '#2563eb'},
    {'code': 'time-attendance', 'name': '考勤与假勤', 'sort': 66,
     'icon': 'Timer', 'color': '#8b5cf6'},
    {'code': 'material-bom', 'name': '物料与BOM', 'sort': 70,
     'icon': 'Goods', 'color': '#22c55e'},
    {'code': 'location-warehouse-unit', 'name': '位置与仓储单元', 'sort': 80,
     'icon': 'Location', 'color': '#06b6d4'},
    {'code': 'finance-resource-master', 'name': '财务与资源主数据', 'sort': 90,
     'icon': 'Coin', 'color': '#eab308'},
    {'code': 'pricing-center', 'name': '定价中心', 'sort': 100,
     'icon': 'PriceTag', 'color': '#ef4444'},
    {'code': 'quality-management', 'name': '质量管理', 'sort': 110,
     'icon': 'CircleCheck', 'color': '#f97316'},
    {'code': 'org-permission', 'name': '组织与权限', 'sort': 120,
     'icon': 'Lock', 'color': '#64748b'},
    {'code': 'platform-integration', 'name': '平台与集成', 'sort': 130,
     'icon': 'Setting', 'color': '#94a3b8'},
)
GROUP_CODES = frozenset(g['code'] for g in GROUPS)

#: BO 前缀 → 分组（有序；先命中先得）
_BO_RULES = (
    # [v501 2026-12-11] HCM 域规则必须排在 finance-resource-master 之前：
    #   后者把 employee|person_profile 归到 L4「财务与资源主数据」
    ('hr-core', (
        r'^(employee|employment|probation|position|job_|person_|dependent|'
        r'background_check|qualification_|occupational_health|mobility_|'
        r'repatriation_|recertification_|journey_task|external_worker|'
        r'external_work_order|gig_assignment|assignment|engagement|benefit_)',
    )),
    ('time-attendance', (r'^(attendance_|absence_|overtime_|comp_time)',)),
    ('crm', (r'^crm_',)),
    ('pricing-center', (
        r'^(rate_|calc_|pricing_)',
        r'^(factor_catalog|key_schema|lookup_sequence|exclusion_group|'
        r'usage_group|cumulative_usage|adjustment|external_rate_source)$',
    )),
    ('quality-management', (r'^(inspection|quality_)',)),
    ('inventory-transfer', (r'^(inventory_|stock_|transfer_|internal_transfer)',)),
    ('procurement', (
        r'^(purchase_|requisition|sourcing_|supplier_negotiation|'
        r'supplier_response|supplier_award|receipt|consignment|rebate_|'
        r'grir_|vendor_invoice|billing_plan|supplier_uninvoiced)',
    )),
    ('sales', (
        r'^(sales_|delivery|shipment|fulfillment_|demand_|allocation_|wave|'
        r'transport_|customer_invoice|customer_consignment)',
    )),
    # [retail R0 2026-12-14] 零售域：门店/班次/钱箱/促销/交易/退货/日结
    ('retail-operations', (
        r'^(store_|retail_|promotion|cash_drawer_)',
    )),
    ('production-execution', (
        r'^(work_order|work_plan|work_execution|production_|warehouse_task|'
        r'task_group|task_exception|task_kind_profile|asset_|equipment|device_)',
    )),
    ('project-task-center', (
        r'^(project|task_|time_entry|workflow|change_request|change_event|'
        r'change_subscription|approval|service_catalog_item|service_request|'
        r'service_event|sla_|case|message|notification|activity)',
    )),
    ('party-master', (
        r'^(party|contact|customer_account|customer_sales_org|customer_salesperson|'
        r'vendor_account|salesperson|territory|carrier|transport_mode)',
    )),
    ('material-bom', (
        r'^(item|product|version|pack_spec|uom|batch|serial|handling_unit|hu_|'
        r'document_hu|document_serial|measurement|measuring_point|'
        r'configuration|line_type|work_definition|process_instruction|'
        r'operation_resource_requirement)',
    )),
    ('location-warehouse-unit', (
        r'^(location|region|address|work_area|storage_condition|container_type)',
    )),
    ('finance-resource-master', (
        r'^(currency|tax_|payment_term|incoterm|employee|division|skill|shift|'
        r'calendar|resource|operation_resource|person_profile|reason_code|'
        r'lock_code|dangerous_goods)',
    )),
    ('org-permission', (
        r'^(org|user|permission|role|menu|data_permission|'
        r'group_data_permission|tenant)',
    )),
    ('platform-integration', (
        r'^(integration|automation_task|config_rule|rule_|service_module|'
        r'import_staging|attachment|annotation|print_|attribute_|domain|'
        r'sub_domain|business_object|enum_|type_definition|audit_log|'
        r'number_sequence|filter_variant|new_object|control_parameter|'
        r'collab_|document_type|relationship|hierarchies|scheduled_task|'
        r'ai_async_task|engineering_change)',
    )),
)

#: 无 BO 的自定义页 / 特殊菜单 → 分组
_MENU_OVERRIDES = {
    'task-management': 'project-task-center',
    'task-board': 'project-task-center',
    'platform-ops-jobs': 'platform-integration',
    'integration-connections': 'platform-integration',
    'integration-deliveries': 'platform-integration',
    'integration-collab-holds': 'platform-integration',
    'integration-imports': 'platform-integration',
    'rule-center': 'platform-integration',
    'business-config': 'platform-integration',
    # [v501 2026-12-11] 员工自助门户（custom_page，路由为前端静态 /self-service/*）
    'hr-self-service': 'hr-core',
    # [T7 2026-12-17] 客服工作台（cs_case_view 只读投影）归销售履约分组
    'cs_workbench': 'sales',
}

#: 历史聚合 hub：子菜单上提后自身置 is_active=0（避免三层）
HUB_CONTAINERS = frozenset((
    'master-data', 'pricing-price', 'pricing-calc', 'pricing-result',
    'user-permission', 'system', 'warehouse-execution',
))

#: 示例应用根菜单（is_active=0）
DEMO_APP_MENUS = frozenset(('app_hello_world', 'app_warehouse', 'app_tms'))

#: 指向不存在 BO 的僵尸菜单（is_active=0）
BAD_BO_MENUS = frozenset((
    'ai_async_task-list', 'greeting-list', 'outbound_order-list',
    'role-list', 'scheduled_task-list', 'stock_item-list',
    'task_execution-list', 'task_queue-list', 'warehouse-list', 'waybill-list',
    'arch-data',
))

DEFAULT_GROUP = 'platform-integration'


def _first_bo(primary_object_type, object_types):
    if primary_object_type:
        return primary_object_type
    if not object_types:
        return ''
    try:
        ids = json.loads(object_types)
    except (TypeError, ValueError):
        return ''
    for value in ids or ():
        if isinstance(value, str) and value:
            return value
    return ''


def group_for(menu_code, primary_object_type='', object_types=''):
    """返回菜单应挂的顶层分组 code（永不返回空）。"""
    if menu_code in _MENU_OVERRIDES:
        return _MENU_OVERRIDES[menu_code]
    bo_id = _first_bo(primary_object_type, object_types)
    if bo_id:
        for group_code, patterns in _BO_RULES:
            for pattern in patterns:
                if re.search(pattern, bo_id):
                    return group_code
    return DEFAULT_GROUP


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def ensure_groups(conn):
    """创建/校正 GROUPS 中的分组菜单。返回新建数量。"""
    cols = _columns(conn, 'menus')
    created = 0
    for group in GROUPS:
        row = conn.execute('SELECT 1 FROM menus WHERE menu_code=?',
                           (group['code'],)).fetchone()
        if row:
            conn.execute(
                "UPDATE menus SET show_in_sidebar=1, parent_menu='', is_active=1, "
                'menu_name=?, sort_order=? WHERE menu_code=?',
                (group['name'], group['sort'], group['code']))
            continue
        values = {
            'menu_code': group['code'],
            'menu_name': group['name'],
            'menu_path': '',
            'page_type': 'custom_page',
            'object_types': '[]',
            'primary_object_type': '',
            'parent_menu': '',
            'icon': group['icon'],
            'color': group['color'],
            'description': '架构分层分组',
            'sort_order': group['sort'],
            'is_active': 1,
            'show_in_sidebar': 1,
            'auto_generated': 0,
        }
        values = {k: v for k, v in values.items() if k in cols}
        conn.execute(
            'INSERT INTO menus (%s) VALUES (%s)'
            % (', '.join(values), ', '.join('?' * len(values))),
            tuple(values.values()))
        created += 1
    return created


def apply_layering(conn, dry_run=False):
    """把全部菜单归位到 GROUPS 分组。返回统计 dict。"""
    if not _columns(conn, 'menus'):
        return {'skipped': 'menus table missing'}

    stats = {'created_groups': 0, 'reparented': 0, 'deactivated': 0,
             'mapping': {}}
    if not dry_run:
        stats['created_groups'] = ensure_groups(conn)

    rows = conn.execute(
        'SELECT menu_code, page_type, primary_object_type, object_types, '
        'parent_menu, show_in_sidebar, is_active, auto_generated FROM menus'
    ).fetchall()

    for code, page_type, primary, object_types, parent, sb, active, auto in rows:
        if not active:
            continue
        if code in GROUP_CODES:
            stats['mapping'][code] = code
            continue
        if code in HUB_CONTAINERS or code in DEMO_APP_MENUS or code in BAD_BO_MENUS:
            stats['deactivated'] += 1
            if not dry_run:
                conn.execute('UPDATE menus SET is_active=0 WHERE menu_code=?',
                             (code,))
            continue
        target = group_for(code, primary, object_types)
        stats['mapping'][code] = target
        stats['reparented'] += 1
        if not dry_run:
            conn.execute(
                'UPDATE menus SET parent_menu=?, show_in_sidebar=0 '
                'WHERE menu_code=?', (target, code))
    return stats