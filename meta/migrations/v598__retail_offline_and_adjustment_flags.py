# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 结构迁移按平台既有口径直写 ALTER / CREATE INDEX 与控制参数播种。
"""v598 —— 零售离线 POS（G-03 / R-18 / T4）：离线标记 + 折扣计入合计标记 + 4 参数。

依据:
  docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.15（D-R102 / D-R20 / D-R108）
  docs/specs/plan-retail-offline-pos-2026-12-17.md §3.1 / §4

变更:
  · ALTER retail_transactions          增 is_offline（D-R102 离线补传标记）
  · CREATE INDEX ix_retail_transaction_offline
        ON retail_transactions(store_id, is_offline, business_date)
  · ALTER retail_transaction_discounts 增 affects_total（A5：0=只读派生调整行）
  · 4 条控制参数（domain='sales'）:
      retail.offline_action_matrix / retail.offline_price_diff_threshold /
      retail.offline_max_hours / retail.require_idempotency_key（T6 消费）

幂等: 列按存在性跳过；索引 IF NOT EXISTS；参数按 (tenant_id, code) 更新 / 插入。
回滚: 删索引 + DROP COLUMN 两列 + 删 4 条参数。
"""

import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    index_names as _ms_index_names,
    index_sqls as _ms_index_sqls,
    object_names as _ms_object_names,
    sqlite_table_sql_file as _ms_table_sql_file,
    table_columns as _ms_table_columns,
    table_sql as _ms_table_sql,
    trigger_exists as _ms_trigger_exists,
)

MIGRATION_NAME = 'v598__retail_offline_and_adjustment_flags'

TENANT_ID = 1

PARAM_TABLE = 'control_parameter_defs'

COLUMNS = (
    ('retail_transactions', 'is_offline',
     'ALTER TABLE retail_transactions ADD COLUMN is_offline INTEGER NOT NULL DEFAULT 0'),
    ('retail_transaction_discounts', 'affects_total',
     'ALTER TABLE retail_transaction_discounts ADD COLUMN affects_total INTEGER NOT NULL DEFAULT 1'),
)

INDEX_NAME = 'ix_retail_transaction_offline'
INDEX_SQL = (
    'CREATE INDEX IF NOT EXISTS ix_retail_transaction_offline '
    'ON retail_transactions(store_id, is_offline, business_date)'
)

DEFAULT_MATRIX = (
    '{"actions": ["tx_submit", "return_original"], '
    '"tx_tenders": ["cash", "other", "card"], '
    '"refund_tenders": ["cash"]}'
)

#: 控制参数播种：(code, name, domain, value_type, default_value, description)
PARAMS = (
    ('retail.offline_action_matrix', '离线动作白名单矩阵', 'sales', 'string',
     DEFAULT_MATRIX,
     '离线可用能力 / 收款渠道 / 退款渠道唯一白名单 JSON；未列入即拒（D-R102）'),
    ('retail.offline_price_diff_threshold', '离线价格差异阈值', 'sales', 'decimal',
     '0.01', '离线成交净额与参考净额差值绝对值达到该阈值才写调整行与任务'),
    ('retail.offline_max_hours', '离线补传最大小时数', 'sales', 'number',
     '24', '离线单 submitted_at - occurred_at 超过该小时数判迟到（D-R102）'),
    ('retail.require_idempotency_key', '要求幂等键', 'sales', 'bool',
     'false', '是否强制写请求携带幂等键（消费方 T6，本期只定义）'),
)


def _has_table(conn, name):
    return _ms_has_table(conn, name)


def _column_names(conn, table):
    return _ms_table_columns(conn, table)


def _index_names(conn, table):
    return _ms_index_names(conn, table)


def _do_columns(conn):
    for table, column, sql in COLUMNS:
        if not _has_table(conn, table):
            print('  - [SKIP] %s 不存在，跳过 %s' % (table, column))
            continue
        if column in _column_names(conn, table):
            print('  - [SKIP] %s.%s 已存在' % (table, column))
            continue
        conn.execute(sql)
        print('  + ALTER %s ADD COLUMN %s' % (table, column))


def _do_index(conn):
    if not _has_table(conn, 'retail_transactions'):
        print('  - [SKIP] retail_transactions 不存在，跳过索引')
        return
    conn.execute(INDEX_SQL)
    print('  + CREATE INDEX %s' % INDEX_NAME)


def _do_params(conn):
    if not _has_table(conn, PARAM_TABLE):
        print('  - [SKIP] %s 不存在，跳过参数播种' % PARAM_TABLE)
        return
    for code, name, domain, value_type, default_value, description in PARAMS:
        row = conn.execute(
            'SELECT id FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
            (TENANT_ID, code)).fetchone()
        if row:
            conn.execute(
                'UPDATE %s SET name=?, domain=?, value_type=?, default_value=?, '
                "status='active', description=? WHERE id=?" % PARAM_TABLE,
                (name, domain, value_type, default_value, description, row[0]))
            print('  - [SKIP] 参数 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, default_value, '
            "status, description, tenant_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, CURRENT_TIMESTAMP)"
            % PARAM_TABLE,
            (code, name, domain, value_type, default_value, description,
             TENANT_ID))
        print('  + INSERT 参数 %s' % code)


def migrate_conn(conn):
    _do_columns(conn)
    _do_index(conn)
    _do_params(conn)
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v598] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v598] 开始: 零售离线标记 / 折扣计入合计标记 / 4 控制参数')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v598] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    problems = []
    for table, column, _sql in COLUMNS:
        if not _has_table(conn, table):
            problems.append('缺表 %s' % table)
            continue
        if column not in _column_names(conn, table):
            problems.append('%s 缺列 %s' % (table, column))
    if not _has_table(conn, 'retail_transactions'):
        problems.append('缺表 retail_transactions')
    elif INDEX_NAME not in _index_names(conn, 'retail_transactions'):
        problems.append('缺索引 %s' % INDEX_NAME)
    if not _has_table(conn, PARAM_TABLE):
        problems.append('缺表 %s' % PARAM_TABLE)
    else:
        for code, _name, _domain, _vt, default_value, _desc in PARAMS:
            row = conn.execute(
                'SELECT default_value FROM %s WHERE tenant_id=? AND code=?'
                % PARAM_TABLE, (TENANT_ID, code)).fetchone()
            if not row:
                problems.append('缺控制参数: %s' % code)
            elif str(row[0]) != default_value:
                problems.append('控制参数默认值漂移: %s' % code)
    if problems:
        print('[v598 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v598 verify] OK: 2 列 ALTER / 1 索引 / 4 参数')
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, 'retail_transactions') and \
                INDEX_NAME in _index_names(conn, 'retail_transactions'):
            conn.execute('DROP INDEX IF EXISTS %s' % INDEX_NAME)
        for table, column, _sql in COLUMNS:
            if not _has_table(conn, table):
                continue
            if column not in _column_names(conn, table):
                continue
            try:
                conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, column))
            except sqlite3.OperationalError:
                pass
        if _has_table(conn, PARAM_TABLE):
            for code, *_rest in PARAMS:
                conn.execute(
                    'DELETE FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
                    (TENANT_ID, code))
        conn.commit()
        print('[v598 rollback] 已回滚')
        return True
    except Exception:
        conn.rollback()
        raise


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v598 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
