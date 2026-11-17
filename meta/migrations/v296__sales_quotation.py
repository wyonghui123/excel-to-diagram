# -*- coding: utf-8 -*-
"""[v296 2026-11-17] 销售报价单对象骨架（报价头 + 报价行）

依据:
  docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4
  §3.1（报价头字段）/ §3.2（报价行字段）/ §5（状态机七态）/ §10（迁移）

范围:
  1. 新建 sales_quotations（报价头，状态 draft/submitted/accepted/
     rejected/expired/revised/cancelled）。
  2. 新建 sales_quotation_lines（报价行，状态 open/closed/cancelled）。
  3. 建 8 个抬头索引 + 6 个行索引；含单号唯一、行号父子唯一、
     revised_from_id 唯一（一旧单至多一个新修订单）。
  4. 只建表加索引：不下推历史数据、不写类型/参数种子、不建菜单权限、
     不注册 doc_flow 边（报价不消耗数量池）。

口径:
  DDL 与 meta/schemas/generated_schema.sql 逐字一致（由
  `python -m meta.tools.sync_schema --generate` 产出），避免 schema-drift 门禁报漂移。

回滚:
  删 14 索引 + 删两张表（无被依赖的历史数据，可直接 DROP）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v296__sales_quotation'

QUOTE_TABLE = 'sales_quotations'
LINE_TABLE = 'sales_quotation_lines'

QUOTE_DDL = """
CREATE TABLE IF NOT EXISTS sales_quotations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quote_no VARCHAR(30) NOT NULL,
    document_type_id INTEGER NOT NULL,
    quote_date DATETIME NOT NULL,
    valid_from DATETIME,
    valid_to DATETIME NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'accepted', 'rejected', 'expired', 'revised', 'cancelled')),
    approval_status VARCHAR(200) NOT NULL DEFAULT 'not_required' CHECK (approval_status IN ('not_required', 'pending', 'approved', 'rejected')),
    customer_account_id INTEGER NOT NULL,
    contact_party_id INTEGER,
    salesperson_id INTEGER,
    territory_id INTEGER,
    org_id INTEGER NOT NULL,
    sales_org_id INTEGER NOT NULL,
    division_code VARCHAR(10),
    currency_id INTEGER NOT NULL,
    exchange_rate REAL NOT NULL DEFAULT 1,
    exchange_rate_type VARCHAR(20) CHECK (exchange_rate_type IN ('spot', 'corporate', 'user', 'fixed')),
    exchange_rate_date DATETIME,
    payment_term_id INTEGER,
    incoterm_code VARCHAR(10),
    project_id INTEGER,
    customer_reference_no VARCHAR(40),
    opportunity_id INTEGER,
    source_inquiry_no VARCHAR(40),
    price_date DATETIME,
    price_list_id INTEGER,
    pricing_procedure_id INTEGER,
    pricing_status VARCHAR(200) NOT NULL DEFAULT 'pending' CHECK (pricing_status IN ('pending', 'determined', 'manual', 'failed')),
    header_discount_percent REAL,
    header_surcharge_percent REAL,
    net_amount REAL NOT NULL DEFAULT 0,
    tax_amount REAL NOT NULL DEFAULT 0,
    gross_amount REAL NOT NULL DEFAULT 0,
    revision_no INTEGER NOT NULL DEFAULT 1,
    revised_from_id INTEGER,
    revised_at DATETIME,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (document_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (contact_party_id) REFERENCES parties(id),
    FOREIGN KEY (salesperson_id) REFERENCES salespersons(id),
    FOREIGN KEY (territory_id) REFERENCES territories(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (sales_org_id) REFERENCES orgs(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (payment_term_id) REFERENCES payment_terms(id),
    FOREIGN KEY (project_id) REFERENCES projects(id),
    FOREIGN KEY (price_list_id) REFERENCES rate_tables(id),
    FOREIGN KEY (pricing_procedure_id) REFERENCES calc_procedures(id),
    FOREIGN KEY (revised_from_id) REFERENCES sales_quotations(id)
)
"""

LINE_DDL = """
CREATE TABLE IF NOT EXISTS sales_quotation_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quote_id INTEGER NOT NULL,
    line_no VARCHAR(6) NOT NULL,
    line_type_id INTEGER NOT NULL,
    item_id INTEGER,
    description VARCHAR(500),
    qty REAL NOT NULL,
    uom_id INTEGER NOT NULL,
    unit_price REAL,
    net_amount REAL NOT NULL DEFAULT 0,
    tax_code_id INTEGER,
    tax_base_amount REAL,
    tax_rate_percent REAL,
    tax_amount REAL NOT NULL DEFAULT 0,
    gross_amount REAL NOT NULL DEFAULT 0,
    requested_date DATETIME,
    plant_location_id INTEGER,
    service_start_date DATETIME,
    service_end_date DATETIME,
    configuration_id INTEGER,
    parent_line_id INTEGER,
    price_transfer_mode VARCHAR(200) DEFAULT 'carry' CHECK (price_transfer_mode IN ('carry', 'recompute_amount', 'repricing')),
    price_source VARCHAR(200) CHECK (price_source IN ('rate_table', 'manual')),
    order_probability INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'cancelled')),
    created_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (quote_id) REFERENCES sales_quotations(id),
    FOREIGN KEY (line_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (tax_code_id) REFERENCES tax_codes(id),
    FOREIGN KEY (parent_line_id) REFERENCES sales_quotation_lines(id)
)
"""

INDEXES = (
    # 生成器为关系字段自动补的索引（与 generated_schema.sql 对齐）
    ('idx_sales_quotations_customer_account_id',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotations_customer_account_id '
     'ON sales_quotations(customer_account_id)'),
    ('idx_sales_quotations_salesperson_id',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotations_salesperson_id '
     'ON sales_quotations(salesperson_id)'),
    ('idx_sales_quotations_org_id',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotations_org_id '
     'ON sales_quotations(org_id)'),
    ('idx_sales_quotations_currency_id',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotations_currency_id '
     'ON sales_quotations(currency_id)'),
    ('idx_sales_quotations_payment_term_id',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotations_payment_term_id '
     'ON sales_quotations(payment_term_id)'),
    ('idx_sales_quotation_lines_uom_id',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotation_lines_uom_id '
     'ON sales_quotation_lines(uom_id)'),
    ('idx_sales_quotation_lines_tax_code_id',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotation_lines_tax_code_id '
     'ON sales_quotation_lines(tax_code_id)'),
    ('uidx_sales_quotation_no',
     'CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_quotation_no '
     'ON sales_quotations(quote_no)'),
    ('idx_sales_quotation_customer_date',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotation_customer_date '
     'ON sales_quotations(customer_account_id, quote_date)'),
    ('idx_sales_quotation_sales_org_date',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotation_sales_org_date '
     'ON sales_quotations(sales_org_id, quote_date)'),
    ('idx_sales_quotation_status',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotation_status '
     'ON sales_quotations(status)'),
    ('idx_sales_quotation_document_type',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotation_document_type '
     'ON sales_quotations(document_type_id)'),
    ('idx_sales_quotation_territory',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotation_territory '
     'ON sales_quotations(territory_id)'),
    ('idx_sales_quotation_project',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotation_project '
     'ON sales_quotations(project_id)'),
    ('uidx_sales_quotation_revised_from',
     'CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_quotation_revised_from '
     'ON sales_quotations(revised_from_id)'),
    ('uidx_sales_quotation_line_no',
     'CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_quotation_line_no '
     'ON sales_quotation_lines(quote_id, line_no)'),
    ('idx_sales_quotation_line_item',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotation_line_item '
     'ON sales_quotation_lines(item_id)'),
    ('idx_sales_quotation_line_quote_status',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotation_line_quote_status '
     'ON sales_quotation_lines(quote_id, status)'),
    ('idx_sales_quotation_line_parent',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotation_line_parent '
     'ON sales_quotation_lines(parent_line_id)'),
    ('idx_sales_quotation_line_configuration',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotation_line_configuration '
     'ON sales_quotation_lines(configuration_id)'),
    ('idx_sales_quotation_line_type',
     'CREATE INDEX IF NOT EXISTS idx_sales_quotation_line_type '
     'ON sales_quotation_lines(line_type_id)'),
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
    print('[v296] 开始: 销售报价单（报价头 + 报价行）')
    conn = _connect(db_path)
    try:
        for table, ddl in ((QUOTE_TABLE, QUOTE_DDL), (LINE_TABLE, LINE_DDL)):
            if _table_exists(conn, table):
                print('[v296] SKIP: %s 已存在' % table)
            else:
                conn.execute(ddl)
                print('[v296] CREATE: %s' % table)
        for name, ddl in INDEXES:
            conn.execute(ddl)
            print('[v296] CREATE INDEX: %s' % name)
        conn.commit()
        print('[v296] 完成: sales_quotations / sales_quotation_lines / 21 索引')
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
        for table in (QUOTE_TABLE, LINE_TABLE):
            if not _table_exists(conn, table):
                problems.append('缺少表 %s' % table)
        if _table_exists(conn, QUOTE_TABLE):
            existing = _columns(conn, QUOTE_TABLE)
            for column in ('quote_no', 'document_type_id', 'quote_date',
                           'valid_from', 'valid_to', 'status', 'approval_status',
                           'customer_account_id', 'sales_org_id', 'currency_id',
                           'exchange_rate', 'pricing_status', 'net_amount',
                           'tax_amount', 'gross_amount', 'revision_no',
                           'revised_from_id', 'created_at', 'created_by'):
                if column not in existing:
                    problems.append('缺少列 %s.%s' % (QUOTE_TABLE, column))
        if _table_exists(conn, LINE_TABLE):
            existing = _columns(conn, LINE_TABLE)
            for column in ('quote_id', 'line_no', 'line_type_id', 'item_id',
                           'qty', 'uom_id', 'unit_price', 'net_amount',
                           'tax_amount', 'gross_amount', 'price_transfer_mode',
                           'price_source', 'status', 'created_at', 'created_by'):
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
            print('[v296] FAIL: %s' % problem)
        return False
    print('[v296] PASS: sales_quotations / sales_quotation_lines / 21 索引齐备')
    return True


# ------------------------------------------------------------------- rollback

def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v296] 开始回滚: 删除报价行与报价头表及索引')
    conn = _connect(db_path)
    try:
        for name, _ddl in INDEXES:
            conn.execute('DROP INDEX IF EXISTS %s' % name)
            print('[v296] DROP INDEX: %s' % name)
        for table in (LINE_TABLE, QUOTE_TABLE):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
            print('[v296] DROP TABLE: %s' % table)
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
