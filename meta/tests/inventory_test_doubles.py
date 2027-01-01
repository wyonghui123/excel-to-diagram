# -*- coding: utf-8 -*-
"""库存测试替身：内存 SQLite + DataSource 形状 + INV-1 种子。

只供 meta/tests/test_inventory_*.py 与桥接测试使用；不触碰真实库。
DDL 与种子直接复用 v201 迁移常量，避免测试与迁移漂移。
DataSource 替身本体在 meta/tests/shared/mocks.py::MemDataSource，本模块以 `MemDS` 别名复用。
"""

import io
import sqlite3
from contextlib import redirect_stdout

from meta.migrations.v201__inventory_foundation import (
    BAL_TABLE, INDEXES, NUMBER_SEQUENCE, TABLES, TRANSACTION_TYPES, TX_TABLE,
    TYPES_TABLE,
)
from meta.migrations.v205__inventory_segment_reservation import (
    apply_segment_schema,
)
from meta.migrations.v395__subcontract_operation_enum_extend import (
    apply_custodian_schema,
)
from meta.migrations.v218__reservation_closed_status import (
    apply_closed_status,
)
from meta.migrations.v224__inventory_balance_received_date import (
    apply_column as apply_received_date_column,
)
from meta.tests.shared.mocks import MemDataSource as MemDS

ORG_ID = 1
OTHER_ORG_ID = 2
LOCATION_ID = 7
OTHER_LOCATION_ID = 8
ITEM_ID = 900
UOM_ID = 3
BATCH_ID = 11

SCHEMA = """
CREATE TABLE orgs (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    status TEXT DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE org_functions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER,
    function_type TEXT,
    status TEXT DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE locations (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    status TEXT DEFAULT 'active',
    org_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    status TEXT DEFAULT 'active',
    batch_tracked INTEGER DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE uoms (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    status TEXT DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_no TEXT NOT NULL,
    item_id INTEGER NOT NULL,
    org_id INTEGER NOT NULL,
    status TEXT DEFAULT 'planned',
    quality_status TEXT DEFAULT 'unrestricted',
    source TEXT,
    qty REAL,
    qty_uom_id INTEGER,
    produced_at TEXT,
    production_date TEXT,
    expiry_date TEXT,
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (item_id, org_id, batch_no)
);
CREATE TABLE number_sequences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT,
    pattern TEXT,
    scope_fields TEXT,
    date_field TEXT,
    start_value INTEGER,
    on_exhaust TEXT,
    preview TEXT,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT,
    domain TEXT,
    value_type TEXT,
    target_bo TEXT,
    default_value TEXT,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE control_parameter_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    control_parameter_id INTEGER,
    value TEXT,
    org_id INTEGER,
    document_type_id INTEGER,
    item_group_id INTEGER,
    specificity_rank INTEGER,
    status TEXT DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


def _build_template(conn):
    conn.executescript(SCHEMA)
    _install_tables(conn)
    _seed_types(conn)
    _seed_sequence(conn)
    conn.commit()


def build_db():
    """每次返回独立内存库；结构+固定种子只在进程内建一次，靠 backup 复制。

    原实现每个用例都重跑 4 个迁移的打补丁逻辑（实测 24ms/次 → 0.1ms）。
    """
    from meta.tests.shared.db_schema import memory_template_conn
    return memory_template_conn('inventory_doubles', _build_template)


def _columns(conn, table):
    from meta.tests.shared.db_introspection import table_columns
    return table_columns(conn, table)


def _table_exists(conn, table):
    from meta.tests.shared.db_introspection import table_exists
    return table_exists(conn, table)


def ensure_tenant_columns(conn, tables):
    """为租户表补齐 tenant_id（对齐生产 schema，供 PG 严格模式使用）。"""
    from meta.core.tenancy import classify_table
    for table in tables:
        if (classify_table(table) == 'tenant'
                and 'tenant_id' not in _columns(conn, table)):
            conn.execute(
                'ALTER TABLE %s ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1'
                % table)


#: 与 YAML / 生成快照对齐的列类型覆盖（v201 历史 DDL 不动，替身按当前口径建表）
_DDL_OVERRIDES = (
    (TX_TABLE, 'source_doc_id INTEGER NOT NULL',
     'source_doc_id VARCHAR(200) NOT NULL'),
    (TX_TABLE, 'source_line_id INTEGER NOT NULL',
     'source_line_id VARCHAR(200) NOT NULL'),
)


def _align_ddl(table, ddl):
    for target, old, new in _DDL_OVERRIDES:
        if table == target and old in ddl:
            ddl = ddl.replace(old, new)
    return ddl


def _install_tables(conn):
    for table, ddl in TABLES:
        if not _table_exists(conn, table):
            conn.execute(_align_ddl(table, ddl))
    for name, _table, ddl in INDEXES:
        conn.execute(ddl)
    # INV-2：段列 / 预留表 / 线索表 / 余额新唯一键（与 v205 单一 DDL 来源）
    # v395：custodian 列 + supplier_custody 枚举 + 余额唯一键 11 列（与过账 ON CONFLICT 对齐）
    with redirect_stdout(io.StringIO()):
        apply_segment_schema(conn)
        apply_closed_status(conn)
        apply_received_date_column(conn)
        apply_custodian_schema(conn)
    ensure_tenant_columns(conn, [name for name, _ddl in TABLES] + [
        'inventory_reservations', 'demand_trace_links',
        'orgs', 'org_functions', 'locations', 'items', 'uoms', 'batches',
        'number_sequences', 'control_parameter_defs',
        'control_parameter_values'])


def _seed_types(conn):
    if not _table_exists(conn, TYPES_TABLE):
        return
    for code, name, category, direction, affects, sort_order, desc in \
            TRANSACTION_TYPES:
        if conn.execute(
                'SELECT 1 FROM %s WHERE code=?' % TYPES_TABLE,
                [code]).fetchone():
            continue
        conn.execute(
            "INSERT INTO %s (code, name, category, direction, affects_on_hand, "
            "status, sort_order, description, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))"
            % TYPES_TABLE,
            [code, name, category, direction, affects, sort_order, desc])


def _seed_sequence(conn):
    if conn.execute(
            'SELECT 1 FROM number_sequences WHERE code=?',
            [NUMBER_SEQUENCE[0]]).fetchone():
        return
    values = {
        'code': NUMBER_SEQUENCE[0],
        'name': NUMBER_SEQUENCE[1],
        'pattern': NUMBER_SEQUENCE[2],
        'scope_fields': None,
        'date_field': NUMBER_SEQUENCE[3],
        'start_value': NUMBER_SEQUENCE[4],
        'on_exhaust': NUMBER_SEQUENCE[5],
        'status': 'active',
        'description': NUMBER_SEQUENCE[6],
    }
    cols = _columns(conn, 'number_sequences')
    row = {k: v for k, v in values.items() if k in cols}
    keys = list(row)
    conn.execute(
        'INSERT INTO number_sequences (%s) VALUES (%s)'
        % (', '.join(keys), ', '.join('?' * len(keys))),
        [row[k] for k in keys])


def seed_wo_issue_types(conn):
    """B1（v513）：补齐工单领/退料（ISSUE_TO_WO / RETURN_FROM_WO）与委外移动类型。

    v201 种子只含 RCV_PO / RCV_TO / ISSUE_TO_SHIP / OPENING / REVERSAL；
    工单领料事实化依赖 v397（委外 4 码）与 v513（RETURN_FROM_WO）。
    """
    from meta.migrations.v397__subcontract_transaction_types import (
        TRANSACTION_TYPES as SUB_TYPES,
    )
    from meta.migrations.v513__work_order_component_issue_projection import (
        TRANSACTION_TYPES as WO_TYPES,
    )
    rows = (
        ('ISSUE_TO_WO', '工单领料', 'issue', 'out', 1, 60,
         '工单组件手工领料；source_doc_type=work_order_component'),
    ) + tuple(SUB_TYPES) + tuple(WO_TYPES)
    for code, name, category, direction, affects, order, desc in rows:
        if conn.execute(
                'SELECT 1 FROM inventory_transaction_types WHERE code=?',
                [code]).fetchone():
            continue
        conn.execute(
            'INSERT INTO inventory_transaction_types '
            '(code, name, category, direction, affects_on_hand, '
            "status, sort_order, description, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))",
            [code, name, category, direction, affects, order, desc])
    conn.commit()


def set_param(conn, code, value='0', def_id=None):
    cols = _columns(conn, 'control_parameter_defs')
    if conn.execute(
            'SELECT 1 FROM control_parameter_defs WHERE code=?',
            [code]).fetchone():
        if 'value_type' in cols:
            conn.execute(
                'UPDATE control_parameter_defs SET default_value=?, '
                "value_type='bool' WHERE code=?", [str(value), code])
        else:
            conn.execute(
                'UPDATE control_parameter_defs SET default_value=? WHERE code=?',
                [str(value), code])
        return
    if def_id is None:
        if 'value_type' in cols:
            conn.execute(
                'INSERT INTO control_parameter_defs '
                '(code, default_value, status, value_type) VALUES (?, ?, ?, ?)',
                [code, str(value), 'active', 'bool'])
        else:
            conn.execute(
                'INSERT INTO control_parameter_defs '
                '(code, default_value, status) VALUES (?, ?, ?)',
                [code, str(value), 'active'])
    elif 'value_type' in cols:
        conn.execute(
            'INSERT INTO control_parameter_defs '
            '(id, code, default_value, status, value_type) VALUES (?, ?, ?, ?, ?)',
            [def_id, code, str(value), 'active', 'bool'])
    else:
        conn.execute(
            'INSERT INTO control_parameter_defs '
            '(id, code, default_value, status) VALUES (?, ?, ?, ?)',
            [def_id, code, str(value), 'active'])


def enable_posting(conn, enabled=True):
    set_param(conn, 'inventory_posting_enabled', '1' if enabled else '0')
    conn.commit()


def set_allow_negative(conn, enabled=False):
    set_param(conn, 'inventory_allow_negative', '1' if enabled else '0')
    conn.commit()


def seed(conn=None, allow_negative=False):
    conn = conn or build_db()
    conn.execute(
        'INSERT OR IGNORE INTO orgs (id, code, name, status) VALUES (?, ?, ?, ?)',
        [ORG_ID, 'ORG1', '库存组织1', 'active'])
    conn.execute(
        'INSERT OR IGNORE INTO orgs (id, code, name, status) VALUES (?, ?, ?, ?)',
        [OTHER_ORG_ID, 'ORG2', '库存组织2', 'active'])
    conn.execute(
        'INSERT OR IGNORE INTO org_functions (org_id, function_type, status) '
        "VALUES (?, 'inventory', 'active')", [ORG_ID])
    conn.execute(
        'INSERT OR IGNORE INTO org_functions (org_id, function_type, status) '
        "VALUES (?, 'inventory', 'active')", [OTHER_ORG_ID])
    if 'default_inventory_location_id' not in _columns(conn, 'orgs'):
        conn.execute(
            'ALTER TABLE orgs ADD COLUMN default_inventory_location_id INTEGER')
    conn.execute(
        'UPDATE orgs SET default_inventory_location_id = ? WHERE id = ?',
        [LOCATION_ID, ORG_ID])
    conn.execute(
        'INSERT OR IGNORE INTO locations (id, code, name, status, org_id) '
        'VALUES (?, ?, ?, ?, ?)',
        [LOCATION_ID, 'LOC7', '库位7', 'active', ORG_ID])
    conn.execute(
        'INSERT OR IGNORE INTO locations (id, code, name, status, org_id) '
        'VALUES (?, ?, ?, ?, ?)',
        [OTHER_LOCATION_ID, 'LOC8', '库位8', 'active', OTHER_ORG_ID])
    item_cols = _columns(conn, 'items')
    if 'base_uom' not in item_cols:
        conn.execute('ALTER TABLE items ADD COLUMN base_uom INTEGER')
    if 'batch_tracked' not in item_cols:
        conn.execute(
            'ALTER TABLE items ADD COLUMN batch_tracked INTEGER DEFAULT 0')
    conn.execute(
        'INSERT OR IGNORE INTO items (id, code, name, status, base_uom) '
        'VALUES (?, ?, ?, ?, ?)',
        [ITEM_ID, 'ITEM900', '物料900', 'active', UOM_ID])
    conn.execute(
        'INSERT OR IGNORE INTO uoms (id, code, name, status) VALUES (?, ?, ?, ?)',
        [UOM_ID, 'UOM3', '单位3', 'active'])
    conn.execute(
        'INSERT OR IGNORE INTO batches (id, batch_no, item_id, org_id, '
        "quality_status) VALUES (?, 'B001', ?, ?, 'unrestricted')",
        [BATCH_ID, ITEM_ID, ORG_ID])
    set_param(conn, 'inventory_posting_enabled', '1')
    set_param(conn, 'inventory_allow_negative',
              '1' if allow_negative else '0')
    conn.commit()
    return conn


def mark_batch_tracked(conn, item_id):
    """把物料标记为批次管理（FR-05：批次管理物料过账必须带批次）。

    夹具中挂了批次记录 / 批次余额的物料需显式标记，否则 guard 会把
    分录上的 batch_id 归一为 None，按 batch=NULL 查余额导致误判负库存。
    默认不标记，保持 `seed()` 对非批次场景（过账单测）的语义。
    """
    if 'batch_tracked' not in _columns(conn, 'items'):
        conn.execute(
            'ALTER TABLE items ADD COLUMN batch_tracked INTEGER DEFAULT 0')
    conn.execute('UPDATE items SET batch_tracked = 1 WHERE id = ?', [item_id])
    conn.commit()


def posting_service(conn):
    from meta.services.inventory_posting_service import InventoryPostingService
    return InventoryPostingService(MemDS(conn))


def guard_service(conn):
    from meta.services.inventory_guard_service import InventoryGuardService
    return InventoryGuardService(MemDS(conn))


def install_inventory(conn, enable=True):
    """给既有测试替身（收货 / 调拨）补库存表、主数据列与参数。

    - orgs 补 default_inventory_location_id
    - items 补 base_uom（默认取 uom_id=3）
    - 建 batches（若缺）
    - 建 v201 三张库存表 + 索引 + 类型 + INV 序列 + 两个参数
    """
    if not _table_exists(conn, 'batches'):
        conn.execute(
            'CREATE TABLE batches (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'batch_no TEXT NOT NULL, item_id INTEGER NOT NULL, '
            'org_id INTEGER NOT NULL, '
            "quality_status TEXT DEFAULT 'unrestricted', "
            'source TEXT, qty REAL, qty_uom_id INTEGER, produced_at TEXT, '
            'production_date TEXT, expiry_date TEXT, created_at TEXT, '
            'updated_at TEXT, UNIQUE (item_id, org_id, batch_no))')
    if 'default_inventory_location_id' not in _columns(conn, 'orgs'):
        conn.execute(
            'ALTER TABLE orgs ADD COLUMN default_inventory_location_id INTEGER')
    if not _table_exists(conn, 'items'):
        conn.execute(
            'CREATE TABLE items (id INTEGER PRIMARY KEY, code TEXT, name TEXT, '
            'status TEXT DEFAULT \'active\', base_uom INTEGER, '
            'batch_tracked INTEGER DEFAULT 0)')
    if not _table_exists(conn, 'uoms'):
        conn.execute(
            'CREATE TABLE uoms (id INTEGER PRIMARY KEY, code TEXT, name TEXT, '
            'status TEXT DEFAULT \'active\')')
    if 'base_uom' not in _columns(conn, 'items'):
        conn.execute('ALTER TABLE items ADD COLUMN base_uom INTEGER')
    if 'batch_tracked' not in _columns(conn, 'items'):
        conn.execute(
            'ALTER TABLE items ADD COLUMN batch_tracked INTEGER DEFAULT 0')
    conn.execute('UPDATE items SET base_uom = 3 WHERE base_uom IS NULL')
    _install_tables(conn)
    _seed_types(conn)
    _seed_sequence(conn)
    set_param(conn, 'inventory_posting_enabled', '1' if enable else '0')
    set_param(conn, 'inventory_allow_negative', '0')
    conn.commit()
    return conn


# ----------------------------------------------------------------------
# [P1-a 2026-12-11] 库位用途（stocking_type）测试替身
#   raw SQL 集中在此（conftest 只扫描 test_*.py，替身模块不受限）
# ----------------------------------------------------------------------
def install_stocking_types(conn):
    """升级测试替身：locations 加 stocking_type 列 + 段×用途矩阵 42 行。"""
    import io
    from contextlib import redirect_stdout
    from meta.migrations import v519__stocking_type_policy as _v519
    if 'stocking_type' not in _columns(conn, 'locations'):
        conn.execute(
            "ALTER TABLE locations ADD COLUMN stocking_type VARCHAR(20) "
            "NOT NULL DEFAULT 'standard'")
    with redirect_stdout(io.StringIO()):
        _v519._create_policy_table(conn)
        _v519._seed_policy(conn)
    conn.commit()
    return conn


def set_location_stocking_type(conn, location_id, stocking_type):
    conn.execute('UPDATE locations SET stocking_type=? WHERE id=?',
                 [stocking_type, location_id])
    conn.commit()
    return conn


def stocking_availability_db(with_stocking=True):
    """可用量用途过滤专用内存库：4 个用途库位各一行余额。

    standard=10 / transit=5 / service_van=2 / line_side=1。
    ``with_stocking=False`` 时 locations 无 stocking_type（旧库口径）。
    """
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn()
    if with_stocking:
        conn.executescript(
            'CREATE TABLE locations (id INTEGER PRIMARY KEY, code TEXT, '
            '  stocking_type VARCHAR(20));'
            'CREATE TABLE inventory_balances ('
            '  id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER, '
            '  item_id INTEGER, location_id INTEGER, batch_id INTEGER, '
            '  stock_status TEXT, qty_on_hand REAL, qty_reserved REAL, '
            '  stock_segment_type TEXT, project_id INTEGER, '
            '  project_task_id INTEGER, sales_order_line_id INTEGER, '
            '  owner_party_id INTEGER, custodian_party_id INTEGER, '
            '  updated_at TEXT);')
        conn.executemany(
            'INSERT INTO locations (id, code, stocking_type) VALUES (?, ?, ?)',
            [(1, 'WH', 'standard'), (2, 'TR', 'transit'),
             (3, 'VAN', 'service_van'), (4, 'LINE', 'line_side')])
    else:
        conn.executescript(
            'CREATE TABLE locations (id INTEGER PRIMARY KEY, code TEXT);'
            'CREATE TABLE inventory_balances ('
            '  id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER, '
            '  item_id INTEGER, location_id INTEGER, batch_id INTEGER, '
            '  stock_status TEXT, qty_on_hand REAL, qty_reserved REAL, '
            '  stock_segment_type TEXT, project_id INTEGER, '
            '  project_task_id INTEGER, sales_order_line_id INTEGER, '
            '  owner_party_id INTEGER, custodian_party_id INTEGER, '
            '  updated_at TEXT);')
        conn.executemany(
            'INSERT INTO locations (id, code) VALUES (?, ?)',
            [(1, 'WH'), (2, 'TR'), (3, 'VAN'), (4, 'LINE')])
    conn.executemany(
        'INSERT INTO inventory_balances (org_id, item_id, location_id, '
        ' batch_id, stock_status, qty_on_hand, qty_reserved, '
        ' stock_segment_type, project_id, project_task_id, '
        ' sales_order_line_id, owner_party_id, custodian_party_id, '
        " updated_at) VALUES (?, ?, ?, NULL, 'unrestricted', ?, 0, "
        " 'owned', 0, 0, 0, 0, 0, '2026-12-11 00:00:00')",
        [(1, ITEM_ID, 1, 10.0), (1, ITEM_ID, 2, 5.0),
         (1, ITEM_ID, 3, 2.0), (1, ITEM_ID, 4, 1.0)])
    conn.commit()
    return conn


def stocking_migration_conn(tmp_path):
    """迁移 v519 专用库：locations（含 transit 库位）+ inventory_counts。"""
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn('stocking.db', tmp_path=tmp_path)
    conn.executescript(
        'CREATE TABLE locations (id INTEGER PRIMARY KEY, code TEXT, '
        '  location_type TEXT);'
        'CREATE TABLE inventory_counts (id INTEGER PRIMARY KEY, count_no TEXT);'
        "INSERT INTO locations (id, code, location_type) VALUES "
        "  (1, 'TR1', 'transit'), (2, 'WH1', 'warehouse');")
    conn.commit()
    return conn
