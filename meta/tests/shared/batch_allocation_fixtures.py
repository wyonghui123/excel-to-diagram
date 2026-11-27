# -*- coding: utf-8 -*-
"""P3-3 选批接线测试夹具（共享）。

测试正文禁止裸 DML；启用批次跟踪、建最小策略表、制造「余额无批」场景
所需的写入全部集中在本模块。

覆盖: 波次补批（wave_allocation）/ 生产倒冲补批（production_reporting）
"""

import json

from meta.migrations import v199__routing_p5 as v199


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _ensure_column(conn, table, column, ddl):
    if column not in _columns(conn, table):
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, ddl))


def _ensure_policy_table(conn):
    for name, ddl in v199.TABLES:
        if name == 'batch_selection_policies':
            conn.execute(ddl)
    for table, _name, sql in v199.INDEXES:
        if table == 'batch_selection_policies':
            conn.execute(sql)


def enable_batch_allocation(conn, item_code_map):
    """为指定物料打开 batch_tracked 并建一条 item 级最小策略。

    :param item_code_map: {item_id: item_code}
    """
    _ensure_column(conn, 'items', 'batch_tracked', 'INTEGER DEFAULT 0')
    _ensure_policy_table(conn)
    for item_id, code in item_code_map.items():
        conn.execute(
            'UPDATE items SET batch_tracked = 1 WHERE id = ?', [item_id])
        conn.execute(
            'INSERT INTO batch_selection_policies '
            '(code, name, scope_type, scope_ref, rule_json, priority, status) '
            "VALUES (?, ?, 'item', ?, ?, 1, 'active')",
            ['P3-%s' % code, 'P3 自动选批', code,
             json.dumps({'version': 1})])
    conn.commit()


def make_balance_batchless(conn, location_id, batch_id):
    """把指定库位 / 批次的余额改为「无批」，触发余额缺批路径。"""
    conn.execute(
        'UPDATE inventory_balances SET batch_id = 0 '
        'WHERE location_id = ? AND batch_id = ?', [location_id, batch_id])
    conn.commit()


def add_supply_balance(conn, org_id, location_id, item_id, batch_id, qty):
    """补一条有批余额，保证补批时有可分配来源。"""
    conn.execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        "batch_id, stock_status, qty_on_hand) VALUES (?, ?, ?, ?, "
        "'unrestricted', ?)", [org_id, location_id, item_id, batch_id, qty])
    conn.commit()


def clear_pick_order_hints(conn):
    """清掉到期日 / 收货日，使候选顺序只由库位与批次号决定（可预期）。"""
    conn.execute('UPDATE batches SET expiry_date = NULL')
    conn.execute('UPDATE inventory_balances SET first_received_date = NULL')
    conn.commit()


def add_item_sort_policy(conn, item_code, sort, allow_blocked=False):
    """建物料级 batch_selection_policy（排序覆盖测试 WV-4）。"""
    _ensure_policy_table(conn)
    rule = {'version': 1, 'filters': [], 'sort': sort, 'limit': 100,
            'allow_blocked': allow_blocked}
    conn.execute(
        'INSERT INTO batch_selection_policies '
        '(code, name, scope_type, scope_ref, rule_json, priority, status) '
        "VALUES (?, ?, 'item', ?, ?, 1, 'active')",
        ['SORT-%s' % item_code, '排序覆盖', item_code, json.dumps(rule)])
    conn.commit()
    return item_code
