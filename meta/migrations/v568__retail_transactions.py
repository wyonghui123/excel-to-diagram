# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 建表 / 枚举与权限播种按平台既有口径直写 DDL 与播种表。
"""v568 —— 零售 R4：POS 交易。

依据:
  docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.8 / §12.7.9 / §12.7.10
  · retail_transactions           交易头（门店 / 收银台 / 班次 / 营业日 / 离线幂等键）
  · retail_transaction_lines      交易行（价格快照 / 分摊折扣 / 促销命中）
  · retail_payments               支付行（只登记，不接网关；外部参考号幂等）
  · retail_transaction_discounts  折扣明细（唯一真源，行 / 头只读派生）
  · 8 个 locked 枚举（YAML value_help + seed + DDL CHECK 三处一致，D-R33）
  · 3 个权限码（submit / post / void）

口径:
  · 4 张表 DDL 与 meta/schemas/generated_schema.sql **逐字一致**（单一来源 =
    BO YAML + 生成器）；索引含生成器补的 tenant / uid 前导列；
  · 不建第二套订单 / 库存（D-R42 / D-R43）；过账走既有 inventory_issue；
  · 幂等键 = uq_retail_transaction_offline_key(store_id, device_id, local_seq)（D-R46）；
  · 折扣明细 business_key 有同名唯一索引 uq_retail_transaction_discount_key（D-R56）；
  · 支付 external_ref 在 (tender_type, external_ref) 上唯一，空值不约束（D-R51）。

幂等: CREATE TABLE / INDEX IF NOT EXISTS；枚举按 (enum_type_id, code) 判重；
      权限按 code 判重。
回滚: 删本迁移新增权限（无绑定时）+ 枚举 + DROP 4 张表。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v568__retail_transactions'

TENANT_ID = 1

TABLE_TXN = 'retail_transactions'
TABLE_LINE = 'retail_transaction_lines'
TABLE_PAYMENT = 'retail_payments'
TABLE_DISCOUNT = 'retail_transaction_discounts'

PERMISSION_TABLE = 'permissions'
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'

#: 新增枚举（YAML value_help 引用；DDL CHECK 同值；D-R33）
NEW_ENUMS = (
    ('retail_channel', 'POS 交易渠道', 'locked', (
        ('pos', 'POS 门店', 'POS'),
        ('online_pickup', '线上下单门店提', 'ONLINE_PICKUP'),
        ('marketplace', '外部市场', 'MARKETPLACE'),
    )),
    ('retail_transaction_status', 'POS 交易状态', 'locked', (
        ('draft', '草稿', 'DRAFT'),
        ('suspended', '挂单', 'SUSPENDED'),
        ('posted', '已过账', 'POSTED'),
        ('voided', '已作废', 'VOIDED'),
    )),
    ('retail_posting_state', 'POS 过账状态', 'locked', (
        ('pending', '待过账', 'PENDING'),
        ('posted', '已过账', 'POSTED'),
        ('failed', '过账失败', 'FAILED'),
    )),
    ('retail_line_type', 'POS 交易行类型', 'locked', (
        ('item', '商品', 'ITEM'),
        ('service', '服务', 'SERVICE'),
        ('fee', '费用', 'FEE'),
        ('deposit', '押金', 'DEPOSIT'),
    )),
    ('retail_price_source', 'POS 价格来源', 'locked', (
        ('rate_table', '价目表', 'RATE_TABLE'),
        ('manual', '手工改价', 'MANUAL'),
        ('promotion', '促销', 'PROMOTION'),
        ('clearance', '日清折价', 'CLEARANCE'),
    )),
    ('retail_payment_direction', 'POS 支付方向', 'locked', (
        ('in', '收款', 'IN'),
        ('out', '退款', 'OUT'),
    )),
    ('retail_payment_status', 'POS 支付行状态', 'locked', (
        ('registered', '已登记', 'REGISTERED'),
        ('reversed', '已冲正', 'REVERSED'),
    )),
    ('retail_discount_type', 'POS 折扣来源', 'locked', (
        ('promotion', '促销', 'PROMOTION'),
        ('manual', '手工折扣', 'MANUAL'),
        ('coupon', '券', 'COUPON'),
        ('rounding', '抹零', 'ROUNDING'),
        ('adjustment', '离线差异调整', 'ADJUSTMENT'),
    )),
)

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致
TABLE_SQLS = (
    """CREATE TABLE IF NOT EXISTS retail_transactions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    register_id INTEGER NOT NULL,
    shift_id INTEGER NOT NULL,
    business_date DATETIME NOT NULL,
    receipt_no VARCHAR(40) NOT NULL,
    device_id VARCHAR(64) NOT NULL,
    local_seq INTEGER NOT NULL,
    occurred_at DATETIME NOT NULL,
    submitted_at DATETIME NOT NULL,
    channel VARCHAR(20) NOT NULL DEFAULT 'pos' CHECK (channel IN ('pos', 'online_pickup', 'marketplace')),
    external_order_ref VARCHAR(64),
    currency VARCHAR(3) NOT NULL DEFAULT 'CNY',
    gross_amount REAL NOT NULL,
    discount_amount REAL NOT NULL DEFAULT 0,
    net_amount REAL NOT NULL,
    tax_amount REAL NOT NULL DEFAULT 0,
    rounding_amount REAL NOT NULL DEFAULT 0,
    paid_amount REAL NOT NULL,
    change_amount REAL NOT NULL DEFAULT 0,
    member_ref VARCHAR(64),
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'suspended', 'posted', 'voided')),
    posting_state VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (posting_state IN ('pending', 'posted', 'failed')),
    posting_error TEXT,
    operated_by_employee_id INTEGER NOT NULL,
    reversal_of_transaction_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id),
    FOREIGN KEY (register_id) REFERENCES store_cash_registers(id),
    FOREIGN KEY (shift_id) REFERENCES store_shifts(id),
    FOREIGN KEY (operated_by_employee_id) REFERENCES employees(id),
    FOREIGN KEY (reversal_of_transaction_id) REFERENCES retail_transactions(id)
)""",
    """CREATE TABLE IF NOT EXISTS retail_transaction_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    line_type VARCHAR(20) NOT NULL DEFAULT 'item' CHECK (line_type IN ('item', 'service', 'fee', 'deposit')),
    item_id INTEGER NOT NULL,
    barcode_used VARCHAR(64),
    uom_id INTEGER NOT NULL,
    quantity REAL NOT NULL,
    unit_price REAL NOT NULL,
    line_gross REAL NOT NULL,
    discount_allocated REAL NOT NULL DEFAULT 0,
    line_net REAL NOT NULL,
    tax_code_id INTEGER,
    tax_amount REAL NOT NULL DEFAULT 0,
    price_source VARCHAR(20) NOT NULL DEFAULT 'rate_table' CHECK (price_source IN ('rate_table', 'manual', 'promotion', 'clearance')),
    promotion_hits TEXT,
    manual_price_reason TEXT,
    approved_by_employee_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (transaction_id) REFERENCES retail_transactions(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (tax_code_id) REFERENCES tax_codes(id),
    FOREIGN KEY (approved_by_employee_id) REFERENCES employees(id)
)""",
    """CREATE TABLE IF NOT EXISTS retail_payments (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    direction VARCHAR(20) NOT NULL DEFAULT 'in' CHECK (direction IN ('in', 'out')),
    tender_type VARCHAR(20) NOT NULL,
    amount REAL NOT NULL,
    external_ref VARCHAR(128),
    status VARCHAR(20) NOT NULL DEFAULT 'registered' CHECK (status IN ('registered', 'reversed')),
    authorized_at DATETIME,
    captured_at DATETIME,
    original_payment_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (transaction_id) REFERENCES retail_transactions(id),
    FOREIGN KEY (original_payment_id) REFERENCES retail_payments(id)
)""",
    """CREATE TABLE IF NOT EXISTS retail_transaction_discounts (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    source VARCHAR(20) NOT NULL CHECK (source IN ('promotion', 'manual', 'coupon', 'rounding', 'adjustment')),
    amount REAL NOT NULL,
    promotion_id INTEGER,
    rule_id VARCHAR(64),
    rule_version INTEGER,
    tier_index INTEGER,
    approved_by_employee_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (transaction_id) REFERENCES retail_transactions(id),
    FOREIGN KEY (promotion_id) REFERENCES promotions(id),
    FOREIGN KEY (approved_by_employee_id) REFERENCES employees(id)
)""",
)

#: 与 generated_schema.sql 的索引段逐字一致（含生成器补的 tenant / uid / 外键索引）
INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_transaction_receipt '
    'ON retail_transactions(tenant_id, store_id, receipt_no)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_transaction_offline_key '
    'ON retail_transactions(tenant_id, store_id, device_id, local_seq)',
    'CREATE INDEX IF NOT EXISTS ix_retail_transaction_store_date '
    'ON retail_transactions(store_id, business_date)',
    'CREATE INDEX IF NOT EXISTS ix_retail_transaction_shift '
    'ON retail_transactions(shift_id)',
    'CREATE INDEX IF NOT EXISTS ix_retail_transaction_status '
    'ON retail_transactions(status)',
    'CREATE INDEX IF NOT EXISTS ix_retail_transaction_posting '
    'ON retail_transactions(posting_state)',
    'CREATE INDEX IF NOT EXISTS ix_retail_transaction_reversal '
    'ON retail_transactions(reversal_of_transaction_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_transaction_reversal '
    'ON retail_transactions(tenant_id, reversal_of_transaction_id) '
    'WHERE reversal_of_transaction_id IS NOT NULL',
    'CREATE INDEX IF NOT EXISTS ix_retail_transaction_occurred '
    'ON retail_transactions(occurred_at)',
    'CREATE INDEX IF NOT EXISTS idx_retail_transactions_tenant '
    'ON retail_transactions(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_retail_transactions_uid '
    'ON retail_transactions(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_transaction_line_no '
    'ON retail_transaction_lines(tenant_id, transaction_id, line_no)',
    'CREATE INDEX IF NOT EXISTS ix_retail_transaction_line_transaction '
    'ON retail_transaction_lines(transaction_id)',
    'CREATE INDEX IF NOT EXISTS ix_retail_transaction_line_item '
    'ON retail_transaction_lines(item_id)',
    'CREATE INDEX IF NOT EXISTS idx_retail_transaction_lines_uom_id '
    'ON retail_transaction_lines(uom_id)',
    'CREATE INDEX IF NOT EXISTS idx_retail_transaction_lines_tax_code_id '
    'ON retail_transaction_lines(tax_code_id)',
    'CREATE INDEX IF NOT EXISTS idx_retail_transaction_lines_tenant '
    'ON retail_transaction_lines(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_retail_transaction_lines_uid '
    'ON retail_transaction_lines(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_payment_line_no '
    'ON retail_payments(tenant_id, transaction_id, line_no)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_payment_external_ref '
    'ON retail_payments(tenant_id, tender_type, external_ref) '
    'WHERE external_ref IS NOT NULL',
    'CREATE INDEX IF NOT EXISTS ix_retail_payment_transaction_direction '
    'ON retail_payments(transaction_id, direction)',
    'CREATE INDEX IF NOT EXISTS ix_retail_payment_tender '
    'ON retail_payments(tender_type)',
    'CREATE INDEX IF NOT EXISTS ix_retail_payment_original '
    'ON retail_payments(original_payment_id)',
    'CREATE INDEX IF NOT EXISTS idx_retail_payments_tenant '
    'ON retail_payments(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_retail_payments_uid '
    'ON retail_payments(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_transaction_discount_key '
    'ON retail_transaction_discounts(tenant_id, transaction_id, line_no, source)',
    'CREATE INDEX IF NOT EXISTS ix_retail_transaction_discount_line '
    'ON retail_transaction_discounts(transaction_id, line_no)',
    'CREATE INDEX IF NOT EXISTS ix_retail_transaction_discount_promotion '
    'ON retail_transaction_discounts(promotion_id)',
    'CREATE INDEX IF NOT EXISTS idx_retail_transaction_discounts_tenant '
    'ON retail_transaction_discounts(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_retail_transaction_discounts_uid '
    'ON retail_transaction_discounts(uid)',
)

#: 权限播种：(code, name, resource_type)
PERMISSION_SEED = (
    ('retail:submit_transaction', '提交 POS 交易', 'retail'),
    ('retail:post_transaction', '交易库存过账', 'retail'),
    ('retail:void_transaction', '作废 POS 交易', 'retail'),
)

REQUIRED_COLUMNS = {
    TABLE_TXN: (
        'id', 'store_id', 'register_id', 'shift_id', 'business_date',
        'receipt_no', 'device_id', 'local_seq', 'occurred_at', 'submitted_at',
        'channel', 'external_order_ref', 'currency', 'gross_amount',
        'discount_amount', 'net_amount', 'tax_amount', 'rounding_amount',
        'paid_amount', 'change_amount', 'member_ref', 'status',
        'posting_state', 'posting_error', 'operated_by_employee_id',
        'reversal_of_transaction_id', 'tenant_id', 'uid',
    ),
    TABLE_LINE: (
        'id', 'transaction_id', 'line_no', 'line_type', 'item_id',
        'barcode_used', 'uom_id', 'quantity', 'unit_price', 'line_gross',
        'discount_allocated', 'line_net', 'tax_code_id', 'tax_amount',
        'price_source', 'promotion_hits', 'manual_price_reason',
        'approved_by_employee_id', 'tenant_id', 'uid',
    ),
    TABLE_PAYMENT: (
        'id', 'transaction_id', 'line_no', 'direction', 'tender_type',
        'amount', 'external_ref', 'status', 'authorized_at', 'captured_at',
        'original_payment_id', 'tenant_id', 'uid',
    ),
    TABLE_DISCOUNT: (
        'id', 'transaction_id', 'line_no', 'source', 'amount', 'promotion_id',
        'rule_id', 'rule_version', 'tier_index', 'approved_by_employee_id',
        'tenant_id', 'uid',
    ),
}

REQUIRED_INDEXES = {
    TABLE_TXN: (
        'uq_retail_transaction_receipt', 'uq_retail_transaction_offline_key',
        'uq_retail_transaction_reversal',
        'ix_retail_transaction_occurred', 'ux_retail_transactions_uid',
    ),
    TABLE_LINE: (
        'uq_retail_transaction_line_no', 'ix_retail_transaction_line_item',
        'ux_retail_transaction_lines_uid',
    ),
    TABLE_PAYMENT: (
        'uq_retail_payment_line_no', 'uq_retail_payment_external_ref',
        'ix_retail_payment_transaction_direction', 'ux_retail_payments_uid',
    ),
    TABLE_DISCOUNT: (
        'uq_retail_transaction_discount_key',
        'ix_retail_transaction_discount_line', 'ux_retail_transaction_discounts_uid',
    ),
}

_BINDING_TABLES = ('role_permissions', 'permission_set_permissions')


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def _column_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("{0}")'.format(table)).fetchall()]


def _index_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA index_list("{0}")'.format(table)).fetchall()]


def _do_tables(conn):
    for sql in TABLE_SQLS:
        conn.execute(sql)
    for sql in INDEX_SQLS:
        conn.execute(sql)
    print('  + CREATE TABLE 4 张（含 %d 条索引）' % len(INDEX_SQLS))


def _do_enums(conn):
    if not (_has_table(conn, ENUM_TYPE_TABLE)
            and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在，跳过枚举播种')
        return
    for enum_type_id, enum_type_name, mutability, values in NEW_ENUMS:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', ?, NULL, ?, datetime('now'))"
                % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, mutability, enum_type_name))
            print('  + INSERT enum_type %s' % enum_type_id)
        row = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
            % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
        sort_order = int(row[0] or 0)
        for code, name, name_en in values:
            if conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                print('  - [SKIP] enum_value %s.%s' % (enum_type_id, code))
                continue
            sort_order += 1
            conn.execute(
                'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
                "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
                "datetime('now'))" % ENUM_VALUE_TABLE,
                (enum_type_id, code, name, name_en, sort_order))
            print('  + INSERT enum_value %s.%s' % (enum_type_id, code))


def _do_permissions(conn):
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] %s 不存在，跳过权限播种' % PERMISSION_TABLE)
        return
    columns = set(_column_names(conn, PERMISSION_TABLE))
    for code, name, resource_type in PERMISSION_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 权限 %s' % code)
            continue
        values = {'code': code, 'name': name, 'resource_type': resource_type,
                  'action': code.split(':', 1)[1]}
        insert_cols = [c for c in ('code', 'name', 'resource_type', 'action')
                       if c in columns]
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (PERMISSION_TABLE, ', '.join(insert_cols),
               ', '.join('?' for _ in insert_cols)),
            [values[c] for c in insert_cols])
        print('  + INSERT 权限 %s' % code)


def migrate_conn(conn):
    _do_tables(conn)
    _do_enums(conn)
    _do_permissions(conn)
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v568] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v568] 开始: 零售 R4 POS 交易')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v568] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems = []
        for table, columns in REQUIRED_COLUMNS.items():
            if not _has_table(conn, table):
                problems.append('缺表 %s' % table)
                continue
            existing = set(_column_names(conn, table))
            missing = [c for c in columns if c not in existing]
            if missing:
                problems.append('%s 缺列: %s' % (table, ', '.join(missing)))
            indexes = set(_index_names(conn, table))
            missing_indexes = [name for name in REQUIRED_INDEXES.get(table, ())
                               if name not in indexes]
            if missing_indexes:
                problems.append('%s 缺索引: %s'
                                % (table, ', '.join(missing_indexes)))
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _, _, values in NEW_ENUMS:
                codes = {row[0] for row in conn.execute(
                    'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                    (enum_type_id,)).fetchall()}
                expected = {value[0] for value in values}
                if codes != expected:
                    problems.append('枚举 %s 值集漂移' % enum_type_id)
        if _has_table(conn, PERMISSION_TABLE):
            for code, _, _ in PERMISSION_SEED:
                if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                                    % PERMISSION_TABLE, (code,)).fetchone():
                    problems.append('缺权限码: %s' % code)
        if problems:
            print('[v568 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v568 verify] OK: 4 张表 / 8 个枚举 / 3 个权限码')
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v568 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for table in (TABLE_DISCOUNT, TABLE_PAYMENT, TABLE_LINE, TABLE_TXN):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _, _, _ in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE enum_type_id=?'
                             % ENUM_VALUE_TABLE, (enum_type_id,))
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _, _, _ in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE id=?'
                             % ENUM_TYPE_TABLE, (enum_type_id,))
        if _has_table(conn, PERMISSION_TABLE):
            for code, _, _ in PERMISSION_SEED:
                row = conn.execute('SELECT id FROM %s WHERE code=?'
                                   % PERMISSION_TABLE, (code,)).fetchone()
                if not row:
                    continue
                bound = False
                for table in _BINDING_TABLES:
                    if not _has_table(conn, table):
                        continue
                    if conn.execute('SELECT 1 FROM %s WHERE permission_id=? '
                                    'LIMIT 1' % table, (row[0],)).fetchone():
                        bound = True
                        break
                if bound:
                    print('  - [KEEP] %s 已有角色绑定，保留' % code)
                    continue
                conn.execute('DELETE FROM %s WHERE id=?' % PERMISSION_TABLE,
                             (row[0],))
        conn.commit()
        print('[v568 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
