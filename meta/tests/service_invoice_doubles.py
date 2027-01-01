# -*- coding: utf-8 -*-
"""P2-c 测试夹具：最小参考数据 + 已终算工单（非 test_ 文件，允许写库）。

平台基线种子只带类型 / 编号序列，不带币种、组织、往来单位、计量单位、税码，
而 `customer_invoices` 对这四张表都有外键，故测试需自带最小参考行。
写入后按业务键回查 id（写队列分散在多连接，不可依赖 last_insert_rowid）。
"""
NOW = '2026-12-12 09:00:00'


def _insert(ds, sql, params, table, key_column, key_value):
    ds.execute(sql, params)
    rows = ds.query('SELECT id FROM %s WHERE %s = ?' % (table, key_column),
                    [key_value])
    if not rows:
        raise RuntimeError('%s 夹具写入未生效（%s=%s）'
                           % (table, key_column, key_value))
    return int(rows[0]['id'])


def seed_reference(ds, suffix='1'):
    """币种 / 组织 / 往来单位 / 计量单位 / 税码，返回可直接用于开票的 id。"""
    currency_id = _insert(
        ds, 'INSERT INTO currencies (code, name, decimal_places, status, '
            'tenant_id, created_at) VALUES (?, ?, ?, ?, ?, ?)',
        ['CNY', '人民币', 2, 'active', 1, NOW], 'currencies', 'code', 'CNY')
    org_id = _insert(
        ds, 'INSERT INTO orgs (name, code, org_type, status, tenant_id, '
            'created_at) VALUES (?, ?, ?, ?, ?, ?)',
        ['服务事业部', 'SVC-ORG-' + suffix, 'company', 'active', 1, NOW],
        'orgs', 'code', 'SVC-ORG-' + suffix)
    party_id = _insert(
        ds, 'INSERT INTO parties (code, name, party_type, status, tenant_id) '
            'VALUES (?, ?, ?, ?, ?)',
        ['C-P2C-' + suffix, '服务客户', 'organization', 'active', 1],
        'parties', 'code', 'C-P2C-' + suffix)
    uom_group_id = _insert(
        ds, 'INSERT INTO uom_groups (code, name, tenant_id) VALUES (?, ?, ?)',
        ['SVC-GRP-' + suffix, '服务计量组', 1], 'uom_groups', 'code',
        'SVC-GRP-' + suffix)
    uom_id = _insert(
        ds, 'INSERT INTO uoms (code, name, uom_group_id, decimal_places, '
            'status, tenant_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
        ['H', '小时', uom_group_id, 2, 'active', 1, NOW], 'uoms', 'code', 'H')
    tax_code_id = _insert(
        ds, 'INSERT INTO tax_codes (code, name, tax_type, direction, '
            'tax_treatment, rounding, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?)',
        ['VAT13', '增值税13%', 'vat', 'sales', 'standard', 'round', 1],
        'tax_codes', 'code', 'VAT13')
    # 工单挂的是 customer_accounts（不是 parties），发票头挂 parties
    account_id = _insert(
        ds, 'INSERT INTO customer_accounts (relation_id, name, tenant_id, '
            'created_at) VALUES (?, ?, ?, ?)',
        [party_id, '服务客户账户-' + suffix, 1, NOW],
        'customer_accounts', 'name', '服务客户账户-' + suffix)
    for code, name, category in (
            ('INV_SERVICE', '服务行', 'service'),
            ('FRT', '运费行', 'freight')):
        existing = ds.query(
            'SELECT id FROM type_definitions WHERE scope_bo=? AND level=? '
            'AND code=?', ['customer_invoice', 'line', code])
        if not existing:
            ds.execute(
                'INSERT INTO type_definitions (code, name, scope_bo, level, '
                'line_category, delivery_relevant, status, created_at, '
                'tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [code, name, 'customer_invoice', 'line', category, 0,
                 'active', NOW, 1])
    return {
        'currency_id': currency_id, 'org_id': org_id, 'party_id': party_id,
        'customer_account_id': account_id,
        'uom_id': uom_id, 'tax_code_id': tax_code_id,
    }


def work_order(ds, *, work_order_no='WO-SVC-001', customer_account_id=None,
               project_id=None, cost_finalized_at=NOW, order_type='service'):
    """最小服务工单行（终算时间决定能否开票）。"""
    return _insert(
        ds, 'INSERT INTO work_orders (work_order_no, order_type, status, '
            'execution_mode, customer_account_id, project_id, '
            'cost_finalized_at, tenant_id, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [work_order_no, order_type, 'Closed', 'internal',
         customer_account_id, project_id, cost_finalized_at, 1, NOW, NOW],
        'work_orders', 'work_order_no', work_order_no)


def cost_snapshot(ds, work_order_id, *, material=0.0, labor=0.0,
                  outsourced=0.0, overhead=0.0, covered_labor=0.0,
                  covered_parts=0.0, billable=None, finalized_at=NOW,
                  source_hash='p2c-seed'):
    """终算快照：billable 缺省按「合计 − 覆盖」推导，显式给值用于对账用例。"""
    material, labor = float(material), float(labor)
    outsourced, overhead = float(outsourced), float(overhead)
    covered_labor, covered_parts = float(covered_labor), float(covered_parts)
    total = round(material + labor + outsourced + overhead, 4)
    covered = round(covered_labor + covered_parts, 4)
    if billable is None:
        billable = round(total - covered, 4)
    return _insert(
        ds, 'INSERT INTO work_order_cost_snapshot (work_order_id, '
            'material_actual_amount, labor_actual_amount, '
            'outsourced_actual_amount, overhead_actual_amount, '
            'total_actual_amount, covered_labor_amount, covered_parts_amount, '
            'covered_actual_amount, billable_actual_amount, source_hash, '
            'finalized_at, finalized_by, tenant_id, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [work_order_id, material, labor, outsourced, overhead, total,
         covered_labor, covered_parts, covered, float(billable),
         source_hash, finalized_at, 'tester', 1, finalized_at],
        'work_order_cost_snapshot', 'source_hash', source_hash)


SERVICE_INVOICE_TABLES = [
    'currencies', 'customer_accounts', 'customer_invoice_lines',
    'customer_invoices', 'deliveries', 'delivery_lines',
    'freight_order_lines', 'freight_orders', 'items', 'number_sequences',
    'orgs', 'parties', 'party_relations', 'tax_codes', 'type_definitions',
    'uom_groups', 'uoms', 'work_order_cost_snapshot', 'work_orders',
    'permissions', 'permission_sets', 'permission_set_permissions',
    'menus', 'menu_permissions',
]

def new_compat_env(tmp_path, filename='service_invoice.db'):
    """构建最小兼容连接夹具（SQLite / PG 双后端），只建所需表子集。"""
    from types import SimpleNamespace

    from meta.core import db_backends as _db
    from meta.core.doc_flow_rule_store import RULE_TABLE_DDL
    from meta.tests.shared import schema_subset
    from meta.tests.shared.db_schema import create_audit_logs
    from meta.tests.test_db_support import CompatSchemaDS, new_compat_conn

    conn = new_compat_conn(filename, tmp_path=tmp_path)
    schema_subset.create_tables(conn, SERVICE_INVOICE_TABLES)
    conn.execute('ALTER TABLE permissions ADD COLUMN action TEXT')
    create_audit_logs(conn)
    if _db.resolve_test_backend() == _db.BACKEND_PG:
        conn.execute(
            'ALTER TABLE audit_logs ALTER COLUMN object_id TYPE TEXT')
    conn.execute(RULE_TABLE_DDL)
    _seed_platform_reference(conn)
    _seed_permissions(conn)
    conn.commit()
    return SimpleNamespace(conn=conn, ds=CompatSchemaDS(conn))


def _seed_permissions(conn):
    """补齐 v525/v532 动作权限码（迁移基线已应用口径）。"""
    for code, name, action in (
            ('freight_order:create_from_delivery', '运费单生成', 'create_from_delivery'),
            ('freight_order:rate', '运费单计费', 'rate'),
            ('freight_order:match_invoice', '运费单发票匹配', 'match_invoice'),
            ('freight_order:invoice', '运费单开票', 'invoice'),
            ('freight_order:close', '运费单关闭', 'close'),
            ('work_order:invoice_service', '工单服务开票', 'invoice_service'),
            ('work_order:create_completion_receipt', '工单完工收货',
             'create_completion_receipt')):
        row = conn.execute(
            'SELECT 1 FROM permissions WHERE code=?', [code]).fetchone()
        if row:
            continue
        conn.execute(
            'INSERT INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)', [code, name, code.split(':')[0], action])


def _seed_platform_reference(conn):
    """补齐最小取号基线：编号序列 SINV/FRT + 发票类型与序列绑定。"""
    def ensure_sequence(code, name, pattern, date_field):
        row = conn.execute(
            'SELECT id FROM number_sequences WHERE code=? AND tenant_id=1',
            [code]).fetchone()
        if row:
            return int(row[0])
        conn.execute(
            'INSERT INTO number_sequences (code, name, pattern, scope_fields, '
            'date_field, start_value, on_exhaust, preview, status, '
            'description, created_at, tenant_id) '
            "VALUES (?, ?, ?, NULL, ?, 1, 'error', NULL, 'active', ?, ?, 1)",
            [code, name, pattern, date_field, name, NOW])
        row = conn.execute(
            'SELECT id FROM number_sequences WHERE code=? AND tenant_id=1',
            [code]).fetchone()
        return int(row[0])

    sinv_seq = ensure_sequence(
        'SINV', '销售发票编号', 'SINV-{DATE:yyyymm}-{SEQ:5}', 'invoice_date')
    ensure_sequence(
        'FRT', '运费结算单编号', 'FRT-{DATE:yyyymmdd}-{SEQ:6}',
        'freight_date')

    def ensure_type(code, level, name, *, line_category=None,
                    delivery_relevant=0, is_default=0):
        row = conn.execute(
            'SELECT id FROM type_definitions WHERE scope_bo=? AND level=? '
            'AND code=?', ['customer_invoice', level, code]).fetchone()
        if row:
            return int(row[0])
        if level == 'header':
            conn.execute(
                'INSERT INTO type_definitions (tenant_id, code, name, '
                'scope_bo, level, document_role, direction, document_category, '
                'is_default, status, created_at) '
                'VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [code, name, 'customer_invoice', level, 'invoice', 1,
                 'invoice', is_default, 'active', NOW])
        else:
            conn.execute(
                'INSERT INTO type_definitions (tenant_id, code, name, '
                'scope_bo, level, line_category, delivery_relevant, status, '
                'created_at) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)',
                [code, name, 'customer_invoice', level, line_category,
                 delivery_relevant, 'active', NOW])
        row = conn.execute(
            'SELECT id FROM type_definitions WHERE scope_bo=? AND level=? '
            'AND code=?', ['customer_invoice', level, code]).fetchone()
        return int(row[0])

    sinv_id = ensure_type('SINV', 'header', '标准销售发票', is_default=1)
    item_id = ensure_type('INV_ITEM', 'line', '物料行',
                          line_category='material', delivery_relevant=1)
    ensure_type('INV_SERVICE', 'line', '服务行',
                line_category='service')
    ensure_type('FRT', 'line', '运费行', line_category='freight')
    conn.execute(
        'UPDATE type_definitions SET number_sequence_id=?, default_type_id=? '
        'WHERE id=?', [sinv_seq, item_id, sinv_id])