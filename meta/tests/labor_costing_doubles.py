# -*- coding: utf-8 -*-
"""P1-b 工时计价测试替身：内存费率库 / 迁移库。

放这里的理由：conftest 对 `test_*.py` 内的 raw SQL 会直接 SKIP，
建表与造数必须留在非测试模块。
"""
import sqlite3

RATE_CARD_ACTIVE = 'active'
RATE_CARD_EXPIRED = 'expired'

_RATE_DDL = (
    'CREATE TABLE resources ('
    'id INTEGER PRIMARY KEY, resource_role TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE rate_cards ('
    'id INTEGER PRIMARY KEY, code TEXT, status TEXT, valid_from TEXT, '
    'valid_to TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE rate_card_lines ('
    'id INTEGER PRIMARY KEY, rate_card_id INTEGER, job_role TEXT, '
    'skill_level TEXT, rate_amount NUMERIC, rate_unit TEXT, '
    'ot_multiplier NUMERIC, tenant_id INTEGER DEFAULT 1)',
)

_TIME_ENTRY_DDL = (
    'CREATE TABLE time_entries ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, work_date TEXT, resource_id INTEGER, '
    'minutes INTEGER, work_order_id INTEGER, ot_minutes INTEGER, '
    'tenant_id INTEGER DEFAULT 1)',
)


class DictDS:
    """把 sqlite3 连接包成 dict 行的 data_source（与生产 ds.query 同形）。"""

    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cursor = self.conn.execute(sql, params or [])
        columns = [item[0] for item in cursor.description or []]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, params or [])


def _insert(conn, table, row):
    columns = list(row.keys())
    conn.execute('INSERT INTO %s (%s) VALUES (%s)' % (
        table, ', '.join(columns), ', '.join('?' * len(columns))),
        [row[column] for column in columns])


def rate_db():
    """标准费率库：一张生效卡（装配工 120/h，加班 1.5）+ 一张失效卡。"""
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn()
    for ddl in _RATE_DDL:
        conn.execute(ddl)
    _insert(conn, 'resources', {'id': 11, 'resource_role': '装配工'})
    _insert(conn, 'resources', {'id': 12, 'resource_role': None})
    _insert(conn, 'rate_cards', {'id': 1, 'code': 'RC-INT-1',
                                 'status': RATE_CARD_ACTIVE,
                                 'valid_from': '2026-01-01',
                                 'valid_to': None})
    _insert(conn, 'rate_cards', {'id': 2, 'code': 'RC-OLD',
                                 'status': RATE_CARD_EXPIRED,
                                 'valid_from': '2025-01-01',
                                 'valid_to': '2025-12-31'})
    _insert(conn, 'rate_card_lines', {'id': 101, 'rate_card_id': 1,
                                      'job_role': '装配工', 'skill_level': None,
                                      'rate_amount': 120, 'rate_unit': 'hour',
                                      'ot_multiplier': 1.5})
    _insert(conn, 'rate_card_lines', {'id': 102, 'rate_card_id': 1,
                                      'job_role': '装配工',
                                      'skill_level': '高',
                                      'rate_amount': 200, 'rate_unit': 'hour',
                                      'ot_multiplier': 2})
    _insert(conn, 'rate_card_lines', {'id': 201, 'rate_card_id': 2,
                                      'job_role': '装配工', 'skill_level': None,
                                      'rate_amount': 90, 'rate_unit': 'hour',
                                      'ot_multiplier': 1})
    conn.commit()
    return conn


def expire_card(conn, rate_card_id):
    """把费率卡置为已失效（raw SQL 留在替身模块，测试文件只调用）。"""
    conn.execute('UPDATE rate_cards SET status = ? WHERE id = ?',
                 [RATE_CARD_EXPIRED, rate_card_id])
    conn.commit()


def costing_migration_db(path):
    """迁移用文件库：只建 time_entries（视图引用的其他表由生产建表保证）。"""
    conn = sqlite3.connect(str(path))
    for ddl in _TIME_ENTRY_DDL:
        conn.execute(ddl)
    conn.commit()
    conn.close()
    return path