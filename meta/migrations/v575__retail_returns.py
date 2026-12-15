# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 建表 / 视图 / 枚举与权限播种 / ALTER 重建按平台既有口径直写 DDL 与播种表。
"""v575 —— 零售 R5：退货换货。

依据:
  docs/specs/spec-retail-module-scope-2026-12-13.md §4.4.7 / §12.7.13（D-R80–D-R90）
  · retail_returns             退货单头（6 态状态机 + 退款方式 + 换货 / 冲正 1:1）
  · retail_return_lines        退货行（处置意图唯一落点 inventory_disposition）
  · ALTER retail_payments      增 retail_return_id（out 行归属退货单）；transaction_id
                               放开 NOT NULL（无原单退货 out 行无交易）；触发器兜底
                               `(direction='out') = (retail_return_id IS NOT NULL)`
  · ALTER items                增 is_returnable（D-R87）
  · ALTER store_profiles       增 return_window_days / price_adjust_window_days（D-R89）
  · 4 个 locked 枚举（YAML / seed / DDL CHECK 三处一致，D-R33）
  · 8 个权限码（retail:<显式动作>，D-R32）
  · 4 个控制参数（3 新增 + 确认补播 retail.return.cross_store）
  · 2 个只读视图：v_retail_returnable_lines（D-R81）/
    v_retail_return_payment_summary（D-R82）

口径:
  · 2 张新表 DDL 与 meta/schemas/generated_schema.sql **逐字一致**（单一来源 =
    BO YAML + 生成器）；索引含生成器补的 tenant / uid / 外键索引；
  · 可退量不存列、不物化：唯一真源 = 只读投影 v_retail_returnable_lines；
    已过账的非冲正退货计入已退量，被冲正原单（status='reversed'）释放可退量；
  · 退款 1:N 挂 retail_payments(direction='out', retail_return_id)，头不落
    refund_payment_id / refund_tender_type；
  · 迁移号说明：spec 定号 v573 被同工作树他批占用（v573 / v574 已存在），R5 顺延 v575。

幂等: CREATE TABLE / INDEX / TRIGGER IF NOT EXISTS；枚举按 (enum_type_id, code) 判重；
      权限按 code 判重；参数按 (tenant_id, code) 更新 / 插入；ALTER 列按列存在性跳过；
      retail_payments 仅在缺 retail_return_id 列时重建一次；视图 DROP + CREATE。
回滚: 删视图 + 删触发器 + 还原 retail_payments / items / store_profiles 列 + 删权限 /
      枚举 / 参数 + DROP 2 张新表。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v575__retail_returns'

TENANT_ID = 1

TABLE_HEAD = 'retail_returns'
TABLE_LINE = 'retail_return_lines'

PERMISSION_TABLE = 'permissions'
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PARAM_TABLE = 'control_parameter_defs'
PARAM_VALUE_TABLE = 'control_parameter_values'

VIEW_RETURNABLE = 'v_retail_returnable_lines'
VIEW_PAYMENT_SUMMARY = 'v_retail_return_payment_summary'
VIEW_DAY_CLOSE_DETAIL = 'v_retail_day_close_payment_detail'

#: 新增枚举（YAML value_help 引用；DDL CHECK 同值；D-R33）
NEW_ENUMS = (
    ('retail_return_type', '退货类型', 'locked', (
        ('customer', '客户退货', 'CUSTOMER'),
        ('price_adjust', '改价补单', 'PRICE_ADJUST'),
        ('damage', '报损退回', 'DAMAGE'),
    )),
    ('retail_return_status', '退货单状态', 'locked', (
        ('draft', '草稿', 'DRAFT'),
        ('pending_approval', '待审批', 'PENDING_APPROVAL'),
        ('approved', '已审批', 'APPROVED'),
        ('posted', '已过账', 'POSTED'),
        ('rejected', '已驳回', 'REJECTED'),
        ('reversed', '已冲正', 'REVERSED'),
    )),
    ('retail_refund_tender_mode', '退款方式', 'locked', (
        ('same_as_original', '原路退回', 'SAME_AS_ORIGINAL'),
        ('override', '指定方式', 'OVERRIDE'),
    )),
    ('retail_return_reason_code', '退货原因码', 'locked', (
        ('quality', '质量问题', 'QUALITY'),
        ('wrong_item', '错发 / 错拿', 'WRONG_ITEM'),
        ('no_receipt', '无原单', 'NO_RECEIPT'),
        ('cross_store', '跨店退货', 'CROSS_STORE'),
        ('price_adjust', '改价补差', 'PRICE_ADJUST'),
        ('other', '其他', 'OTHER'),
    )),
)

#: 权限播种：(code, name, resource_type)
PERMISSION_SEED = (
    ('retail:create_return', '创建退货单', 'retail'),
    ('retail:submit_return', '提交退货审批', 'retail'),
    ('retail:approve_return', '审批退货单', 'retail'),
    ('retail:post_return', '过账退货单', 'retail'),
    ('retail:reverse_return', '冲正退货单', 'retail'),
    ('retail:return_cross_store', '跨店退货', 'retail'),
    ('retail:override_return_tender', '指定退款方式', 'retail'),
    ('retail:return_nonreturnable', '不可退商品退货', 'retail'),
)

#: 控制参数播种：(code, name, domain, value_type, default_value, description)
PARAMS = (
    ('retail.no_receipt_return_limit', '无原单退货金额上限', 'sales', 'decimal',
     '0', '无原单退货单笔退款金额上限；0 = 禁止无原单退货（D-R80）'),
    ('retail.refund_tender_matrix', '退款支付方式矩阵', 'sales', 'string',
     '{"no_receipt": ["cash", "stored_value"]}',
     '退款 tender 允许集 JSON；原路退回默认同 tender_type（D-R82）'),
    ('retail.allow_offline_return', '允许离线退货', 'sales', 'bool', 'false',
     '离线退货总开关；开启后 is_offline=true 仍一律待审（D-R86）'),
    ('retail.return.cross_store', '允许跨店退货', 'sales', 'bool', 'false',
     '跨店退货开关（D-R27 / D-R85；权限码 retail:return_cross_store 分离）'),
)

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致
TABLE_SQLS = (
    """CREATE TABLE IF NOT EXISTS retail_returns (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    original_store_id INTEGER,
    register_id INTEGER NOT NULL,
    shift_id INTEGER NOT NULL,
    business_date DATETIME NOT NULL,
    return_no VARCHAR(40) NOT NULL,
    device_id VARCHAR(64) NOT NULL,
    local_seq INTEGER NOT NULL,
    original_transaction_id INTEGER,
    return_type VARCHAR(20) NOT NULL DEFAULT 'customer' CHECK (return_type IN ('customer', 'price_adjust', 'damage')),
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'pending_approval', 'approved', 'posted', 'rejected', 'reversed')),
    refund_tender_mode VARCHAR(20) NOT NULL DEFAULT 'same_as_original' CHECK (refund_tender_mode IN ('same_as_original', 'override')),
    refund_total REAL NOT NULL DEFAULT 0,
    approval_request_id INTEGER,
    exchange_transaction_id INTEGER,
    reversal_of_return_id INTEGER,
    is_offline INTEGER NOT NULL DEFAULT 0,
    occurred_at DATETIME NOT NULL,
    submitted_at DATETIME NOT NULL,
    operated_by_employee_id INTEGER NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id),
    FOREIGN KEY (original_store_id) REFERENCES locations(id),
    FOREIGN KEY (register_id) REFERENCES store_cash_registers(id),
    FOREIGN KEY (shift_id) REFERENCES store_shifts(id),
    FOREIGN KEY (original_transaction_id) REFERENCES retail_transactions(id),
    FOREIGN KEY (operated_by_employee_id) REFERENCES employees(id),
    FOREIGN KEY (approval_request_id) REFERENCES process_instances(id),
    FOREIGN KEY (exchange_transaction_id) REFERENCES retail_transactions(id),
    FOREIGN KEY (reversal_of_return_id) REFERENCES retail_returns(id)
)""",
    """CREATE TABLE IF NOT EXISTS retail_return_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    retail_return_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    original_line_id INTEGER,
    item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL,
    quantity REAL NOT NULL,
    unit_price REAL,
    line_refund_amount REAL NOT NULL,
    tax_code_id INTEGER,
    tax_amount REAL NOT NULL DEFAULT 0,
    reason_code VARCHAR(30) NOT NULL DEFAULT 'other' CHECK (reason_code IN ('quality', 'wrong_item', 'no_receipt', 'cross_store', 'price_adjust', 'other')),
    inventory_disposition VARCHAR(30) NOT NULL DEFAULT 'restock' CHECK (inventory_disposition IN ('restock', 'repair', 'scrap', 'return_to_vendor', 'return_to_customer', 'none')),
    loyalty_reversal_ref VARCHAR(100),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (retail_return_id) REFERENCES retail_returns(id),
    FOREIGN KEY (original_line_id) REFERENCES retail_transaction_lines(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (tax_code_id) REFERENCES tax_codes(id)
)""",
)

#: retail_payments v575 形态（与 generated_schema.sql 逐字一致；表名在重建时替换）
PAYMENTS_V575_SQL = """CREATE TABLE IF NOT EXISTS retail_payments (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER,
    line_no INTEGER NOT NULL,
    direction VARCHAR(20) NOT NULL DEFAULT 'in' CHECK (direction IN ('in', 'out')),
    tender_type VARCHAR(20) NOT NULL,
    amount REAL NOT NULL,
    external_ref VARCHAR(128),
    status VARCHAR(20) NOT NULL DEFAULT 'registered' CHECK (status IN ('registered', 'reversed')),
    authorized_at DATETIME,
    captured_at DATETIME,
    original_payment_id INTEGER,
    retail_return_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (transaction_id) REFERENCES retail_transactions(id),
    FOREIGN KEY (original_payment_id) REFERENCES retail_payments(id),
    FOREIGN KEY (retail_return_id) REFERENCES retail_returns(id)
)"""

#: retail_payments rollback 形态（v568 原样 + 新列 retail_return_id 删除）
PAYMENTS_ROLLBACK_SQL = """CREATE TABLE IF NOT EXISTS retail_payments (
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
)"""

#: 与 generated_schema.sql 的索引段逐字一致（含生成器补的 tenant / uid / 外键索引）
PAYMENT_INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_payment_external_ref '
    'ON retail_payments(tenant_id, tender_type, external_ref) '
    'WHERE external_ref IS NOT NULL',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_payment_line_no '
    'ON retail_payments(tenant_id, transaction_id, line_no)',
    'CREATE INDEX IF NOT EXISTS ix_retail_payment_transaction_direction '
    'ON retail_payments(transaction_id, direction)',
    'CREATE INDEX IF NOT EXISTS ix_retail_payment_tender '
    'ON retail_payments(tender_type)',
    'CREATE INDEX IF NOT EXISTS ix_retail_payment_original '
    'ON retail_payments(original_payment_id)',
    'CREATE INDEX IF NOT EXISTS ix_retail_payment_retail_return '
    'ON retail_payments(retail_return_id)',
    'CREATE INDEX IF NOT EXISTS idx_retail_payments_tenant '
    'ON retail_payments(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_retail_payments_uid '
    'ON retail_payments(uid)',
)

#: 与 generated_schema.sql 的索引段逐字一致
INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_return_no '
    'ON retail_returns(tenant_id, store_id, return_no)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_return_offline_key '
    'ON retail_returns(tenant_id, store_id, device_id, local_seq)',
    'CREATE INDEX IF NOT EXISTS ix_retail_return_original_transaction '
    'ON retail_returns(original_transaction_id)',
    'CREATE INDEX IF NOT EXISTS ix_retail_return_store_date '
    'ON retail_returns(store_id, business_date)',
    'CREATE INDEX IF NOT EXISTS ix_retail_return_status '
    'ON retail_returns(status)',
    'CREATE INDEX IF NOT EXISTS ix_retail_return_original_store '
    'ON retail_returns(original_store_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_return_exchange_txn '
    'ON retail_returns(tenant_id, exchange_transaction_id) '
    'WHERE exchange_transaction_id IS NOT NULL',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_return_reversal_of '
    'ON retail_returns(tenant_id, reversal_of_return_id) '
    'WHERE reversal_of_return_id IS NOT NULL',
    'CREATE INDEX IF NOT EXISTS ix_retail_return_approval_request '
    'ON retail_returns(approval_request_id)',
    'CREATE INDEX IF NOT EXISTS idx_retail_returns_occurred_at '
    'ON retail_returns(occurred_at)',
    'CREATE INDEX IF NOT EXISTS idx_retail_returns_tenant '
    'ON retail_returns(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_retail_returns_uid '
    'ON retail_returns(uid)',
    'CREATE INDEX IF NOT EXISTS idx_retail_return_lines_retail_return_id '
    'ON retail_return_lines(retail_return_id)',
    'CREATE INDEX IF NOT EXISTS idx_retail_return_lines_uom_id '
    'ON retail_return_lines(uom_id)',
    'CREATE INDEX IF NOT EXISTS idx_retail_return_lines_tax_code_id '
    'ON retail_return_lines(tax_code_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_return_line_no '
    'ON retail_return_lines(tenant_id, retail_return_id, line_no)',
    'CREATE INDEX IF NOT EXISTS ix_retail_return_line_original '
    'ON retail_return_lines(original_line_id)',
    'CREATE INDEX IF NOT EXISTS ix_retail_return_line_item '
    'ON retail_return_lines(item_id)',
    'CREATE INDEX IF NOT EXISTS idx_retail_return_lines_tenant '
    'ON retail_return_lines(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_retail_return_lines_uid '
    'ON retail_return_lines(uid)',
)

#: 兜底约束（SQLite 无 CHECK 增量，用触发器；D-R82）：
#:   · in 行必无 retail_return_id；
#:   · out 行必有归属：retail_return_id（R5 退货退款）或 transaction_id（R4 当日作废冲正行）。
TRIGGER_SQLS = (
    """CREATE TRIGGER IF NOT EXISTS trg_retail_payment_return_insert
BEFORE INSERT ON retail_payments
FOR EACH ROW
WHEN (NEW.direction = 'in' AND NEW.retail_return_id IS NOT NULL)
  OR (NEW.direction = 'out' AND NEW.retail_return_id IS NULL
      AND NEW.transaction_id IS NULL)
BEGIN
    SELECT RAISE(ABORT, 'retail_payments: direction/retail_return_id ownership invalid');
END""",
    """CREATE TRIGGER IF NOT EXISTS trg_retail_payment_return_update
BEFORE UPDATE OF direction, retail_return_id, transaction_id ON retail_payments
FOR EACH ROW
WHEN (NEW.direction = 'in' AND NEW.retail_return_id IS NOT NULL)
  OR (NEW.direction = 'out' AND NEW.retail_return_id IS NULL
      AND NEW.transaction_id IS NULL)
BEGIN
    SELECT RAISE(ABORT, 'retail_payments: direction/retail_return_id ownership invalid');
END""",
)

TRIGGER_NAMES = (
    'trg_retail_payment_return_insert',
    'trg_retail_payment_return_update',
)

#: 只读视图：可退量投影（D-R81）
VIEW_RETURNABLE_SQL = """
SELECT
    l.id                                AS original_line_id,
    l.transaction_id                    AS original_transaction_id,
    t.store_id                          AS store_id,
    t.business_date                     AS business_date,
    t.receipt_no                        AS receipt_no,
    l.line_no                           AS line_no,
    l.item_id                           AS item_id,
    l.uom_id                            AS uom_id,
    l.quantity                          AS sold_qty,
    COALESCE(r.returned_qty, 0)         AS returned_qty,
    l.quantity - COALESCE(r.returned_qty, 0) AS returnable_qty,
    l.line_net                          AS line_net,
    COALESCE(r.returned_net, 0)         AS returned_net,
    l.line_net - COALESCE(r.returned_net, 0) AS remaining_net,
    l.unit_price                        AS unit_price,
    l.tax_code_id                       AS tax_code_id,
    l.tax_amount                        AS tax_amount,
    sp.return_window_days               AS return_window_days,
    CASE
        WHEN sp.return_window_days IS NULL OR sp.return_window_days = 0 THEN 1
        WHEN CAST(julianday('now') - julianday(t.business_date) AS INTEGER)
             <= sp.return_window_days THEN 1
        ELSE 0
    END                                 AS window_ok,
    l.tenant_id                         AS tenant_id
FROM retail_transaction_lines l
JOIN retail_transactions t
  ON t.id = l.transaction_id
 AND t.status = 'posted'
 AND t.tenant_id = l.tenant_id
LEFT JOIN (
    SELECT
        rl.original_line_id             AS original_line_id,
        SUM(rl.quantity)                AS returned_qty,
        SUM(rl.line_refund_amount)      AS returned_net,
        rl.tenant_id                    AS tenant_id
    FROM retail_return_lines rl
    JOIN retail_returns rh
      ON rh.id = rl.retail_return_id
     AND rh.status = 'posted'
     AND rh.reversal_of_return_id IS NULL
     AND rh.tenant_id = rl.tenant_id
    WHERE rl.original_line_id IS NOT NULL
    GROUP BY rl.original_line_id, rl.tenant_id
) r
  ON r.original_line_id = l.id
 AND r.tenant_id = l.tenant_id
LEFT JOIN store_profiles sp
  ON sp.location_id = t.store_id
 AND sp.tenant_id = l.tenant_id
""".strip()

#: 只读视图：退货单 × tender 退款汇总（D-R82；仅 out 行挂 retail_return_id）
VIEW_PAYMENT_SUMMARY_SQL = """
SELECT
    p.retail_return_id          AS retail_return_id,
    p.tender_type               AS tender_type,
    COUNT(*)                    AS payment_count,
    SUM(p.amount)               AS refund_amount,
    p.tenant_id                 AS tenant_id
FROM retail_payments p
WHERE p.direction = 'out'
  AND p.retail_return_id IS NOT NULL
  AND p.status = 'registered'
GROUP BY p.retail_return_id, p.tender_type, p.tenant_id
""".strip()

#: 跨批修正（F 节）：R6 日结下钻视图按方向分流（in → 交易；out → 退货单 / 作废交易）
VIEW_DAY_CLOSE_DETAIL_SQL = """
SELECT
    l.store_day_close_id    AS store_day_close_id,
    l.tender_type           AS tender_type,
    p.id                    AS payment_id,
    p.transaction_id        AS transaction_id,
    p.retail_return_id      AS retail_return_id,
    p.direction             AS direction,
    p.amount                AS amount,
    p.external_ref          AS external_ref,
    p.status                AS payment_status,
    COALESCE(t.receipt_no, r.return_no) AS receipt_no,
    COALESCE(t.business_date, r.business_date) AS business_date,
    COALESCE(t.occurred_at, r.occurred_at) AS occurred_at,
    COALESCE(t.rounding_amount, 0) AS rounding_amount,
    COALESCE(t.net_amount, 0) AS net_amount,
    COALESCE(t.status, r.status) AS transaction_status,
    t.posting_state          AS posting_state,
    l.expected_amount       AS expected_amount,
    l.declared_amount       AS declared_amount,
    l.diff_amount           AS diff_amount,
    l.diff_type             AS diff_type,
    l.tenant_id             AS tenant_id
FROM store_day_close_lines l
JOIN store_day_closes d
  ON d.id = l.store_day_close_id AND d.tenant_id = l.tenant_id
JOIN retail_payments p
  ON p.tender_type = l.tender_type
 AND p.status = 'registered'
 AND p.tenant_id = l.tenant_id
LEFT JOIN retail_transactions t
  ON t.id = p.transaction_id
 AND t.status = 'posted'
 AND t.store_id = d.store_id
 AND date(t.business_date) = date(d.business_date)
 AND t.tenant_id = l.tenant_id
 AND NOT (p.direction = 'out' AND p.retail_return_id IS NOT NULL)
LEFT JOIN retail_returns r
  ON r.id = p.retail_return_id
 AND p.direction = 'out'
 AND p.retail_return_id IS NOT NULL
 AND r.status = 'posted'
 AND r.store_id = d.store_id
 AND date(r.business_date) = date(d.business_date)
 AND r.tenant_id = l.tenant_id
WHERE (p.direction = 'out' AND p.retail_return_id IS NOT NULL AND r.id IS NOT NULL)
   OR (t.id IS NOT NULL)
""".strip()

REQUIRED_COLUMNS = {
    TABLE_HEAD: (
        'id', 'store_id', 'original_store_id', 'register_id', 'shift_id',
        'business_date', 'return_no', 'device_id', 'local_seq',
        'original_transaction_id', 'return_type', 'status',
        'refund_tender_mode', 'refund_total', 'approval_request_id',
        'exchange_transaction_id', 'reversal_of_return_id', 'is_offline',
        'occurred_at', 'submitted_at', 'operated_by_employee_id',
        'tenant_id', 'uid',
    ),
    TABLE_LINE: (
        'id', 'retail_return_id', 'line_no', 'original_line_id', 'item_id',
        'uom_id', 'quantity', 'unit_price', 'line_refund_amount',
        'tax_code_id', 'tax_amount', 'reason_code', 'inventory_disposition',
        'loyalty_reversal_ref', 'tenant_id', 'uid',
    ),
}

REQUIRED_INDEXES = {
    TABLE_HEAD: (
        'uq_retail_return_no', 'uq_retail_return_offline_key',
        'ix_retail_return_original_transaction', 'ix_retail_return_store_date',
        'ix_retail_return_status', 'ix_retail_return_original_store',
        'uq_retail_return_exchange_txn', 'uq_retail_return_reversal_of',
        'ix_retail_return_approval_request', 'idx_retail_returns_tenant',
        'ux_retail_returns_uid',
    ),
    TABLE_LINE: (
        'uq_retail_return_line_no', 'ix_retail_return_line_original',
        'ix_retail_return_line_item', 'idx_retail_return_lines_tenant',
        'ux_retail_return_lines_uid',
    ),
}

_BINDING_TABLES = ('role_permissions', 'permission_set_permissions')


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def _has_view(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='view' AND name=?",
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
    print('  + CREATE TABLE 2 张（含 %d 条索引）' % len(INDEX_SQLS))


def _rebuild_table(conn, table, create_sql, columns, extra_where=''):
    """SQLite 重建表：允许改 NOT NULL / 增删列。"""
    temp = '%s__v575' % table
    conn.execute('DROP TABLE IF EXISTS %s' % temp)
    conn.execute(create_sql.replace(
        'CREATE TABLE IF NOT EXISTS %s (' % table,
        'CREATE TABLE %s (' % temp, 1))
    cols = ', '.join('"%s"' % c for c in columns)
    conn.execute(
        'INSERT INTO %s (%s) SELECT %s FROM %s%s'
        % (temp, cols, cols, table, extra_where))
    conn.execute('DROP TABLE %s' % table)
    conn.execute('ALTER TABLE %s RENAME TO %s' % (temp, table))


def _do_alter_payments(conn):
    if not _has_table(conn, 'retail_payments'):
        print('  - [SKIP] retail_payments 不存在，跳过 ALTER')
        return
    columns = _column_names(conn, 'retail_payments')
    if 'retail_return_id' not in columns:
        copy_cols = [c for c in (
            'created_at', 'created_by', 'updated_by', 'id', 'transaction_id',
            'line_no', 'direction', 'tender_type', 'amount', 'external_ref',
            'status', 'authorized_at', 'captured_at', 'original_payment_id',
            'tenant_id', 'uid',
        ) if c in columns]
        _rebuild_table(conn, 'retail_payments', PAYMENTS_V575_SQL, copy_cols)
        print('  + ALTER retail_payments（重建：transaction_id 可空 + retail_return_id）')
    else:
        print('  - [SKIP] retail_payments 已含 retail_return_id')
    for sql in PAYMENT_INDEX_SQLS:
        conn.execute(sql)
    for sql in TRIGGER_SQLS:
        conn.execute(sql)


def _do_alter_simple(conn, table, column, column_sql):
    if not _has_table(conn, table):
        print('  - [SKIP] %s 不存在，跳过 ALTER' % table)
        return
    if column in _column_names(conn, table):
        print('  - [SKIP] %s 已含 %s' % (table, column))
        return
    conn.execute('ALTER TABLE %s ADD COLUMN %s' % (table, column_sql))
    print('  + ALTER %s ADD COLUMN %s' % (table, column))


def _do_alter(conn):
    _do_alter_payments(conn)
    _do_alter_simple(conn, 'items', 'is_returnable',
                     'is_returnable INTEGER NOT NULL DEFAULT 1')
    _do_alter_simple(conn, 'store_profiles', 'return_window_days',
                     'return_window_days INTEGER NOT NULL DEFAULT 0')
    _do_alter_simple(conn, 'store_profiles', 'price_adjust_window_days',
                     'price_adjust_window_days INTEGER NOT NULL DEFAULT 0')


def _do_views(conn):
    for name, sql in (
            (VIEW_RETURNABLE, VIEW_RETURNABLE_SQL),
            (VIEW_PAYMENT_SUMMARY, VIEW_PAYMENT_SUMMARY_SQL),
            (VIEW_DAY_CLOSE_DETAIL, VIEW_DAY_CLOSE_DETAIL_SQL)):
        conn.execute('DROP VIEW IF EXISTS %s' % name)
        conn.execute('CREATE VIEW %s AS\n%s' % (name, sql))
        print('  + CREATE VIEW %s' % name)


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
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))"
            % PARAM_TABLE,
            (code, name, domain, value_type, default_value, description,
             TENANT_ID))
        print('  + INSERT 参数 %s' % code)


def migrate_conn(conn):
    _do_tables(conn)
    _do_alter(conn)
    _do_enums(conn)
    _do_permissions(conn)
    _do_params(conn)
    _do_views(conn)
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v575] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v575] 开始: 零售 R5 退货换货')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v575] 迁移提交完成')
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
        # ALTER 三表
        if _has_table(conn, 'retail_payments'):
            cols = set(_column_names(conn, 'retail_payments'))
            if 'retail_return_id' not in cols:
                problems.append('retail_payments 缺列 retail_return_id')
            if 'ix_retail_payment_retail_return' not in set(
                    _index_names(conn, 'retail_payments')):
                problems.append('retail_payments 缺索引 ix_retail_payment_retail_return')
        else:
            problems.append('缺表 retail_payments')
        if _has_table(conn, 'items'):
            if 'is_returnable' not in set(_column_names(conn, 'items')):
                problems.append('items 缺列 is_returnable')
        else:
            problems.append('缺表 items')
        if _has_table(conn, 'store_profiles'):
            cols = set(_column_names(conn, 'store_profiles'))
            for col in ('return_window_days', 'price_adjust_window_days'):
                if col not in cols:
                    problems.append('store_profiles 缺列 %s' % col)
        else:
            problems.append('缺表 store_profiles')
        for name in TRIGGER_NAMES:
            if not conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=?",
                    (name,)).fetchone():
                problems.append('缺触发器 %s' % name)
        for name in (VIEW_RETURNABLE, VIEW_PAYMENT_SUMMARY, VIEW_DAY_CLOSE_DETAIL):
            if not _has_view(conn, name):
                problems.append('缺视图 %s' % name)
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
        if _has_table(conn, PARAM_TABLE):
            for code, _, _, _, _, _ in PARAMS:
                if not conn.execute(
                        'SELECT 1 FROM %s WHERE tenant_id=? AND code=?'
                        % PARAM_TABLE, (TENANT_ID, code)).fetchone():
                    problems.append('缺控制参数: %s' % code)
        if problems:
            print('[v575 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v575 verify] OK: 2 张新表 / 3 表 ALTER / 2 触发器 / 4 枚举 / 8 权限码 / '
              '4 参数 / 2 视图')
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v575 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for name in (VIEW_PAYMENT_SUMMARY, VIEW_RETURNABLE,
                     VIEW_DAY_CLOSE_DETAIL):
            conn.execute('DROP VIEW IF EXISTS %s' % name)
        for name in TRIGGER_NAMES:
            conn.execute('DROP TRIGGER IF EXISTS %s' % name)
        if _has_table(conn, 'retail_payments') and \
                'retail_return_id' in _column_names(conn, 'retail_payments'):
            # 回滚前清掉 R5 out 行（transaction_id 为空 / 挂退货单）
            conn.execute(
                "DELETE FROM retail_payments "
                "WHERE transaction_id IS NULL OR retail_return_id IS NOT NULL")
            copy_cols = [c for c in (
                'created_at', 'created_by', 'updated_by', 'id', 'transaction_id',
                'line_no', 'direction', 'tender_type', 'amount', 'external_ref',
                'status', 'authorized_at', 'captured_at', 'original_payment_id',
                'tenant_id', 'uid',
            ) if c in _column_names(conn, 'retail_payments')]
            _rebuild_table(conn, 'retail_payments', PAYMENTS_ROLLBACK_SQL,
                           copy_cols)
            for sql in PAYMENT_INDEX_SQLS:
                if 'retail_return_id' in sql:
                    continue
                conn.execute(sql)
        for table in (TABLE_LINE, TABLE_HEAD):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
        for table, column in (('items', 'is_returnable'),
                              ('store_profiles', 'return_window_days'),
                              ('store_profiles', 'price_adjust_window_days')):
            if _has_table(conn, table) and column in _column_names(conn, table):
                try:
                    conn.execute('ALTER TABLE %s DROP COLUMN %s'
                                 % (table, column))
                except sqlite3.OperationalError:
                    pass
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
        if _has_table(conn, PARAM_TABLE):
            for code, _, _, _, _, _ in PARAMS:
                row = conn.execute(
                    'SELECT id FROM %s WHERE tenant_id=? AND code=?'
                    % PARAM_TABLE, (TENANT_ID, code)).fetchone()
                if not row:
                    continue
                if _has_table(conn, PARAM_VALUE_TABLE):
                    conn.execute(
                        'DELETE FROM %s WHERE control_parameter_id=?'
                        % PARAM_VALUE_TABLE, (row[0],))
                conn.execute('DELETE FROM %s WHERE id=?' % PARAM_TABLE,
                             (row[0],))
        # 还原 R6 日结下钻视图（v570 形态）
        try:
            from meta.migrations import v570__retail_day_close as _v570

            conn.execute('CREATE VIEW IF NOT EXISTS %s AS\n%s'
                         % (VIEW_DAY_CLOSE_DETAIL, _v570.VIEW_DETAIL_SQL))
        except Exception:  # noqa: BLE001 - 还原失败不阻塞回滚
            pass
        conn.commit()
        print('[v575 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
