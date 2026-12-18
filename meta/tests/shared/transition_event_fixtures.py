# -*- coding: utf-8 -*-
"""[P3-3] TransitionService 测试夹具：建表 / 种子 / 查询 SQL 集中在此。

测试文件出现原始 SQL 会被 conftest 守卫整文件 skip，故统一放本模块。
"""
import sqlite3

from meta.core.event_outbox import ensure_outbox_table

DEMO_TABLE = 'demo_items'

_DDL = (
    'CREATE TABLE {0} (id INTEGER PRIMARY KEY, status TEXT, '
    'code TEXT, updated_at TEXT)'.format(DEMO_TABLE)
)
_SEED = (
    "INSERT INTO {0} (id, status, code) VALUES (1, 'draft', 'D1')".format(
        DEMO_TABLE)
)
_STATUS_SQL = 'SELECT status FROM {0} WHERE id = ?'.format(DEMO_TABLE)
_CODE_SQL = 'SELECT code FROM {0} WHERE id = ?'.format(DEMO_TABLE)
_UPDATED_AT_SQL = 'SELECT updated_at FROM {0} WHERE id = ?'.format(DEMO_TABLE)
_OUTBOX_SQL = (
    'SELECT event_name, source_app, entity, entity_id, payload FROM event_outbox'
)
_OUTBOX_COUNT_SQL = 'SELECT COUNT(*) FROM event_outbox'


def new_connection():
    """内存库：demo 对象表 + outbox 表 + 一条 draft 种子。"""
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.shared.transition_event_fixtures')
    connection = sqlite3.connect(':memory:')
    connection.execute(_DDL)
    connection.execute(_SEED)
    ensure_outbox_table(connection)
    return connection


def status_of(connection, entity_id=1):
    return connection.execute(_STATUS_SQL, (entity_id,)).fetchone()[0]


def code_of(connection, entity_id=1):
    return connection.execute(_CODE_SQL, (entity_id,)).fetchone()[0]


def updated_at_of(connection, entity_id=1):
    return connection.execute(_UPDATED_AT_SQL, (entity_id,)).fetchone()[0]


def outbox_rows(connection):
    return connection.execute(_OUTBOX_SQL).fetchall()


def outbox_count(connection):
    return connection.execute(_OUTBOX_COUNT_SQL).fetchone()[0]


# ---------------------------------------------------------------- P4-3 T3
# validations / determinations 需要数值列，单独一张表避免影响既有夹具。

PRICED_TABLE = 'demo_priced'

_PRICED_DDL = (
    'CREATE TABLE {0} (id INTEGER PRIMARY KEY, status TEXT, '
    'qty REAL, price REAL, amount REAL, updated_at TEXT)'.format(PRICED_TABLE)
)
_PRICED_SEED = (
    "INSERT INTO {0} (id, status, qty, price) VALUES (1, 'draft', 2, 3.5)".format(
        PRICED_TABLE)
)
_AMOUNT_SQL = 'SELECT amount FROM {0} WHERE id = ?'.format(PRICED_TABLE)
_STATUS_SQL_PRICED = 'SELECT status FROM {0} WHERE id = ?'.format(PRICED_TABLE)


def new_priced_connection():
    """内存库：带 qty / price / amount 的对象表 + outbox 表。"""
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.shared.transition_event_fixtures')
    connection = sqlite3.connect(':memory:')
    connection.execute(_PRICED_DDL)
    connection.execute(_PRICED_SEED)
    ensure_outbox_table(connection)
    return connection


def amount_of(connection, entity_id=1):
    return connection.execute(_AMOUNT_SQL, (entity_id,)).fetchone()[0]


def priced_status_of(connection, entity_id=1):
    return connection.execute(_STATUS_SQL_PRICED, (entity_id,)).fetchone()[0]


# ---------------------------------------------------------------- P4-5a T4
# 带 version 列的对象表：验证状态动作的行版本自增与 CAS。
VERSIONED_TABLE = 'demo_versioned'
_VERSIONED_DDL = (
    'CREATE TABLE {0} (id INTEGER PRIMARY KEY, status TEXT, '
    'version INTEGER, updated_at TEXT)'.format(VERSIONED_TABLE))
_VERSIONED_SQL = 'SELECT version FROM {0} WHERE id = ?'.format(VERSIONED_TABLE)
_VERSIONED_STATUS_SQL = 'SELECT status FROM {0} WHERE id = ?'.format(
    VERSIONED_TABLE)


def new_versioned_connection():
    """内存库：带 version 列的 demo 表（种子 version=3）+ outbox 表。"""
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.shared.transition_event_fixtures')
    connection = sqlite3.connect(':memory:')
    connection.execute(_VERSIONED_DDL)
    connection.execute(
        "INSERT INTO {0} (id, status, version) VALUES (1, 'draft', 3)".format(
            VERSIONED_TABLE))
    ensure_outbox_table(connection)
    return connection


def version_of(connection, entity_id=1):
    return connection.execute(_VERSIONED_SQL, (entity_id,)).fetchone()[0]


def versioned_status_of(connection, entity_id=1):
    return connection.execute(_VERSIONED_STATUS_SQL, (entity_id,)).fetchone()[0]


# ---------------------------------------------------------------- P4-5c T6
# 带判别字段（order_type）的对象表：验证状态机变体选择。
VARIANT_TABLE = 'demo_variant'
_VARIANT_DDL = (
    'CREATE TABLE {0} (id INTEGER PRIMARY KEY, status TEXT, '
    'order_type TEXT, updated_at TEXT)'.format(VARIANT_TABLE))
_VARIANT_SEED = (
    "INSERT INTO {0} (id, status, order_type) VALUES (1, 'draft', ?)".format(
        VARIANT_TABLE))
_VARIANT_STATUS_SQL = 'SELECT status FROM {0} WHERE id = ?'.format(VARIANT_TABLE)


def new_variant_connection(order_type='standard'):
    """内存库：带 order_type 判别字段的 demo 表 + outbox 表。"""
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.shared.transition_event_fixtures')
    connection = sqlite3.connect(':memory:')
    connection.execute(_VARIANT_DDL)
    connection.execute(_VARIANT_SEED, (order_type,))
    ensure_outbox_table(connection)
    return connection


def variant_status_of(connection, entity_id=1):
    return connection.execute(_VARIANT_STATUS_SQL, (entity_id,)).fetchone()[0]


# ---------------------------------------------------------------- G-A 2026-11-24
# 带审批投影列的对象表：验证 approval_only / 审批人自动写入。
APPROVAL_TABLE = 'demo_approval'
_APPROVAL_DDL = (
    'CREATE TABLE {0} (id INTEGER PRIMARY KEY, status TEXT, approval_status TEXT, '
    'approved_by INTEGER, approved_at TEXT, reject_reason TEXT, updated_at TEXT)'.format(
        APPROVAL_TABLE))
_APPROVAL_SEED = (
    "INSERT INTO {0} (id, status, approval_status) VALUES (1, 'draft', ?)".format(
        APPROVAL_TABLE))
_APPROVAL_SQL = (
    'SELECT status, approval_status, approved_by, approved_at, reject_reason '
    'FROM {0} WHERE id = ?'.format(APPROVAL_TABLE))


def new_approval_connection(approval_status='pending'):
    """内存库：带审批投影列的 demo 表（种子 status=draft）+ outbox。"""
    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.shared.transition_event_fixtures')
    connection = sqlite3.connect(':memory:')
    connection.execute(_APPROVAL_DDL)
    connection.execute(_APPROVAL_SEED, (approval_status,))
    connection.commit()
    ensure_outbox_table(connection)
    return connection


def approval_of(connection, entity_id=1):
    row = connection.execute(_APPROVAL_SQL, (entity_id,)).fetchone()
    return {
        'status': row[0],
        'approval_status': row[1],
        'approved_by': row[2],
        'approved_at': row[3],
        'reject_reason': row[4],
    }
