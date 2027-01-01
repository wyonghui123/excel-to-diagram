# -*- coding: utf-8 -*-
"""v592 — B2C 电商 P2：平台售后镜像 + 平台结算账单/账单行。

依据: docs/specs/spec-b2c-ecommerce-module-scope-2026-12-15.md §2.8 / §2.9 / §11.2–11.4
内容:
  · 3 张表 DDL（与 meta/schemas/generated_schema.sql 逐字一致）+ 索引
  · 8 组 locked 枚举 + 9 个权限码（幂等判重）
  · confirmed 账单只读触发器
  · migrate/migrate_conn/verify/rollback
"""
from __future__ import annotations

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
    sqlite_ddl_with_autoincrement as _ms_ddl,
    trigger_exists as _ms_trigger_exists,
)

PERMISSION_TABLE = 'permissions'
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'

TABLE_SQLS = (
    """
    CREATE TABLE IF NOT EXISTS channel_after_sales (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        shop_id INTEGER NOT NULL,
        external_after_sale_no VARCHAR(64) NOT NULL,
        sales_order_id INTEGER,
        external_order_no VARCHAR(64) NOT NULL,
        after_sale_type VARCHAR(20) NOT NULL CHECK (after_sale_type IN ('refund_only', 'return_refund', 'exchange', 'reship')),
        status VARCHAR(16) NOT NULL DEFAULT 'received' CHECK (status IN ('received', 'processing', 'approved', 'returning', 'refunding', 'completed', 'rejected', 'closed')),
        external_status VARCHAR(64),
        reason_code VARCHAR(32),
        reason_text VARCHAR(200),
        applied_amount REAL,
        actual_refund_amount REAL,
        items_mapping TEXT,
        platform_deadline_at DATETIME,
        arbitration_status VARCHAR(20) NOT NULL DEFAULT 'none' CHECK (arbitration_status IN ('none', 'buyer_requested', 'platform_intervened', 'decided')),
        internal_return_order_id INTEGER,
        internal_exchange_order_id INTEGER,
        refund_request_ref VARCHAR(128),
        logistics_intercept_status VARCHAR(16) NOT NULL DEFAULT 'none' CHECK (logistics_intercept_status IN ('none', 'requested', 'succeeded', 'failed')),
        return_tracking_no VARCHAR(64),
        return_shipped_at DATETIME,
        return_received_at DATETIME,
        platform_evidence_refs TEXT,
        raw_payload_ref INTEGER,
        last_synced_at DATETIME,
        remark VARCHAR(500),
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (shop_id) REFERENCES channel_shops(id),
        FOREIGN KEY (sales_order_id) REFERENCES sales_orders(id),
        FOREIGN KEY (internal_return_order_id) REFERENCES sales_orders(id),
        FOREIGN KEY (internal_exchange_order_id) REFERENCES sales_orders(id),
        FOREIGN KEY (raw_payload_ref) REFERENCES channel_order_raws(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS channel_settlement_bills (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        shop_id INTEGER NOT NULL,
        bill_no VARCHAR(64) NOT NULL,
        bill_type VARCHAR(20) NOT NULL DEFAULT 'settlement' CHECK (bill_type IN ('settlement', 'commission', 'promotion', 'refund', 'other')),
        period_start DATETIME,
        period_end DATETIME,
        currency_code VARCHAR(8) NOT NULL DEFAULT 'CNY',
        total_amount REAL NOT NULL DEFAULT 0,
        fee_amount REAL,
        refund_amount REAL,
        subsidy_amount REAL,
        source_file_ref VARCHAR(255),
        source_file_hash VARCHAR(64),
        import_batch_no VARCHAR(64) NOT NULL,
        status VARCHAR(16) NOT NULL DEFAULT 'imported' CHECK (status IN ('imported', 'matching', 'matched', 'difference', 'confirmed')),
        line_count INTEGER NOT NULL DEFAULT 0,
        difference_count INTEGER NOT NULL DEFAULT 0,
        matched_at DATETIME,
        confirmed_at DATETIME,
        remark VARCHAR(500),
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (shop_id) REFERENCES channel_shops(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS channel_settlement_lines (
        created_at DATETIME,
        created_by VARCHAR(200),
        updated_by VARCHAR(200),
        id INTEGER PRIMARY KEY,
        bill_id INTEGER NOT NULL,
        line_no INTEGER NOT NULL,
        line_type VARCHAR(24) NOT NULL CHECK (line_type IN ('order_income', 'commission', 'promotion_fee', 'slot_fee', 'shipping_insurance', 'influencer_commission', 'subsidy', 'technical_service_fee', 'refund', 'other')),
        external_order_no VARCHAR(64),
        external_after_sale_no VARCHAR(64),
        external_sku_id VARCHAR(64),
        qty REAL,
        amount REAL NOT NULL,
        occurred_at DATETIME,
        sales_order_id INTEGER,
        sales_order_line_id INTEGER,
        item_id INTEGER,
        match_status VARCHAR(16) NOT NULL DEFAULT 'unmatched' CHECK (match_status IN ('unmatched', 'matched', 'difference', 'ignored')),
        diff_reason VARCHAR(200),
        task_id VARCHAR(40),
        raw_json TEXT,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1,
        uid TEXT(40),
        FOREIGN KEY (bill_id) REFERENCES channel_settlement_bills(id),
        FOREIGN KEY (sales_order_id) REFERENCES sales_orders(id),
        FOREIGN KEY (sales_order_line_id) REFERENCES sales_order_lines(id),
        FOREIGN KEY (item_id) REFERENCES items(id),
        FOREIGN KEY (task_id) REFERENCES tasks(id)
    )
    """,
)

INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_cas_no '
    'ON channel_after_sales(tenant_id, shop_id, external_after_sale_no)',
    'CREATE INDEX IF NOT EXISTS idx_cas_order '
    'ON channel_after_sales(sales_order_id)',
    'CREATE INDEX IF NOT EXISTS idx_cas_status '
    'ON channel_after_sales(status, platform_deadline_at)',
    'CREATE INDEX IF NOT EXISTS idx_cas_arbitration '
    'ON channel_after_sales(arbitration_status)',
    'CREATE INDEX IF NOT EXISTS idx_channel_after_sales_tenant '
    'ON channel_after_sales(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_after_sales_uid '
    'ON channel_after_sales(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_csb_no '
    'ON channel_settlement_bills(tenant_id, shop_id, bill_no)',
    'CREATE INDEX IF NOT EXISTS idx_csb_period '
    'ON channel_settlement_bills(period_start, period_end, status)',
    'CREATE INDEX IF NOT EXISTS idx_csb_status '
    'ON channel_settlement_bills(status)',
    'CREATE INDEX IF NOT EXISTS idx_channel_settlement_bills_tenant '
    'ON channel_settlement_bills(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_settlement_bills_uid '
    'ON channel_settlement_bills(uid)',
    'CREATE INDEX IF NOT EXISTS idx_channel_settlement_lines_sales_order_line_id '
    'ON channel_settlement_lines(sales_order_line_id)',
    'CREATE INDEX IF NOT EXISTS idx_channel_settlement_lines_item_id '
    'ON channel_settlement_lines(item_id)',
    'CREATE INDEX IF NOT EXISTS idx_channel_settlement_lines_task_id '
    'ON channel_settlement_lines(task_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_csl_line '
    'ON channel_settlement_lines(tenant_id, bill_id, line_no)',
    'CREATE INDEX IF NOT EXISTS idx_csl_order '
    'ON channel_settlement_lines(external_order_no)',
    'CREATE INDEX IF NOT EXISTS idx_csl_sales_order '
    'ON channel_settlement_lines(sales_order_id)',
    'CREATE INDEX IF NOT EXISTS idx_csl_match '
    'ON channel_settlement_lines(match_status)',
    'CREATE INDEX IF NOT EXISTS idx_channel_settlement_lines_tenant '
    'ON channel_settlement_lines(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_settlement_lines_uid '
    'ON channel_settlement_lines(uid)',
)

TRIGGER_SQLS = (
    """
    CREATE TRIGGER IF NOT EXISTS trg_csb_confirmed_readonly
    BEFORE UPDATE ON channel_settlement_bills
    WHEN OLD.status = 'confirmed'
    BEGIN
        SELECT RAISE(ABORT, 'confirmed settlement bill is immutable');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_csb_confirmed_no_delete
    BEFORE DELETE ON channel_settlement_bills
    WHEN OLD.status = 'confirmed'
    BEGIN
        SELECT RAISE(ABORT, 'confirmed settlement bill is immutable');
    END
    """,
)

NEW_ENUMS = (
    ('channel_after_sale_type', '平台售后类型', 'locked', (
        ('refund_only', '仅退款', 'REFUND_ONLY'),
        ('return_refund', '退货退款', 'RETURN_REFUND'),
        ('exchange', '换货', 'EXCHANGE'),
        ('reship', '补发', 'RESHIP'),
    )),
    ('channel_after_sale_status', '平台售后状态', 'locked', (
        ('received', '已接收', 'RECEIVED'),
        ('processing', '处理中', 'PROCESSING'),
        ('approved', '已同意', 'APPROVED'),
        ('returning', '退货中', 'RETURNING'),
        ('refunding', '退款中', 'REFUNDING'),
        ('completed', '已完成', 'COMPLETED'),
        ('rejected', '已拒绝', 'REJECTED'),
        ('closed', '已关闭', 'CLOSED'),
    )),
    ('channel_arbitration_status', '平台仲裁状态', 'locked', (
        ('none', '无', 'NONE'),
        ('buyer_requested', '买家申请介入', 'BUYER_REQUESTED'),
        ('platform_intervened', '平台介入', 'PLATFORM_INTERVENED'),
        ('decided', '已裁决', 'DECIDED'),
    )),
    ('channel_intercept_status', '退货物流拦截状态', 'locked', (
        ('none', '无', 'NONE'),
        ('requested', '已请求', 'REQUESTED'),
        ('succeeded', '成功', 'SUCCEEDED'),
        ('failed', '失败', 'FAILED'),
    )),
    ('settlement_bill_type', '结算账单类型', 'locked', (
        ('settlement', '结算单', 'SETTLEMENT'),
        ('commission', '佣金单', 'COMMISSION'),
        ('promotion', '推广单', 'PROMOTION'),
        ('refund', '退款单', 'REFUND'),
        ('other', '其他', 'OTHER'),
    )),
    ('settlement_bill_status', '结算账单状态', 'locked', (
        ('imported', '已导入', 'IMPORTED'),
        ('matching', '匹配中', 'MATCHING'),
        ('matched', '已匹配', 'MATCHED'),
        ('difference', '有差异', 'DIFFERENCE'),
        ('confirmed', '已确认', 'CONFIRMED'),
    )),
    ('settlement_line_type', '结算账单行类型', 'locked', (
        ('order_income', '订单收入', 'ORDER_INCOME'),
        ('commission', '佣金', 'COMMISSION'),
        ('promotion_fee', '推广费', 'PROMOTION_FEE'),
        ('slot_fee', '坑位费', 'SLOT_FEE'),
        ('shipping_insurance', '运费险', 'SHIPPING_INSURANCE'),
        ('influencer_commission', '达人佣金', 'INFLUENCER_COMMISSION'),
        ('subsidy', '补贴', 'SUBSIDY'),
        ('technical_service_fee', '技术服务费', 'TECHNICAL_SERVICE_FEE'),
        ('refund', '退款', 'REFUND'),
        ('other', '其他', 'OTHER'),
    )),
    ('settlement_line_match_status', '结算行匹配状态', 'locked', (
        ('unmatched', '未匹配', 'UNMATCHED'),
        ('matched', '已匹配', 'MATCHED'),
        ('difference', '有差异', 'DIFFERENCE'),
        ('ignored', '已忽略', 'IGNORED'),
    )),
)

PERMISSION_SEED = (
    ('channel_after_sale:read', '平台售后 查看', 'channel_after_sale'),
    ('channel_after_sale:update', '平台售后 更新', 'channel_after_sale'),
    ('channel_after_sale:sync', '平台售后 同步', 'channel_after_sale'),
    ('channel_after_sale:handle', '平台售后 处理', 'channel_after_sale'),
    ('channel_settlement_bill:read', '结算账单 查看', 'channel_settlement_bill'),
    ('channel_settlement_bill:import', '结算账单 导入', 'channel_settlement_bill'),
    ('channel_settlement_bill:match', '结算账单 匹配', 'channel_settlement_bill'),
    ('channel_settlement_bill:confirm', '结算账单 确认', 'channel_settlement_bill'),
    ('channel_settlement_line:read', '结算账单行 查看', 'channel_settlement_line'),
)

REQUIRED_COLUMNS = {
    'channel_after_sales': (
        'id', 'shop_id', 'external_after_sale_no', 'sales_order_id',
        'external_order_no', 'after_sale_type', 'status', 'external_status',
        'reason_code', 'reason_text', 'applied_amount', 'actual_refund_amount',
        'items_mapping', 'platform_deadline_at', 'arbitration_status',
        'internal_return_order_id', 'internal_exchange_order_id',
        'refund_request_ref', 'logistics_intercept_status', 'return_tracking_no',
        'return_shipped_at', 'return_received_at', 'platform_evidence_refs',
        'raw_payload_ref', 'last_synced_at', 'remark', 'created_at',
        'updated_at', 'tenant_id', 'uid',
    ),
    'channel_settlement_bills': (
        'id', 'shop_id', 'bill_no', 'bill_type', 'period_start', 'period_end',
        'currency_code', 'total_amount', 'fee_amount', 'refund_amount',
        'subsidy_amount', 'source_file_ref', 'source_file_hash',
        'import_batch_no', 'status', 'line_count', 'difference_count',
        'matched_at', 'confirmed_at', 'remark', 'created_at', 'updated_at',
        'tenant_id', 'uid',
    ),
    'channel_settlement_lines': (
        'id', 'bill_id', 'line_no', 'line_type', 'external_order_no',
        'external_after_sale_no', 'external_sku_id', 'qty', 'amount',
        'occurred_at', 'sales_order_id', 'sales_order_line_id', 'item_id',
        'match_status', 'diff_reason', 'task_id', 'raw_json', 'created_at',
        'updated_at', 'tenant_id', 'uid',
    ),
}
REQUIRED_INDEXES = {
    'channel_after_sales': (
        'uidx_cas_no', 'idx_cas_order', 'idx_cas_status', 'idx_cas_arbitration',
    ),
    'channel_settlement_bills': (
        'uidx_csb_no', 'idx_csb_period', 'idx_csb_status',
    ),
    'channel_settlement_lines': (
        'uidx_csl_line', 'idx_csl_order', 'idx_csl_sales_order',
        'idx_csl_match',
    ),
}
REQUIRED_TRIGGERS = (
    'trg_csb_confirmed_readonly', 'trg_csb_confirmed_no_delete',
)
TABLES = tuple(REQUIRED_COLUMNS.keys())


def _has_table(conn, name):
    return _ms_has_table(conn, name)


def _columns(conn, table):
    return _ms_table_columns(conn, table)


def _indexes(conn, table):
    return _ms_index_names(conn, table)


def migrate_conn(conn):
    for sql in TABLE_SQLS:
        conn.execute(sql.strip())
    for sql in INDEX_SQLS:
        conn.execute(sql)
    for sql in TRIGGER_SQLS:
        conn.execute(sql.strip())
    if _has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, enum_name, mutability, values in NEW_ENUMS:
            if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                                (enum_type_id,)).fetchone():
                conn.execute(
                    'INSERT INTO %s (id, name, category, mutability, '
                    'dimension_schema, description, created_at) '
                    "VALUES (?, ?, 'business', ?, NULL, ?, CURRENT_TIMESTAMP)"
                    % ENUM_TYPE_TABLE,
                    (enum_type_id, enum_name, mutability, enum_name))
            row = conn.execute(
                'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
                % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
            order = int(row[0] or 0)
            for code, name, name_en in values:
                if conn.execute(
                        'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                        % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                    continue
                order += 1
                conn.execute(
                    'INSERT INTO %s (enum_type_id, code, name, name_en, '
                    'sort_order, is_active, is_system, created_at) '
                    "VALUES (?, ?, ?, ?, ?, 1, 0, CURRENT_TIMESTAMP)"
                    % ENUM_VALUE_TABLE,
                    (enum_type_id, code, name, name_en, order))
    if _has_table(conn, PERMISSION_TABLE):
        cols = set(_columns(conn, PERMISSION_TABLE))
        for code, name, resource_type in PERMISSION_SEED:
            if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                            (code,)).fetchone():
                continue
            values = {'code': code, 'name': name,
                      'resource_type': resource_type,
                      'action': code.split(':', 1)[1]}
            insert_cols = [c for c in ('code', 'name', 'resource_type', 'action')
                           if c in cols]
            conn.execute(
                'INSERT INTO %s (%s) VALUES (%s)'
                % (PERMISSION_TABLE, ', '.join(insert_cols),
                   ', '.join('?' for _ in insert_cols)),
                [values[c] for c in insert_cols])
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v592] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v592] 开始: B2C 电商 P2 售后镜像+结算账单（3 表/8 枚举/9 权限）')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v592] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _trigger_exists(conn, name):
    return _ms_trigger_exists(conn, name)


def verify_conn(conn):
    problems = []
    for table, columns in REQUIRED_COLUMNS.items():
        if not _has_table(conn, table):
            problems.append('缺表 %s' % table)
            continue
        existing = set(_columns(conn, table))
        missing = [c for c in columns if c not in existing]
        if missing:
            problems.append('%s 缺列: %s' % (table, ', '.join(missing)))
        indexes = set(_indexes(conn, table))
        missing_idx = [name for name in REQUIRED_INDEXES.get(table, ())
                       if name not in indexes]
        if missing_idx:
            problems.append('%s 缺索引: %s' % (table, ', '.join(missing_idx)))
    for trigger in REQUIRED_TRIGGERS:
        if not _trigger_exists(conn, trigger):
            problems.append('缺触发器: %s' % trigger)
    if _has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, _, _, values in NEW_ENUMS:
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                (enum_type_id,)).fetchall()}
            if codes != {value[0] for value in values}:
                problems.append('枚举 %s 值集漂移' % enum_type_id)
    if _has_table(conn, PERMISSION_TABLE):
        for code, _, _ in PERMISSION_SEED:
            if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                                % PERMISSION_TABLE, (code,)).fetchone():
                problems.append('缺权限码: %s' % code)
    if problems:
        print('[v592 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v592 verify] OK: 3 张表 / 8 组枚举 / 9 权限码 / 2 触发器')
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
    if not getattr(conn, 'is_pg_shim', False):
        for trigger in REQUIRED_TRIGGERS:
            conn.execute('DROP TRIGGER IF EXISTS %s' % trigger)
    for table in reversed(TABLES):
        conn.execute('DROP TABLE IF EXISTS %s' % table)
    if _has_table(conn, PERMISSION_TABLE):
        for code, _, _ in PERMISSION_SEED:
            conn.execute('DELETE FROM %s WHERE code=?' % PERMISSION_TABLE,
                         (code,))
    if _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, _, _, _ in NEW_ENUMS:
            conn.execute('DELETE FROM %s WHERE enum_type_id=?'
                         % ENUM_VALUE_TABLE, (enum_type_id,))
    if _has_table(conn, ENUM_TYPE_TABLE):
        for enum_type_id, _, _, _ in NEW_ENUMS:
            conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                         (enum_type_id,))
    return True


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v592 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        print('[v592 rollback] 已回滚 3 张表 / 8 组枚举 / 9 权限码')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


TABLE_SQLS = _ms_ddl(TABLE_SQLS)


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
