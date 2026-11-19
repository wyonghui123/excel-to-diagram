# -*- coding: utf-8 -*-
"""[v277 2026-11-15] 销售合同对象骨架（合同头 + 合同行）

依据:
  docs/specs/spec-sales-contract-object-model-2026-11-15.md
  §3.1（合同头字段）/ §3.2（合同行字段）/ §5（状态机四态）

范围:
  1. 新建 sales_contracts（合同头，状态枚举 draft/active/closed/terminated）。
  2. 新建 sales_contract_lines（合同行，状态枚举 open/closed/cancelled）。
  3. 建 9 个索引（单号唯一 / 行号父子唯一 / 客户 / 状态 / 合同日期 /
     行父键 / 行物料 / 行单位 / 行税码）。
  4. 本迁移只建表加索引：不下推历史数据、不写 type_definitions 种子、
     不建菜单权限、不给 sales_orders / sales_order_lines 加合同外键列
     （后者留给独立迁移，spec §3.4）。

口径:
  DDL 与 meta/schemas/generated_schema.sql 逐字一致（由
  `python -m meta.tools.sync_schema --generate` 产出），避免 pre-commit
  schema-drift 门禁报漂移。

回滚:
  删 8 索引 + 删两张表（无被依赖的历史数据，可直接 DROP）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v277__sales_contract'

CONTRACT_TABLE = 'sales_contracts'
LINE_TABLE = 'sales_contract_lines'

CONTRACT_DDL = """
CREATE TABLE IF NOT EXISTS sales_contracts (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_no VARCHAR(30) NOT NULL,
    contract_title VARCHAR(200),
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER NOT NULL,
    org_id INTEGER NOT NULL,
    document_type_id INTEGER NOT NULL,
    contract_date DATETIME NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME NOT NULL,
    currency_id INTEGER NOT NULL,
    exchange_rate REAL,
    exchange_rate_type VARCHAR(20),
    exchange_rate_date DATETIME,
    payment_term_id INTEGER,
    net_amount REAL,
    tax_amount REAL,
    gross_amount REAL,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'closed', 'terminated')),
    approved_by INTEGER,
    approved_at DATETIME,
    terminated_reason VARCHAR(200),
    remark VARCHAR(500),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id)
)
"""

LINE_DDL = """
CREATE TABLE IF NOT EXISTS sales_contract_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    line_no VARCHAR(6) NOT NULL,
    line_type_id INTEGER NOT NULL,
    item_id INTEGER,
    description VARCHAR(200),
    uom_id INTEGER NOT NULL,
    contract_qty REAL NOT NULL,
    min_release_qty REAL DEFAULT 0,
    unit_price REAL,
    tax_code_id INTEGER,
    tax_rate_percent REAL,
    net_amount REAL,
    tax_amount REAL,
    gross_amount REAL,
    line_from DATETIME,
    line_to DATETIME,
    status VARCHAR(200) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'cancelled')),
    remark VARCHAR(500),
    FOREIGN KEY (contract_id) REFERENCES sales_contracts(id),
    FOREIGN KEY (line_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (tax_code_id) REFERENCES tax_codes(id)
)
"""

INDEXES = (
    ('uq_sales_contract_no',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_sales_contract_no '
     'ON sales_contracts(contract_no)'),
    ('idx_sales_contract_customer',
     'CREATE INDEX IF NOT EXISTS idx_sales_contract_customer '
     'ON sales_contracts(customer_account_id)'),
    ('idx_sales_contract_status',
     'CREATE INDEX IF NOT EXISTS idx_sales_contract_status '
     'ON sales_contracts(status)'),
    ('idx_sales_contracts_contract_date',
     'CREATE INDEX IF NOT EXISTS idx_sales_contracts_contract_date '
     'ON sales_contracts(contract_date)'),
    ('idx_sales_contract_lines_uom_id',
     'CREATE INDEX IF NOT EXISTS idx_sales_contract_lines_uom_id '
     'ON sales_contract_lines(uom_id)'),
    ('idx_sales_contract_lines_tax_code_id',
     'CREATE INDEX IF NOT EXISTS idx_sales_contract_lines_tax_code_id '
     'ON sales_contract_lines(tax_code_id)'),
    ('uq_sales_contract_line_no',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_sales_contract_line_no '
     'ON sales_contract_lines(contract_id, line_no)'),
    ('idx_sales_contract_line_contract',
     'CREATE INDEX IF NOT EXISTS idx_sales_contract_line_contract '
     'ON sales_contract_lines(contract_id)'),
    ('idx_sales_contract_line_item',
     'CREATE INDEX IF NOT EXISTS idx_sales_contract_line_item '
     'ON sales_contract_lines(item_id)'),
)


# --------------------------------------------------------------------- helpers

def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table]).fetchone()
    return row is not None


def _columns(conn, table):
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _index_names(conn):
    return {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index'")}


# ------------------------------------------------------------------- migrate

def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v277] 开始: 销售合同（合同头 + 合同行）')
    conn = _connect(db_path)
    try:
        for table, ddl in ((CONTRACT_TABLE, CONTRACT_DDL),
                           (LINE_TABLE, LINE_DDL)):
            if _table_exists(conn, table):
                print('[v277] SKIP: %s 已存在' % table)
            else:
                conn.execute(ddl)
                print('[v277] CREATE: %s' % table)
        for name, ddl in INDEXES:
            conn.execute(ddl)
            print('[v277] CREATE INDEX: %s' % name)
        conn.commit()
        print('[v277] 完成: sales_contracts / sales_contract_lines / 9 索引')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -------------------------------------------------------------------- verify

def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    problems = []
    conn = _connect(db_path)
    try:
        for table in (CONTRACT_TABLE, LINE_TABLE):
            if not _table_exists(conn, table):
                problems.append('缺少表 %s' % table)
        if _table_exists(conn, CONTRACT_TABLE):
            existing = _columns(conn, CONTRACT_TABLE)
            for column in ('contract_no', 'customer_account_id', 'sales_org_id',
                           'org_id', 'document_type_id', 'contract_date',
                           'effective_from', 'effective_to', 'currency_id',
                           'status', 'created_at', 'created_by'):
                if column not in existing:
                    problems.append('缺少列 %s.%s' % (CONTRACT_TABLE, column))
        if _table_exists(conn, LINE_TABLE):
            existing = _columns(conn, LINE_TABLE)
            for column in ('contract_id', 'line_no', 'line_type_id', 'uom_id',
                           'contract_qty', 'status', 'created_at',
                           'created_by'):
                if column not in existing:
                    problems.append('缺少列 %s.%s' % (LINE_TABLE, column))
        index_names = _index_names(conn)
        for name, _ddl in INDEXES:
            if name not in index_names:
                problems.append('缺少索引 %s' % name)
    finally:
        conn.close()

    if problems:
        for problem in problems:
            print('[v277] FAIL: %s' % problem)
        return False
    print('[v277] PASS: sales_contracts / sales_contract_lines / 9 索引齐备')
    return True


# ------------------------------------------------------------------- rollback

def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v277] 开始回滚: 删除合同行与合同头表及索引')
    conn = _connect(db_path)
    try:
        for name, _ddl in INDEXES:
            conn.execute('DROP INDEX IF EXISTS %s' % name)
            print('[v277] DROP INDEX: %s' % name)
        for table in (LINE_TABLE, CONTRACT_TABLE):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
            print('[v277] DROP TABLE: %s' % table)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    migrate(Path(target))
    verify(Path(target))