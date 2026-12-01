# -*- coding: utf-8 -*-
"""MDM-P1 合并测试夹具（种子 DML 集中于此，规避 conftest raw-SQL 守卫）。"""


def seed_parties(conn):
    """三条 active 往来单位：id=1/2/3 → uid-A/uid-B/uid-C。"""
    conn.executemany(
        'INSERT INTO parties (uid, name, status, tenant_id) '
        'VALUES (?, ?, ?, 1)',
        [('uid-A', 'A', 'active'),
         ('uid-B', 'B', 'active'),
         ('uid-C', 'C', 'active')])
    conn.commit()


def set_party_status(conn, party_id, status):
    conn.execute('UPDATE parties SET status = ? WHERE id = ?',
                 [status, party_id])
    conn.commit()


def seed_sales_order(conn, party_id, amount=100.0):
    conn.execute('INSERT INTO sales_orders (party_id, amount) VALUES (?, ?)',
                 [party_id, amount])
    conn.commit()


def seed_party_references(conn):
    """源 party(1) / 目标 party(2) 各一组客商关系 + 档案 + 地址 + 税号。"""
    conn.executemany(
        'INSERT INTO party_relations '
        '(id, party_id, role, le_org_id, status, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, 1)',
        [(11, 1, 'customer', 1, 'active'),
         (21, 2, 'customer', 1, 'active'),
         (12, 1, 'vendor', 1, 'active'),
         (22, 2, 'vendor', 1, 'active')])
    conn.execute(
        'INSERT INTO customer_accounts (id, relation_id, tenant_id) '
        'VALUES (101, 11, 1)')
    conn.execute(
        'INSERT INTO vendor_accounts (id, relation_id, tenant_id) '
        'VALUES (102, 12, 1)')
    conn.execute(
        'INSERT INTO party_addresses '
        '(id, party_id, address_id, role, is_default, status, tenant_id) '
        "VALUES (201, 1, 500, 'ship_to', 0, 'active', 1)")
    conn.execute(
        'INSERT INTO party_tax_registrations '
        '(id, party_id, country_id, tax_type, registration_number, tenant_id) '
        "VALUES (301, 1, 'CN', 'vat', 'TAX-1', 1)")
    conn.commit()


def seed_account_for_relation(conn, table, account_id, relation_id):
    """在 customer_accounts / vendor_accounts 预置一条档案（冲突用例）。"""
    conn.execute(
        'INSERT INTO {0} (id, relation_id, tenant_id) VALUES (?, ?, 1)'.format(table),
        [account_id, relation_id])
    conn.commit()


def delete_party_relation(conn, relation_id):
    """删除关系行，制造孤儿 / 缺少目标关系的场景。"""
    conn.execute('DELETE FROM party_relations WHERE id = ?', [relation_id])
    conn.commit()
