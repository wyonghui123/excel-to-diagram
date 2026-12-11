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