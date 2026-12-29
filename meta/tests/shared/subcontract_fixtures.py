# -*- coding: utf-8 -*-
"""工序委外事务层测试夹具（spec v1.3 §17）。

口径:
  ① 结构用真实 DDL 子集（`schema_subset` 取自 generated_schema.sql），
     `inventory_transaction_types` 来自 v201 迁移常量 + v397/v402 新类型。
  ② 种子 DML 集中在本模块：测试正文禁止出现 INSERT/UPDATE/DELETE 原始 SQL。
  ③ 默认场景：本厂仓 101 持有组件 100 件；供应商现场 102 为 supplier_site。
"""

import sqlite3

from meta.migrations.v201__inventory_foundation import (
    TABLES as V201_TABLES, TRANSACTION_TYPES as BASE_TYPES)
from meta.migrations.v397__subcontract_transaction_types import (
    TRANSACTION_TYPES as SUBCONTRACT_TYPES)
from meta.migrations.v402__subcontract_custody_adjustment_types import (
    TRANSACTION_TYPES as CUSTODY_ADJUST_TYPES)
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables

TABLES = (
    'orgs', 'locations', 'items', 'uoms', 'batches', 'parties',
    'party_relations', 'vendor_accounts', 'purchase_orders',
    'purchase_order_lines', 'type_definitions', 'work_orders',
    'work_order_operations', 'work_order_components', 'inventory_issues',
    'work_definition_operations',
    'inventory_issue_lines', 'deliveries', 'delivery_lines',
    'inventory_transactions', 'inventory_balances', 'number_sequences',
    'control_parameter_defs', 'control_parameter_values', 'tasks',
    'vendor_invoices', 'vendor_invoice_lines',
    'rate_tables', 'rate_types', 'rate_records', 'vendor_sites',
    'inspections', 'inspection_lines', 'inspection_plans',
    'inspection_plan_lines', 'inspection_characteristics',
    'serial_numbers',
)

ORG_ID = 1
PLANT_LOCATION_ID = 101
SUPPLIER_LOCATION_ID = 102
COMPONENT_ITEM_ID = 201
SERVICE_ITEM_ID = 202
SUPPLIER_ID = 9001
WORK_ORDER_ID = 301
DEFINITION_ID = 302
OPERATION_ID = 401
DEFINITION_OP_ID = 402
COMPONENT_ID = 501
PO_ID = 601
PO_LINE_ID = 602
LINE_TYPE_ID = 701
DELIVERY_TYPE_ID = 702
RELATION_ID = 801
VENDOR_ACCOUNT_ID = 802
UOM_ID = 1
BATCH_ID = 901
BATCH_ID_2 = 902
INSPECTION_PLAN_ID = 1001
CHARACTERISTIC_ID = 1101


def _insert(conn, table, **values):
    columns = ', '.join(values)
    marks = ', '.join('?' * len(values))
    conn.execute('INSERT INTO %s (%s) VALUES (%s)' % (table, columns, marks),
                 list(values.values()))


def _create_transaction_types(conn):
    ddl = dict(V201_TABLES)['inventory_transaction_types']
    conn.execute(ddl)
    for row in BASE_TYPES + SUBCONTRACT_TYPES + CUSTODY_ADJUST_TYPES:
        _insert(conn, 'inventory_transaction_types',
                code=row[0], name=row[1], category=row[2], direction=row[3],
                affects_on_hand=row[4], sort_order=row[5], description=row[6])


def _seed_master(conn, subcontract_fee, supplier_location_type='supplier_site',
                 seed_po_line=True, inspection_required_items=(),
                 component_qty_required=20, snapshot_source=False,
                 component_issue_unit_cost=None):
    required = set(inspection_required_items or ())
    _insert(conn, 'orgs', id=ORG_ID, code='ORG1', name='工厂',
            status='active', default_inventory_location_id=PLANT_LOCATION_ID,
            tenant_id=1)
    _insert(conn, 'uoms', id=UOM_ID, code='PCS', name='个', uom_group_id=1,
            status='active')
    _insert(conn, 'locations', id=PLANT_LOCATION_ID, code='WH1',
            name='原料仓', location_type='warehouse', org_id=ORG_ID,
            status='active', tenant_id=1)
    _insert(conn, 'locations', id=SUPPLIER_LOCATION_ID, code='SUP1',
            name='供应商现场', location_type=supplier_location_type,
            org_id=ORG_ID, party_id=SUPPLIER_ID, status='active', tenant_id=1)
    _insert(conn, 'items', id=COMPONENT_ITEM_ID, code='C001', name='组件A',
            item_group_id=1, base_uom=UOM_ID, item_type='goods',
            inspection_required=1 if COMPONENT_ITEM_ID in required else 0,
            status='active', tenant_id=1)
    _insert(conn, 'items', id=SERVICE_ITEM_ID, code='S001', name='委外加工费',
            item_group_id=2, base_uom=UOM_ID, item_type='service',
            inspection_required=1 if SERVICE_ITEM_ID in required else 0,
            status='active', tenant_id=1)
    _insert(conn, 'parties', id=SUPPLIER_ID, code='V001', name='供应商A',
            status='active', tenant_id=1)
    _insert(conn, 'party_relations', id=RELATION_ID, party1_id=ORG_ID,
            party2_id=SUPPLIER_ID, role='vendor', internal_mark='external',
            status='active', tenant_id=1)
    _insert(conn, 'vendor_accounts', id=VENDOR_ACCOUNT_ID,
            relation_id=RELATION_ID, name='供应商A账户',
            default_outsourcing_location_id=SUPPLIER_LOCATION_ID, tenant_id=1)
    # [SASS B3] 默认地点须在 vendor_sites 有 active 绑定（D-SS-3）
    _insert(conn, 'vendor_sites', party_relation_id=RELATION_ID,
            location_id=SUPPLIER_LOCATION_ID, site_type='warehouse',
            valid_from='2026-01-01', status='active', tenant_id=1)
    _insert(conn, 'type_definitions', id=LINE_TYPE_ID, code='SC_OS',
            name='委外加工', scope_bo='purchase_order', level='line',
            line_category='subcontract', status='active')
    # SS29：委外收货头必须能解析到 delivery header 类型，容差参数才可按单据类型生效
    _insert(conn, 'type_definitions', id=DELIVERY_TYPE_ID,
            code='subcontract_receipt', name='委外收货单',
            scope_bo='delivery', level='header', status='active')
    _insert(conn, 'work_orders', id=WORK_ORDER_ID, work_order_no='WO-1',
            planned_qty=10, status='In Progress', source_demand_type='manual',
            tenant_id=1)
    operation_kwargs = dict(work_order_id=WORK_ORDER_ID, seq=10,
                            operation_name='委外加工', status='running',
                            tenant_id=1)
    if snapshot_source:
        # GAP-01 场景：源工序已标记委外，工单工序尚未快照
        _insert(conn, 'work_definition_operations', id=DEFINITION_OP_ID,
                definition_id=DEFINITION_ID, seq=10, operation_name='委外加工',
                is_outside_processing=1,
                default_subcontractor_party_id=SUPPLIER_ID, tenant_id=1)
        operation_kwargs.update(
            work_definition_operation_id=DEFINITION_OP_ID,
            is_outside_processing=0, planned_subcontractor_party_id=None)
    else:
        operation_kwargs.update(is_outside_processing=1,
                                planned_subcontractor_party_id=SUPPLIER_ID)
    _insert(conn, 'work_order_operations', id=OPERATION_ID, **operation_kwargs)
    component_values = dict(
        id=COMPONENT_ID, work_order_id=WORK_ORDER_ID,
        component_item_id=COMPONENT_ITEM_ID, qty_per=2,
        qty_required=component_qty_required, qty_issued=0, qty_returned=0,
        qty_consumed=0, operation_seq=10, optional_flag=0, tenant_id=1)
    if component_issue_unit_cost is not None:
        component_values['issue_unit_cost'] = component_issue_unit_cost
    _insert(conn, 'work_order_components', **component_values)
    _insert(conn, 'purchase_orders', id=PO_ID, order_no='PO-1',
            order_date='2026-11-20', supplier_party_id=SUPPLIER_ID,
            org_id=ORG_ID, purchase_org_id=ORG_ID, currency_id=1,
            status='confirmed', tenant_id=1)
    if seed_po_line:
        _insert(conn, 'purchase_order_lines', id=PO_LINE_ID, order_id=PO_ID,
                line_no='10', line_type_id=LINE_TYPE_ID, qty=10,
                unit_price=subcontract_fee, item_id=SERVICE_ITEM_ID,
                uom_id=UOM_ID, work_order_operation_id=OPERATION_ID,
                subcontract_scope='operation', component_issue_required=0,
                status='open', tenant_id=1)


def _seed_sequences(conn):
    _insert(conn, 'number_sequences', code='INV', name='库存事务编号',
            pattern='INV{DATE:yyyymmdd}{SEQ:4}', date_field='transaction_date',
            start_value=1, on_exhaust='error', status='active', tenant_id=1)


def _seed_parameters(conn, over_issue_tolerance_pct='0',
                     receipt_tolerance_pct=None, inspection_mode=None):
    definitions = (
        ('inventory_posting_enabled', '库存过账开关', 'inventory', 'bool', '1'),
        ('inventory_allow_negative', '允许负库存', 'inventory', 'bool', '0'),
        ('asset.issue.over_issue_tolerance_pct', '超领容差%', 'tolerance',
         'decimal', over_issue_tolerance_pct),
        ('asset.issue.over_issue_approval_required', '超领需审批', 'tolerance',
         'bool', '0'),
        ('receipt_over_tolerance_percent', '收货超收容差%', 'procurement',
         'number', '0'),
        ('quality.inspection.no_plan_policy', '质检无计划策略', 'inventory',
         'enum', 'warn'),
        ('quality.inspection.mode', '检验触发模式', 'inventory',
         'enum', 'inherit'),
    )
    ids = {}
    for code, name, domain, value_type, default in definitions:
        cursor = conn.execute(
            'INSERT INTO control_parameter_defs '
            '(code, name, domain, value_type, default_value, status, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)',
            (code, name, domain, value_type, default, 'active', 1))
        ids[code] = cursor.lastrowid
    # 无计划策略：测试统一走 warn，避免 block 阻断建检
    _insert(conn, 'control_parameter_values',
            control_parameter_id=ids['quality.inspection.no_plan_policy'],
            org_id=ORG_ID, specificity_rank=10, value='warn',
            status='active', tenant_id=1)
    if receipt_tolerance_pct is not None:
        _insert(conn, 'control_parameter_values',
                control_parameter_id=ids['receipt_over_tolerance_percent'],
                org_id=ORG_ID, document_type_id=DELIVERY_TYPE_ID,
                specificity_rank=10, value=str(receipt_tolerance_pct),
                status='active', tenant_id=1)
    if inspection_mode is not None:
        _insert(conn, 'control_parameter_values',
                control_parameter_id=ids['quality.inspection.mode'],
                org_id=ORG_ID, specificity_rank=10, value=str(inspection_mode),
                status='active', tenant_id=1)


def _seed_balance(conn, qty):
    _insert(conn, 'inventory_balances', org_id=ORG_ID,
            location_id=PLANT_LOCATION_ID, item_id=COMPONENT_ITEM_ID,
            batch_id=0, stock_status='unrestricted',
            stock_segment_type='owned', project_id=0, project_task_id=0,
            sales_order_line_id=0, owner_party_id=0, custodian_party_id=0,
            qty_on_hand=qty, tenant_id=1)


def build(subcontract_fee='5', seed_stock=100.0, over_issue_tolerance_pct='0',
          supplier_location_type='supplier_site', seed_po_line=True,
          inspection_required_items=(), receipt_tolerance_pct=None,
          component_qty_required=20, snapshot_source=False,
          component_issue_unit_cost=None, inspection_mode=None):
    """返回 (conn, data_source)；调用方负责 conn.close()。"""
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn()
    create_tables(conn, TABLES)
    _create_transaction_types(conn)
    _seed_master(conn, subcontract_fee, supplier_location_type, seed_po_line,
                 inspection_required_items=inspection_required_items,
                 component_qty_required=component_qty_required,
                 snapshot_source=snapshot_source,
                 component_issue_unit_cost=component_issue_unit_cost)
    _seed_parameters(conn, over_issue_tolerance_pct, receipt_tolerance_pct,
                     inspection_mode)
    _seed_sequences(conn)
    conn.execute(
        'CREATE UNIQUE INDEX IF NOT EXISTS uq_inv_balance_segment '
        'ON inventory_balances(org_id, location_id, item_id, batch_id, '
        'stock_status, stock_segment_type, project_id, project_task_id, '
        'sales_order_line_id, owner_party_id, custodian_party_id)')
    _seed_balance(conn, seed_stock)
    conn.commit()
    return conn, MemDataSource(conn)


def seed_task(ds, task_id='TASK-1', status='approved'):
    """补料任务（超发放行用）。"""
    ds.insert('tasks', {
        'id': task_id, 'title': '超发补料', 'executor_type': 'user',
        'status': status, 'tenant_id': 1})
    return task_id


def seed_invoice_line(ds, receipt_line_id, invoice_no='VI-1',
                      status='draft', reversal_of_invoice_id=None,
                      direction=None):
    """发票行引用收货行（R-OS-17）。

    `status='cancelled'/'reversed'` 或红冲单（`reversal_of_invoice_id`
    非空）视为无效凭证，不再阻止冲销。
    """
    payload = {
        'invoice_no': invoice_no, 'document_type_id': 1,
        'invoice_date': '2026-11-20', 'supplier_account_id': VENDOR_ACCOUNT_ID,
        'supplier_party_id': SUPPLIER_ID, 'currency_id': 1,
        'org_id': ORG_ID, 'status': status, 'tenant_id': 1,
        'reversal_of_invoice_id': reversal_of_invoice_id}
    if direction is not None:
        payload['direction'] = direction
    invoice_id = ds.insert('vendor_invoices', payload)
    ds.insert('vendor_invoice_lines', {
        'invoice_id': invoice_id, 'line_no': 1,
        'receipt_line_id': receipt_line_id, 'item_id': SERVICE_ITEM_ID,
        'qty': 1, 'uom_id': UOM_ID, 'unit_price': 1, 'tenant_id': 1})
    return invoice_id


def seed_pricing(ds, valid_from=None, valid_to=None):
    """种入委外加工费率主数据（create_po_line 取价用）。"""
    ds.insert('rate_types', {
        'code': 'subcontract_processing_fee', 'name': '工序加工费',
        'rate_class': 'price', 'calc_type': 'fixed', 'rate_source': 'rate_record',
        'sign': '+', 'rounding': 'none', 'tenant_id': 1})
    ds.insert('rate_types', {
        'code': 'subcontract_rework_fee', 'name': '返工费',
        'rate_class': 'price', 'calc_type': 'fixed', 'rate_source': 'rate_record',
        'sign': '+', 'rounding': 'none', 'tenant_id': 1})
    table_id = ds.insert('rate_tables', {
        'code': 'RT-SUP', 'name': '供应商专属工资表', 'currency': 'CNY',
        'type': 'subcontract', 'party_id': SUPPLIER_ID, 'status': 'approved',
        'tenant_id': 1})
    good_id = ds.insert('rate_records', {
        'code': 'RR-GOOD', 'rate_table_id': table_id, 'key_schema_id': 1,
        'keys': '{"supplier_party_id": %d, "item_id": %d, "defect_type": "good"}'
                % (SUPPLIER_ID, SERVICE_ITEM_ID),
        'rate_type_id': 1, 'rate': 8.5, 'priority': 10, 'currency': 'CNY',
        'valid_from': valid_from, 'valid_to': valid_to,
        'status': 'active', 'tenant_id': 1})
    return {'table_id': table_id, 'good_id': good_id}


def seed_batch(ds, batch_id=BATCH_ID, item_id=COMPONENT_ITEM_ID, qty=20.0,
               quality_status='unrestricted'):
    """批次落点（G6 建检必需；无批次按免检处理）。

    同时给组件补一条该批次的厂内余额：收货回冲按收货行批次出账，
    否则供应商保管段按批次取余额会命中 0（R-OS-08）。
    """
    ds.insert('batches', {
        'id': batch_id, 'batch_no': 'B%s' % batch_id, 'item_id': item_id,
        'org_id': ORG_ID, 'qty': qty, 'qty_uom_id': UOM_ID,
        'status': 'closed', 'quality_status': quality_status,
        'source': 'purchase', 'tenant_id': 1})
    ds.insert('inventory_balances', {
        'org_id': ORG_ID, 'location_id': PLANT_LOCATION_ID,
        'item_id': COMPONENT_ITEM_ID, 'batch_id': batch_id,
        'stock_status': 'unrestricted', 'stock_segment_type': 'owned',
        'project_id': 0, 'project_task_id': 0, 'sales_order_line_id': 0,
        'owner_party_id': 0, 'custodian_party_id': 0,
        'qty_on_hand': 100.0, 'tenant_id': 1})
    return batch_id


def seed_inspection_plan(ds, plan_id=INSPECTION_PLAN_ID,
                         characteristic_id=CHARACTERISTIC_ID,
                         item_id=COMPONENT_ITEM_ID, lower=0, upper=100,
                         target='50'):
    """已批准收货检验计划 + 数值型检验项（complete 前需录 result_value）。"""
    ds.insert('inspection_characteristics', {
        'id': characteristic_id, 'code': 'CH%s' % characteristic_id,
        'name': '尺寸', 'data_type': 'numeric', 'target_value': str(target),
        'lower_limit': lower, 'upper_limit': upper, 'is_required': 1,
        'severity': 'major', 'status': 'active', 'tenant_id': 1})
    ds.insert('inspection_plans', {
        'id': plan_id, 'plan_no': 'IP%s' % plan_id, 'name': '收货检验',
        'inspection_type': 'receiving', 'org_id': ORG_ID, 'item_id': item_id,
        'priority': 100, 'version': 1, 'status': 'approved', 'tenant_id': 1})
    ds.insert('inspection_plan_lines', {
        'plan_id': plan_id, 'line_no': 10,
        'characteristic_id': characteristic_id, 'is_required': 1,
        'tenant_id': 1})
    return {'plan_id': plan_id, 'characteristic_id': characteristic_id}


def build_pricing(valid_from=None, valid_to=None):
    """取价专用：价目表主数据 + 供应商专属费率 + 缺陷价。"""
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn()
    create_tables(conn, TABLES)
    conn.commit()
    ds = MemDataSource(conn)
    return conn, ds, seed_pricing(ds, valid_from, valid_to)
