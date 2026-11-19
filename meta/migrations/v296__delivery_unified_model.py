# -*- coding: utf-8 -*-
"""[v296 2026-11-19] 统一交付物理模型（阶段二 M1）

依据:
  docs/specs/spec-unified-delivery-2026-11-18.md §4.2 / §4.3 / §4.5
  docs/specs/spec-unified-delivery-phase2-2026-11-19/spec.md §3.1

范围:
  1. 建 deliveries / delivery_lines 两张物理表（统一交付头 / 行）。
  2. 旧表降级：transfer_shipments / transfer_shipment_lines 在确认为空后
     改为只读兼容视图（数据源 deliveries，doc_type='internal_transfer'）。
     非空则中止迁移（安全阀），避免吞掉其他会话的数据。
  3. type_definitions 扩 6 个交付类型配置列（milestone_flow + 5 个开关）。
  4. 种子 5 个交付类型（scope_bo='delivery'，code 即 deliveries.doc_type 小写语义值）。
  5. 重建 document_types 视图（带上新配置列）。

幂等:
  表 / 索引 / 视图 / 列 / 类型均先查后用，重复执行打印 [SKIP]。

回滚:
  DROP 两个兼容视图 → 重建旧的 transfer_shipments / transfer_shipment_lines 空表
  → DROP delivery_lines / deliveries → 删除 5 个种子类型行。
  配置列因 SQLite 不支持 DROP COLUMN 而保留（注释说明）。
"""

import json
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v296__delivery_unified_model'

DELIVERY_TABLE = 'deliveries'
DELIVERY_LINE_TABLE = 'delivery_lines'
OLD_HEADER = 'transfer_shipments'
OLD_LINE = 'transfer_shipment_lines'
DOC_TYPE = 'internal_transfer'

DELIVERY_DDL = """CREATE TABLE IF NOT EXISTS deliveries (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_no VARCHAR(40) NOT NULL UNIQUE,
    doc_type VARCHAR(32) NOT NULL,
    direction VARCHAR(10) NOT NULL,
    order_id INTEGER,
    order_no VARCHAR(40),
    from_party_id INTEGER,
    from_location_id INTEGER,
    to_party_id INTEGER,
    to_location_id INTEGER,
    to_address_text VARCHAR(200),
    carrier_name VARCHAR(80),
    tracking_no VARCHAR(80),
    waybill_no VARCHAR(40),
    asn_no VARCHAR(40),
    title_transfer_point VARCHAR(16) NOT NULL DEFAULT 'departure',
    planned_date DATE,
    shipped_at DATETIME,
    arrived_at DATETIME,
    posted_at DATETIME,
    posted_out_at DATETIME,
    posted_in_at DATETIME,
    pod_ref VARCHAR(200),
    pod_received_at DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    org_id INTEGER,
    purchase_org_id INTEGER,
    project_id INTEGER,
    source_doc_type VARCHAR(32),
    source_doc_id INTEGER,
    source_doc_no VARCHAR(40),
    reversal_of_id INTEGER,
    reversed_at DATETIME,
    reversal_reason VARCHAR(200),
    reason_code VARCHAR(32),
    received_by VARCHAR(40),
    linked_delivery_id INTEGER,
    remark TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    CHECK (direction IN ('outbound', 'inbound', 'internal')),
    CHECK (status IN ('draft', 'released', 'shipped', 'arrived',
                      'posted', 'closed', 'reversed', 'cancelled'))
)"""

DELIVERY_LINE_DDL = """CREATE TABLE IF NOT EXISTS delivery_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    schedule_id INTEGER,
    order_line_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    planned_qty REAL NOT NULL DEFAULT 0,
    shipped_qty REAL,
    arrived_qty REAL,
    posted_qty REAL,
    rejected_qty REAL,
    rejection_reason_code VARCHAR(32),
    rejection_disposition VARCHAR(32),
    lot_no VARCHAR(60),
    serial_no VARCHAR(60),
    hu_no VARCHAR(60),
    hu_type VARCHAR(32),
    putaway_location_id INTEGER,
    reversal_of_line_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (delivery_id) REFERENCES deliveries(id) ON DELETE CASCADE,
    UNIQUE (delivery_id, line_no),
    CHECK (planned_qty >= 0)
)"""

INDEXES = (
    ('uq_delivery_no',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_no '
     'ON deliveries(delivery_no)'),
    ('idx_delivery_type_status',
     'CREATE INDEX IF NOT EXISTS idx_delivery_type_status '
     'ON deliveries(doc_type, status)'),
    ('idx_delivery_order',
     'CREATE INDEX IF NOT EXISTS idx_delivery_order ON deliveries(order_id)'),
    ('idx_delivery_planned_date',
     'CREATE INDEX IF NOT EXISTS idx_delivery_planned_date '
     'ON deliveries(planned_date)'),
    ('idx_delivery_line_delivery',
     'CREATE INDEX IF NOT EXISTS idx_delivery_line_delivery '
     'ON delivery_lines(delivery_id)'),
    ('idx_delivery_line_order_line',
     'CREATE INDEX IF NOT EXISTS idx_delivery_line_order_line '
     'ON delivery_lines(order_line_id)'),
)

HEADER_VIEW_SQL = """CREATE VIEW IF NOT EXISTS transfer_shipments AS
SELECT id,
       delivery_no AS shipment_no,
       order_id AS transfer_order_id,
       COALESCE(shipped_at, planned_date) AS ship_date,
       carrier_name,
       waybill_no,
       status,
       remark,
       created_at,
       updated_at
FROM deliveries
WHERE doc_type = 'internal_transfer'"""

LINE_VIEW_SQL = """CREATE VIEW IF NOT EXISTS transfer_shipment_lines AS
SELECT l.id,
       l.delivery_id AS transfer_shipment_id,
       l.line_no,
       l.order_line_id AS transfer_order_line_id,
       l.planned_qty AS qty,
       l.remark,
       l.created_at,
       l.updated_at
FROM delivery_lines l
WHERE l.delivery_id IN (
    SELECT id FROM deliveries WHERE doc_type = 'internal_transfer')"""

#: 旧表 DDL（回滚用，与 v193 一致）
OLD_HEADER_DDL = """CREATE TABLE IF NOT EXISTS transfer_shipments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shipment_no VARCHAR(30) NOT NULL UNIQUE,
    transfer_order_id INTEGER NOT NULL,
    ship_date DATETIME NOT NULL,
    carrier_name VARCHAR(100),
    waybill_no VARCHAR(50),
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    CHECK (status IN ('draft', 'posted', 'cancelled'))
)"""

OLD_LINE_DDL = """CREATE TABLE IF NOT EXISTS transfer_shipment_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transfer_shipment_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    transfer_order_line_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    UNIQUE (transfer_shipment_id, line_no),
    CHECK (qty > 0)
)"""

TYPE_CONFIG_COLUMNS = (
    ('milestone_flow', 'TEXT'),
    ('asn_required', 'INTEGER DEFAULT 0'),
    ('pod_required', 'INTEGER DEFAULT 0'),
    ('rejection_enabled', 'INTEGER DEFAULT 0'),
    ('carrier_required', 'INTEGER DEFAULT 0'),
    ('putaway_required', 'INTEGER DEFAULT 0'),
)

#: (code, name, category, milestone_flow, asn, pod, reject, carrier, putaway, desc)
DELIVERY_TYPES = (
    ('sales_delivery', '销售出库', 'standard', 'released→shipped→arrived',
     0, 0, 0, 1, 0, '销售订单出库交付：下达 → 发运 → 到达签收'),
    ('purchase_delivery', '采购入库', 'standard', 'arrived→posted',
     1, 0, 1, 0, 1, '采购订单入库交付：到达 → 过账（含 ASN / 拒收 / 上架）'),
    ('internal_transfer', '内部调拨', 'standard', 'shipped→arrived',
     0, 0, 0, 0, 0, '内部调拨交付：发运 → 接收'),
    ('sales_return', '销售退货', 'return', 'arrived→posted',
     0, 0, 1, 0, 1, '客户退货入库：到达 → 过账（可拒收 / 需上架）'),
    ('purchase_return', '采购退货', 'return', 'released→shipped→posted',
     0, 0, 0, 0, 0, '退回供应商：下达 → 发运 → 过账'),
)

DOCUMENT_TYPES_VIEW_SQL = """CREATE VIEW document_types AS
SELECT id, code, name,
       document_category AS category,
       default_type_id AS default_line_type_id,
       number_sequence_id,
       status, description, created_at, scope_bo,
       milestone_flow, asn_required, pod_required, rejection_enabled,
       carrier_required, putaway_required
FROM type_definitions
WHERE level = 'header'"""


def _object_type(conn: sqlite3.Connection, name: str):
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return row[0] if row else None


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return _object_type(conn, name) == 'table'


def _view_exists(conn: sqlite3.Connection, name: str) -> bool:
    return _object_type(conn, name) == 'view'


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {r[1] for r in conn.execute(
        'PRAGMA table_info(%s)' % table).fetchall()}


def _index_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name=?",
        (name,)).fetchone() is not None


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute('SELECT count(1) FROM %s' % table).fetchone()[0])


def _do_tables(conn: sqlite3.Connection) -> None:
    for name, ddl in ((DELIVERY_TABLE, DELIVERY_DDL),
                      (DELIVERY_LINE_TABLE, DELIVERY_LINE_DDL)):
        if _table_exists(conn, name):
            print('  - [SKIP] 表 %s 已存在' % name)
        else:
            conn.execute(ddl)
            print('  - [CREATE] 表 %s' % name)


def _do_indexes(conn: sqlite3.Connection) -> None:
    for name, sql in INDEXES:
        if _index_exists(conn, name):
            print('  - [SKIP] 索引 %s 已存在' % name)
        else:
            conn.execute(sql)
            print('  - [ADD] 索引 %s' % name)


def _demote_old_tables(conn: sqlite3.Connection) -> None:
    """旧表降级为兼容视图；非空表直接中止。"""
    for table in (OLD_LINE, OLD_HEADER):
        if _table_exists(conn, table):
            rows = _count(conn, table)
            if rows:
                raise RuntimeError(
                    '旧表 %s 有 %d 行数据，拒绝降级为视图（请先人工确认）'
                    % (table, rows))
            conn.execute('DROP TABLE %s' % table)
            print('  - [DROP] 空表 %s' % table)
        elif _view_exists(conn, table):
            print('  - [SKIP] %s 已是视图' % table)

    conn.execute('DROP VIEW IF EXISTS %s' % OLD_LINE)
    conn.execute(LINE_VIEW_SQL)
    print('  - [CREATE] 兼容视图 %s' % OLD_LINE)

    conn.execute('DROP VIEW IF EXISTS %s' % OLD_HEADER)
    conn.execute(HEADER_VIEW_SQL)
    print('  - [CREATE] 兼容视图 %s' % OLD_HEADER)


def _do_type_columns(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'type_definitions'):
        print('  - type_definitions 表不存在，跳过配置列')
        return
    have = _columns(conn, 'type_definitions')
    for name, ddl in TYPE_CONFIG_COLUMNS:
        if name in have:
            print('  - [SKIP] 列 type_definitions.%s 已存在' % name)
            continue
        conn.execute('ALTER TABLE type_definitions ADD COLUMN %s %s' % (name, ddl))
        print('  - [ADD] 列 type_definitions.%s' % name)


def _seed_delivery_types(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'type_definitions'):
        return
    now = conn.execute("SELECT datetime('now')").fetchone()[0]
    for (code, name, category, flow, asn, pod, reject, carrier, putaway,
         desc) in DELIVERY_TYPES:
        row = conn.execute(
            'SELECT id FROM type_definitions '
            'WHERE scope_bo = ? AND level = ? AND code = ?',
            ('delivery', 'header', code)).fetchone()
        if row:
            print('  - [SKIP] 类型 delivery/%s 已存在 (id=%s)' % (code, row[0]))
            continue
        conn.execute(
            'INSERT INTO type_definitions '
            '(code, name, scope_bo, level, document_category, status, '
            ' description, created_at, milestone_flow, asn_required, '
            ' pod_required, rejection_enabled, carrier_required, putaway_required) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (code, name, 'delivery', 'header', category, 'active', desc, now,
             flow, asn, pod, reject, carrier, putaway))
        print('  - [NEW] 类型 delivery/%s' % code)


def _refresh_document_types_view(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'type_definitions'):
        return
    if _view_exists(conn, 'document_types'):
        conn.execute('DROP VIEW document_types')
        print('  - [DROP] 视图 document_types（重建以带上配置列）')
    conn.execute(DOCUMENT_TYPES_VIEW_SQL)
    print('  - [CREATE] 视图 document_types（含 6 个配置列）')


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v296] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v296] 开始: 统一交付物理模型（M1）')
        conn.execute('PRAGMA foreign_keys = OFF')
        _do_tables(conn)
        _do_indexes(conn)
        _demote_old_tables(conn)
        _do_type_columns(conn)
        _seed_delivery_types(conn)
        _refresh_document_types_view(conn)
        conn.commit()
        print('  - [DONE] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v296] 失败: %s' % e)
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v296 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        for table in (DELIVERY_TABLE, DELIVERY_LINE_TABLE):
            if not _table_exists(conn, table):
                print('[v296 verify] FAIL: 缺表 %s' % table)
                ok = False
        header_cols = _columns(conn, DELIVERY_TABLE)
        for col in ('delivery_no', 'doc_type', 'direction', 'order_id',
                    'planned_date', 'shipped_at', 'posted_out_at', 'status'):
            if col not in header_cols:
                print('[v296 verify] FAIL: deliveries 缺列 %s' % col)
                ok = False
        line_cols = _columns(conn, DELIVERY_LINE_TABLE)
        for col in ('delivery_id', 'line_no', 'order_line_id', 'item_id',
                    'uom_id', 'planned_qty', 'status'):
            if col not in line_cols:
                print('[v296 verify] FAIL: delivery_lines 缺列 %s' % col)
                ok = False

        for name, _sql in INDEXES:
            if not _index_exists(conn, name):
                print('[v296 verify] FAIL: 缺索引 %s' % name)
                ok = False

        for view in (OLD_HEADER, OLD_LINE):
            if not _view_exists(conn, view):
                print('[v296 verify] FAIL: %s 不是视图' % view)
                ok = False

        if _table_exists(conn, 'type_definitions'):
            cfg_cols = _columns(conn, 'type_definitions')
            for name, _ddl in TYPE_CONFIG_COLUMNS:
                if name not in cfg_cols:
                    print('[v296 verify] FAIL: type_definitions 缺列 %s' % name)
                    ok = False
            for (code, _name, _cat, flow, _a, _p, _r, _c, _u, _d) \
                    in DELIVERY_TYPES:
                row = conn.execute(
                    'SELECT milestone_flow, status FROM type_definitions '
                    'WHERE scope_bo = ? AND level = ? AND code = ?',
                    ('delivery', 'header', code)).fetchone()
                if not row:
                    print('[v296 verify] FAIL: 缺交付类型 %s' % code)
                    ok = False
                    continue
                if row[0] != flow:
                    print('[v296 verify] FAIL: 类型 %s milestone_flow=%r'
                          % (code, row[0]))
                    ok = False
                if row[1] != 'active':
                    print('[v296 verify] FAIL: 类型 %s 未启用' % code)
                    ok = False

        if _view_exists(conn, 'document_types'):
            view_cols = _columns(conn, 'document_types')
            if 'milestone_flow' not in view_cols:
                print('[v296 verify] FAIL: document_types 视图缺 milestone_flow')
                ok = False
        else:
            print('[v296 verify] WARN: document_types 视图不存在（服务启动时由 YAML 重建）')

        if _table_exists(conn, DELIVERY_TABLE) and _view_exists(conn, OLD_HEADER):
            total = _count(conn, DELIVERY_TABLE)
            internal = conn.execute(
                'SELECT count(1) FROM deliveries WHERE doc_type = ?',
                (DOC_TYPE,)).fetchone()[0]
            compat = _count(conn, OLD_HEADER)
            print('[v296 verify] deliveries=%d internal=%d transfer_shipments=%d'
                  % (total, internal, compat))
            if internal != compat:
                print('[v296 verify] FAIL: 兼容视图条数不一致')
                ok = False

        print('[v296 verify] %s' % ('PASS' if ok else 'FAIL'))
        return ok
    finally:
        conn.close()


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v296 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v296 rollback] 开始')
        for view in (OLD_LINE, OLD_HEADER):
            if _view_exists(conn, view):
                conn.execute('DROP VIEW %s' % view)
                print('  - [DROP] 视图 %s' % view)

        conn.execute(OLD_LINE_DDL)
        conn.execute(OLD_HEADER_DDL)
        print('  - [CREATE] 旧表 %s / %s' % (OLD_HEADER, OLD_LINE))

        for table in (DELIVERY_LINE_TABLE, DELIVERY_TABLE):
            if _table_exists(conn, table):
                conn.execute('DROP TABLE %s' % table)
                print('  - [DROP] 表 %s' % table)

        if _table_exists(conn, 'type_definitions'):
            for (code, *_rest) in DELIVERY_TYPES:
                conn.execute(
                    'DELETE FROM type_definitions '
                    'WHERE scope_bo = ? AND level = ? AND code = ?',
                    ('delivery', 'header', code))
            print('  - [DROP] 5 个交付类型行（配置列保留，SQLite 不支持删列）')

        if _view_exists(conn, 'document_types'):
            conn.execute('DROP VIEW document_types')
            conn.execute(
                'CREATE VIEW document_types AS '
                'SELECT id, code, name, document_category AS category, '
                'default_type_id AS default_line_type_id, number_sequence_id, '
                "status, description, created_at, scope_bo "
                "FROM type_definitions WHERE level = 'header'")
            print('  - [RESTORE] document_types 视图（无配置列）')

        conn.commit()
        print('[v296 rollback] 完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v296 rollback] 失败: %s' % e)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)

    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    elif '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    else:
        if not migrate(db):
            sys.exit(1)
        sys.exit(0 if verify(db) else 1)
