# -*- coding: utf-8 -*-
"""v493 — 服务进度口径与验收金额（P5 / G-11）

依据:
  docs/specs/spec-oms-generic-fulfillment-execution-2026-12-10.md
  §12.7.6 / §13.8.2 P5 / §13.9.4 C14 / §13.9.6

范围:
  1. purchase_order_lines.service_progress_basis（默认 qty，枚举 qty/amount/percent）
  2. purchase_order_schedules
       · promised_qty 改为可空（金额 / 百分比口径下不填数量）
       · 新增 promised_amount（可空，金额口径必填）
       · 新增 promised_percent（可空，百分比口径必填）
     ⚠ SQLite 无法放宽 NOT NULL，这里按 12 步法重建表（建新表 → 拷数据 → 删旧表 → 改名 → 重建索引）。
  3. delivery_lines.accepted_amount（可空；金额口径验收必填，累计 ≤ service_value_limit）
     · receipt_lines 是 delivery_lines 的只读视图，视图定义变更不会自动生效，
       迁移内 DROP + CREATE 重建视图并投影 accepted_amount
  4. sla_coverage 权益覆盖（G-5）：labor / parts / freight 三类覆盖比例 + 覆盖额度上限
  5. 枚举字典：service_progress_basis

幂等 / 回滚:
  · 列已存在跳过；重建表通过 PRAGMA 判定（promised_qty 已可空且两列齐备即跳过）
  · 回滚：重建回 NOT NULL（NULL → 0），删除新增列与枚举
"""
import re
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import has_table, has_view

MIGRATION_NAME = 'v493__service_progress_payment'

TABLE = 'purchase_order_schedules'
TMP_TABLE = 'purchase_order_schedules__v493_new'

COLUMNS = (
    ('purchase_order_lines', 'service_progress_basis', "TEXT NOT NULL DEFAULT 'qty'"),
    ('delivery_lines', 'accepted_amount', 'REAL'),
    ('sla_coverages', 'labor_coverage_percent', 'REAL DEFAULT 100'),
    ('sla_coverages', 'parts_coverage_percent', 'REAL DEFAULT 100'),
    ('sla_coverages', 'freight_coverage_percent', 'REAL DEFAULT 100'),
    ('sla_coverages', 'coverage_limit_amount', 'REAL'),
)

ENUMS = (
    ('service_progress_basis', '服务进度口径', (
        ('qty', '按数量', 'qty'),
        ('amount', '按金额', 'amount'),
        ('percent', '按百分比', 'percent'),
    )),
)

ENUM_TYPE_IDS = tuple(item[0] for item in ENUMS)

#: 重建表时追加的两列（紧跟 promised_qty 之后）
NEW_SCHEDULE_COLUMNS = ('promised_amount', 'promised_percent')

RECEIPT_LINE_VIEW = 'receipt_lines'

#: receipt_lines 视图（含 accepted_amount 投影）；与 meta/schemas/receipt_line.yaml 对齐
_VIEW_SELECT = """SELECT l.id,
       l.delivery_id AS receipt_id,
       CAST(l.line_no AS TEXT) AS line_no,
       l.schedule_id,
       l.source_line_id,
       l.order_id,
       l.order_line_id,
       l.charge_basis,
       l.asset_category_code,
       l.capitalization_flag,
       l.asset_card_status,
       l.item_id,
       l.project_task_id,
       l.uom_id,
       COALESCE(l.arrived_qty, 0) AS qty_received,
       COALESCE(l.rejected_qty, 0) AS qty_rejected,
       l.accepted_amount AS accepted_amount,
       l.rejection_reason_code,
       l.rejection_disposition,
       l.work_order_operation_id,
       l.defect_type,
       l.lot_no,
       l.serial_no,
       l.hu_no,
       l.hu_type,
       l.putaway_location_id,
       l.status,
       l.reversal_of_line_id,
       l.created_at,
       l.updated_at,
       l.tenant_id
FROM delivery_lines l
WHERE l.delivery_id IN (
    SELECT d.id FROM deliveries d
    WHERE (d.doc_type IN ('purchase_delivery', 'purchase_return')
           OR (d.doc_type = 'sales_return' AND d.source_doc_type = 'sales_return')
           OR (d.doc_type = 'internal_transfer'
               AND d.title_transfer_point = 'arrival')))"""

#: 回滚用旧视图（不含 accepted_amount）
_VIEW_SELECT_LEGACY = _VIEW_SELECT.replace(
    '       l.accepted_amount AS accepted_amount,\n', '')


def _table_exists(conn, name):
    return has_table(conn, name)


def _is_view(conn, name):
    return has_view(conn, name)


def _recreate_receipt_view(conn, with_accepted_amount):
    """重建 receipt_lines 视图（视图定义变更不随 DDL 自动生效，必须重建）。

    旧库中 receipt_lines 仍是物理表时跳过，避免破坏旧结构。
    """
    if not _is_view(conn, RECEIPT_LINE_VIEW):
        print('  - [SKIP] {0} 不是视图（旧物理表）'.format(RECEIPT_LINE_VIEW))
        return
    if not _table_exists(conn, 'delivery_lines'):
        print('  - [SKIP] 基表不存在: delivery_lines')
        return
    select_sql = _VIEW_SELECT if with_accepted_amount else _VIEW_SELECT_LEGACY
    conn.execute('DROP VIEW IF EXISTS {0}'.format(RECEIPT_LINE_VIEW))
    conn.execute('CREATE VIEW {0} AS {1}'.format(RECEIPT_LINE_VIEW, select_sql))
    print('  + RECREATE VIEW {0} (accepted_amount={1})'.format(
        RECEIPT_LINE_VIEW, with_accepted_amount))


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _table_info(conn, table):
    return list(conn.execute('PRAGMA table_info(%s)' % table))


def _do_columns(conn):
    for table, column, ddl in COLUMNS:
        if not _table_exists(conn, table):
            print('  - [SKIP] 表不存在: {0}'.format(table))
            continue
        if column in _columns(conn, table):
            print('  - [SKIP] 列已存在: {0}.{1}'.format(table, column))
            continue
        conn.execute('ALTER TABLE {0} ADD COLUMN {1} {2}'.format(table, column, ddl))
        print('  + ALTER {0} ADD {1} {2}'.format(table, column, ddl))


def _schedules_ready(conn):
    """promised_qty 已可空且金额 / 百分比两列齐备 = 无需重建。"""
    info = _table_info(conn, TABLE)
    cols = {row[1] for row in info}
    notnull = {row[1]: row[3] for row in info}
    return (all(c in cols for c in NEW_SCHEDULE_COLUMNS)
            and not notnull.get('promised_qty'))


def _schedules_ddl(conn):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)
    ).fetchone()
    return row[0] if row else None


def _indexes(conn):
    rows = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
        (TABLE,)
    ).fetchall()
    return [r[0] for r in rows]


def _forward_ddl(ddl):
    """promised_qty 去 NOT NULL，并追加 promised_amount / promised_percent。"""
    new_ddl = re.sub(
        r'promised_qty\s+[A-Za-z]+(?:\([^)]*\))?\s+NOT NULL',
        'promised_qty REAL,\n    promised_amount REAL,\n    promised_percent REAL',
        ddl, count=1)
    if new_ddl == ddl:
        raise RuntimeError('重建失败: 未匹配到 promised_qty NOT NULL 定义')
    return new_ddl


def _backward_ddl(ddl):
    """回滚：删除两列，promised_qty 恢复 NOT NULL。"""
    new_ddl = re.sub(r'(?m)^\s*promised_amount\s+REAL,\s*\n', '', ddl)
    new_ddl = re.sub(r'(?m)^\s*promised_percent\s+REAL,\s*\n', '', new_ddl)
    new_ddl = re.sub(r'(?m)^(\s*)promised_qty\s+REAL(,?)\s*$',
                     r'\1promised_qty REAL NOT NULL\2', new_ddl, count=1)
    return new_ddl


def _rebuild_pg(conn, old_cols, forward):
    """PG 分支：ALTER 列约束 + 增删列（等价 SQLite 12 步法重建的目标终态）。"""
    if forward:
        for col in NEW_SCHEDULE_COLUMNS:
            if col not in old_cols:
                conn.execute('ALTER TABLE {0} ADD COLUMN {1} REAL'.format(TABLE, col))
        conn.execute(
            'ALTER TABLE {0} ALTER COLUMN promised_qty DROP NOT NULL'.format(TABLE))
        print('  + REBUILD {0} (PG: DROP NOT NULL + ADD COLUMN)'.format(TABLE))
        return
    conn.execute(
        'UPDATE {0} SET promised_qty = 0 WHERE promised_qty IS NULL'.format(TABLE))
    conn.execute(
        'ALTER TABLE {0} ALTER COLUMN promised_qty SET NOT NULL'.format(TABLE))
    for col in NEW_SCHEDULE_COLUMNS:
        if col in old_cols:
            conn.execute('ALTER TABLE {0} DROP COLUMN {1}'.format(TABLE, col))
    print('  + ROLLBACK {0} (PG: SET NOT NULL + DROP COLUMN)'.format(TABLE))


def _rebuild(conn, forward=True):
    """12 步法重建 purchase_order_schedules（建新表 → 拷数据 → 删旧 → 改名 → 重建索引）。"""
    ddl = _schedules_ddl(conn)
    if ddl is None:
        print('  - [SKIP] 表不存在: {0}'.format(TABLE))
        return
    if forward and _schedules_ready(conn):
        print('  - [SKIP] 已重建: {0}'.format(TABLE))
        return
    old_cols = [row[1] for row in _table_info(conn, TABLE)]
    if getattr(conn, 'is_pg_shim', False):
        _rebuild_pg(conn, old_cols, forward)
        return
    index_sql = _indexes(conn)
    new_ddl = _forward_ddl(ddl) if forward else _backward_ddl(ddl)

    tmp_ddl = re.sub(
        r'(CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+)["\'`]?{0}["\'`]?'.format(
            re.escape(TABLE)),
        r'\1' + TMP_TABLE, new_ddl, count=1, flags=re.IGNORECASE)
    if tmp_ddl == new_ddl:
        raise RuntimeError('重建失败: 临时表 DDL 未生成')

    #: 新表列集合（从临时 DDL 解析不便，直接用「旧列去掉新增列 + 两列」）
    target_cols = list(old_cols)
    if forward:
        for col in NEW_SCHEDULE_COLUMNS:
            if col not in target_cols:
                target_cols.append(col)
    else:
        target_cols = [c for c in target_cols if c not in NEW_SCHEDULE_COLUMNS]

    conn.execute('PRAGMA foreign_keys=OFF')
    conn.execute(tmp_ddl)
    #: 只搬旧表已有列；新增列在新表里保持 NULL / 默认值
    copy_cols = [c for c in target_cols if c in old_cols]
    copy_expr = []
    for col in copy_cols:
        if not forward and col == 'promised_qty':
            copy_expr.append('COALESCE(promised_qty, 0)')
        else:
            copy_expr.append(col)
    conn.execute(
        'INSERT INTO {0} ({1}) SELECT {2} FROM {3}'.format(
            TMP_TABLE, ', '.join(copy_cols), ', '.join(copy_expr), TABLE))
    conn.execute('DROP TABLE {0}'.format(TABLE))
    conn.execute('ALTER TABLE {0} RENAME TO {1}'.format(TMP_TABLE, TABLE))
    for sql in index_sql:
        conn.execute(sql)
    print('  + REBUILD {0} ({1} 列, {2} 索引)'.format(
        TABLE, len(target_cols), len(index_sql)))


def _do_enums(conn):
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in ENUMS:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
            conn.execute(
                'INSERT INTO enum_types (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                (enum_type_id, enum_type_name, enum_type_name))
            print('  + INSERT enum_type {0}'.format(enum_type_id))
        for sort_order, (code, name, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (enum_type_id, code)).fetchone():
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                "sort_order, is_active, is_system, created_at) "
                "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (enum_type_id, code, name, name_en, sort_order))
            print('    + INSERT enum_value {0}.{1}'.format(enum_type_id, code))


def _do_remove_enums(conn):
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        return
    placeholders = ','.join('?' for _ in ENUM_TYPE_IDS)
    conn.execute('DELETE FROM enum_values WHERE enum_type_id IN ({0})'.format(
        placeholders), ENUM_TYPE_IDS)
    conn.execute('DELETE FROM enum_types WHERE id IN ({0})'.format(
        placeholders), ENUM_TYPE_IDS)
    print('  - DELETE {0} 个枚举类型'.format(len(ENUM_TYPE_IDS)))


def _do_drop_columns(conn):
    for table, column, _ddl in reversed(COLUMNS):
        if not _table_exists(conn, table) or column not in _columns(conn, table):
            continue
        try:
            conn.execute('ALTER TABLE {0} DROP COLUMN {1}'.format(table, column))
            print('  - ALTER {0} DROP {1}'.format(table, column))
        except Exception as exc:  # SQLite < 3.35
            print('  - [SKIP] 无法删除列 {0}.{1}: {2}'.format(table, column, exc))


def migrate_conn(conn) -> bool:
    _do_columns(conn)
    _rebuild(conn, forward=True)
    _recreate_receipt_view(conn, True)
    _do_enums(conn)
    return True


def rollback_conn(conn) -> bool:
    _rebuild(conn, forward=False)
    _recreate_receipt_view(conn, False)
    _do_remove_enums(conn)
    _do_drop_columns(conn)
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v493] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v493] 开始: 服务进度口径与验收金额')
        migrate_conn(conn)
        conn.commit()
        print('[v493] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v493] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v493 rollback] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v493 rollback] 开始: 回收服务进度口径与验收金额')
        rollback_conn(conn)
        conn.commit()
        print('[v493 rollback] 回滚提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v493 rollback] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


#: 迁移协议别名（与既有迁移保持一致）
downgrade = rollback


def verify_conn(conn) -> bool:
    for table, column, _ddl in COLUMNS:
        if not _table_exists(conn, table) or column not in _columns(conn, table):
            print('[v493 verify] FAIL: 缺列 {0}.{1}'.format(table, column))
            return False
    if _is_view(conn, RECEIPT_LINE_VIEW):
        if 'accepted_amount' not in _columns(conn, RECEIPT_LINE_VIEW):
            print('[v493 verify] FAIL: 视图 {0} 缺 accepted_amount 投影'.format(
                RECEIPT_LINE_VIEW))
            return False
    if _table_exists(conn, TABLE):
        if not _schedules_ready(conn):
            print('[v493 verify] FAIL: {0} 未完成重建'.format(TABLE))
            return False
    if _table_exists(conn, 'enum_types'):
        for enum_type_id, _, values in ENUMS:
            if not conn.execute(
                    'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
                print('[v493 verify] FAIL: 缺枚举类型 {0}'.format(enum_type_id))
                return False
            for code, _, _ in values:
                if not conn.execute(
                        'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                        (enum_type_id, code)).fetchone():
                    print('[v493 verify] FAIL: 缺枚举值 {0}.{1}'.format(
                        enum_type_id, code))
                    return False
    print('[v493 verify] OK')
    return True


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v493 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()