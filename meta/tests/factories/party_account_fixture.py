# -*- coding: utf-8 -*-
"""FR-005 客商档案一致性测试夹具（种子 DML 集中于此，规避 conftest raw-SQL 守卫）。"""


def seed_party_accounts(conn):
    """party 1/2 的关系行 + 客商档案（合法基线）。"""
    conn.executemany(
        'INSERT INTO party_relations '
        '(id, party1_id, party2_id, role, le_org_id, internal_mark, status, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 1)',
        [(11, 100, 1, 'customer', 1, 'external', 'active'),
         (12, 100, 1, 'vendor', 1, 'external', 'active'),
         (21, 100, 2, 'customer', 1, 'external', 'active')])
    conn.execute(
        'INSERT INTO customer_accounts (id, relation_id, name, tenant_id) '
        "VALUES (101, 11, '客户A', 1)")
    conn.execute(
        'INSERT INTO vendor_accounts (id, relation_id, name, tenant_id) '
        "VALUES (102, 12, '供应商A', 1)")
    conn.commit()


def attach_account(conn, table, account_id, relation_id):
    """在 customer_accounts / vendor_accounts 追加一条档案（制造角色/缺失场景）。"""
    conn.execute(
        'INSERT INTO {0} (id, relation_id, name, tenant_id) '
        'VALUES (?, ?, ?, 1)'.format(table),
        [account_id, relation_id, '档案-%s' % account_id])
    conn.commit()


def delete_relation(conn, relation_id):
    """删除关系行，制造孤儿场景。"""
    conn.execute('DELETE FROM party_relations WHERE id = ?', [relation_id])
    conn.commit()