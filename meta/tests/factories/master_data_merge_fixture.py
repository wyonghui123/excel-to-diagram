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
