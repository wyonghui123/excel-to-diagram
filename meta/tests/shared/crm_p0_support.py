# -*- coding: utf-8 -*-
"""[2026-12-04] CRM P0 测试夹具：内存库 + 最小种子。

只建被测对象所需表（schema_subset 从 generated_schema.sql 取 DDL），
避免整库初始化拖慢用例；所有用例必须自行断言副作用，不做假成功。
"""
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.tests.shared import schema_subset  # noqa: E402
from meta.tests.test_db_support import new_compat_conn  # noqa: E402

TABLES = (
    'parties',
    'party_relations',
    'customer_accounts',
    'contacts',
    'crm_leads',
    'crm_opportunities',
    'crm_opportunity_lines',
    'activities',
    'number_sequences',
    'enum_types',
    'enum_values',
    'vendor_categories',
)

#: 商机阶段种子：顺序即 enum_values.sort_order（服务层唯一真源）。
STAGE_VALUES = (
    ('qualify', '资格确认'),
    ('develop', '需求发展'),
    ('propose', '方案报价'),
    ('negotiate', '商务谈判'),
    ('close', '成交'),
)

SEQUENCES = (
    ('CRM_LEAD_NO', 'LEAD-{DATE:yyyymmdd}-{SEQ:4}'),
    ('CRM_OPP_NO', 'OPP-{DATE:yyyymmdd}-{SEQ:4}'),
    ('CONTACT_NO', 'CON-{DATE:yyyymmdd}-{SEQ:4}'),
    ('ACTIVITY_NO', 'ACT-{DATE:yyyymmdd}-{SEQ:4}'),
)


class SqliteDS:
    """DataSource 的最小实现：只提供服务层实际使用的方法。"""

    def __init__(self, conn):
        self._conn = conn

    def query(self, sql, params=None):
        cursor = self._conn.execute(sql, list(params or []))
        columns = [item[0] for item in cursor.description or []]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql, params=None):
        return self._conn.execute(sql, list(params or []))

    def insert(self, table, data):
        columns = list(data)
        sql = 'INSERT INTO {0} ({1}) VALUES ({2})'.format(
            table, ','.join(columns), ','.join(['?'] * len(columns)))
        cursor = self._conn.execute(sql, [data[key] for key in columns])
        return cursor.lastrowid

    def update(self, table, row_id, data):
        columns = list(data)
        sql = 'UPDATE {0} SET {1} WHERE id = ?'.format(
            table, ','.join('{0} = ?'.format(column) for column in columns))
        cursor = self._conn.execute(
            sql, [data[key] for key in columns] + [row_id])
        return cursor.rowcount

    def commit(self):
        # key_template_engine / org_party_mirror_service 生成编码后会显式提交
        return self._conn.commit()

    def rollback(self):
        return self._conn.rollback()

    class _Txn:
        def __init__(self, conn):
            self.conn = conn

        def __enter__(self):
            self.conn.execute('BEGIN')
            return self

        def __exit__(self, exc_type, exc, tb):
            if exc_type is None:
                self.conn.commit()
            else:
                self.conn.rollback()
            return False

    def transaction(self):
        return SqliteDS._Txn(self._conn)


def new_connection():
    conn = new_compat_conn('crm_p0.db')
    # PG 快照暂缺 CRM 表，显式按 SQLite 快照 DDL 建表，由兼容连接翻译到 PG。
    schema_subset.create_tables(conn, TABLES, backend='sqlite')
    # B1：准入通过会写入资格结论投影（supplier_qualification）
    schema_subset.create_tables(conn, ['supplier_qualification'], backend='sqlite')
    for code, pattern in SEQUENCES:
        conn.execute(
            'INSERT INTO number_sequences '
            '(code, name, pattern, date_field, start_value, on_exhaust, status) '
            "VALUES (?, ?, ?, 'created_at', 1, 'error', 'active')",
            (code, code, pattern))
    # 我方主体（线索转化时客户关系的一方）
    conn.execute(
        "INSERT INTO parties (code, name, party_type, status, source) "
        "VALUES ('ORG-SELF', '我方主体', 'organization', 'active', 'org')")
    _seed_stage_enum(conn)
    return conn


def _seed_stage_enum(conn):
    """种入商机阶段枚举（与 v459 迁移同口径，顺序写 sort_order）。"""
    conn.execute(
        "INSERT INTO enum_types (id, name, category, mutability) "
        "VALUES ('crm_opportunity_stage', '商机阶段', 'business', 'extensible')")
    for sort_order, (code, name) in enumerate(STAGE_VALUES, start=1):
        conn.execute(
            "INSERT INTO enum_values "
            "(enum_type_id, code, name, sort_order, is_active, is_system) "
            "VALUES ('crm_opportunity_stage', ?, ?, ?, 1, 0)",
            (code, name, sort_order))


def seed_customer(conn, name='测试客户', counterparty=True):
    """建客户主体 + 关系 + 客户档案，返回 (party_id, relation_id, account_id)。"""
    cursor = conn.execute(
        "INSERT INTO parties (code, name, party_type, status, source) "
        "VALUES (?, ?, 'organization', 'active', 'customer')",
        ('CUS-%s' % name, name))
    party_id = cursor.lastrowid
    cursor = conn.execute(
        "INSERT INTO party_relations "
        "(party1_id, party2_id, role, internal_mark, status) "
        "VALUES (1, ?, 'customer', 'external', 'active')",
        (party_id,))
    relation_id = cursor.lastrowid
    cursor = conn.execute(
        "INSERT INTO customer_accounts (relation_id, name, tenant_id) "
        "VALUES (?, ?, 1)",
        (relation_id, name))
    return party_id, relation_id, cursor.lastrowid


def insert_lead(conn, **overrides):
    data = {
        'lead_no': 'LEAD-T-0001',
        'name': '线索客户',
        'contact_name': '张三',
        'mobile': '13800000000',
        'email': 'zhang@example.com',
        'source': 'web',
        'estimated_amount': 1000,
        'owner_user_id': 1,
        'pool_status': 'private',
        'status': 'qualified',
        'tenant_id': 1,
    }
    data.update(overrides)
    cursor = conn.execute(
        'INSERT INTO crm_leads ({0}) VALUES ({1})'.format(
            ','.join(data), ','.join(['?'] * len(data))),
        list(data.values()))
    return cursor.lastrowid


def insert_opportunity(conn, **overrides):
    seq = conn.execute(
        'SELECT COUNT(*) FROM crm_opportunities').fetchone()[0] + 1
    data = {
        'opp_no': 'OPP-T-%04d' % seq,
        'name': '测试商机',
        'account_id': 1,
        'owner_user_id': 1,
        'stage': 'qualify',
        'status': 'open',
        'amount': 0,
        'tenant_id': 1,
    }
    data.update(overrides)
    cursor = conn.execute(
        'INSERT INTO crm_opportunities ({0}) VALUES ({1})'.format(
            ','.join(data), ','.join(['?'] * len(data))),
        list(data.values()))
    return cursor.lastrowid


def insert_activity(conn, **overrides):
    data = {
        'activity_no': 'ACT-T-0001',
        'activity_type': 'call',
        'subject': '电话沟通',
        'status': 'planned',
        'scheduled_at': '2026-12-05 10:00:00',
        'owner_user_id': 1,
        'tenant_id': 1,
    }
    data.update(overrides)
    cursor = conn.execute(
        'INSERT INTO activities ({0}) VALUES ({1})'.format(
            ','.join(data), ','.join(['?'] * len(data))),
        list(data.values()))
    return cursor.lastrowid