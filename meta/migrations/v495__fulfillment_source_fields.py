# -*- coding: utf-8 -*-
"""[v495 2026-12-11] 履约单多态来源字段 + 建行敞口快照

依据:
  docs/specs/spec-oms-generic-fulfillment-execution-2026-12-10.md
  §13.3 F16/F17（多态来源）、F18（open_qty_at_build 建行快照）、验收 1/60/61/62

设计:
  · `fulfillment_orders` 补 `source_object_type / source_object_id /
    execution_channel / direction / source_profile_key` 五列；
  · `fulfillment_order_lines` 补 `source_line_object_line_type / source_line_id /
    open_qty_at_build` 三列；
  · 存量回填：header 按 `order_id` 回填销售订单来源（direction=outbound，
    execution_channel 按 fulfillment_type 映射）；line 按 `order_line_id` 回填销售行来源；
  · `open_qty_at_build` 不回填（历史无真实快照，NULL = 未采集）；
  · 唯一索引 `(source_object_type, source_object_id, execution_channel)`：先查
    历史重复，存在重复时退化为普通索引并打印清单，避免阻断上线；
  · 列由 `meta/schemas/*.yaml` 声明、sync_schema 生成，本迁移只给存量库补 ALTER。

幂等:
  列 / 索引先查后用；重复执行打印 [SKIP]，DB 终态一致。

回滚:
  删索引；**保留**新增列（SQLite 删列不可逆，NULL 不影响旧链路）。
"""
import sqlite3
import sys
from pathlib import Path

HEADER_TABLE = 'fulfillment_orders'
LINE_TABLE = 'fulfillment_order_lines'

HEADER_COLUMNS = (
    ('source_object_type', 'VARCHAR(60) NULL'),
    ('source_object_id', 'INTEGER NULL'),
    ('execution_channel', 'VARCHAR(40) NULL'),
    ('direction', 'VARCHAR(16) NULL'),
    ('source_profile_key', 'VARCHAR(80) NULL'),
)
LINE_COLUMNS = (
    ('source_line_object_type', 'VARCHAR(60) NULL'),
    ('source_line_id', 'INTEGER NULL'),
    ('open_qty_at_build', 'DECIMAL(18,4) NULL'),
)

HEADER_SOURCE_INDEX = 'idx_fulfillment_order_source'
HEADER_CHANNEL_INDEX = 'idx_fulfillment_order_source_channel'
LINE_SOURCE_INDEX = 'idx_fulfillment_order_line_source'

_INDEX_DDL = (
    'CREATE {unique}INDEX IF NOT EXISTS {name} ON {table}({columns}){where}'
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn: sqlite3.Connection, table: str) -> set:
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute('PRAGMA table_info({0})'.format(table))}


def _index_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name=?", (name,)
    ).fetchone() is not None


def _add_columns(conn: sqlite3.Connection, table: str, columns) -> None:
    if not _table_exists(conn, table):
        print('  - [SKIP] 表 {0} 不存在（由履约模块迁移负责）'.format(table))
        return
    existing = _columns(conn, table)
    for column, ddl_type in columns:
        if column in existing:
            print('  - [SKIP] 列 {0}.{1} 已存在'.format(table, column))
            continue
        conn.execute('ALTER TABLE {0} ADD COLUMN {1} {2}'.format(
            table, column, ddl_type))
        print('  - [ALTER] 列 {0}.{1}'.format(table, column))


def _backfill_header(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, HEADER_TABLE):
        return
    columns = _columns(conn, HEADER_TABLE)
    required = {'source_object_type', 'source_object_id', 'direction',
                'execution_channel', 'order_id', 'fulfillment_type'}
    if not required.issubset(columns):
        print('  - [SKIP] header 回填依赖列不全')
        return
    cursor = conn.execute(
        """
        UPDATE {table}
           SET source_object_type = COALESCE(source_object_type, 'sales_order'),
               source_object_id   = COALESCE(source_object_id, order_id),
               direction          = COALESCE(direction, 'outbound'),
               execution_channel  = COALESCE(
                   execution_channel,
                   CASE fulfillment_type
                       WHEN 'delivery' THEN 'ship'
                       WHEN 'pickup'   THEN 'pickup'
                       WHEN 'onsite'   THEN 'onsite'
                       WHEN 'remote'   THEN 'remote'
                   END)
         WHERE source_object_type IS NULL OR source_object_id IS NULL
            OR direction IS NULL OR execution_channel IS NULL
        """.format(table=HEADER_TABLE))
    print('  - [BACKFILL] header 来源回填 {0} 行'.format(cursor.rowcount))


def _backfill_line(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, LINE_TABLE) or not _table_exists(conn, HEADER_TABLE):
        return
    columns = _columns(conn, LINE_TABLE)
    if not {'source_line_object_type', 'source_line_id',
            'order_line_id', 'fulfillment_order_id'}.issubset(columns):
        print('  - [SKIP] line 回填依赖列不全')
        return
    if 'source_object_type' not in _columns(conn, HEADER_TABLE):
        return
    cursor = conn.execute(
        """
        UPDATE {line}
           SET source_line_object_type = COALESCE(source_line_object_type,
                                                   'sales_order_line'),
               source_line_id = COALESCE(source_line_id, order_line_id)
         WHERE (source_line_object_type IS NULL OR source_line_id IS NULL)
           AND order_line_id IS NOT NULL
           AND fulfillment_order_id IN (
               SELECT id FROM {header} WHERE source_object_type = 'sales_order')
        """.format(line=LINE_TABLE, header=HEADER_TABLE))
    print('  - [BACKFILL] line 来源回填 {0} 行'.format(cursor.rowcount))


def _duplicate_source_keys(conn: sqlite3.Connection) -> list:
    if not _table_exists(conn, HEADER_TABLE):
        return []
    # 唯一键与 generated_schema 对齐：有 tenant_id 时按租户内唯一
    tenant_col = 'tenant_id, ' if 'tenant_id' in _columns(conn, HEADER_TABLE) else ''
    rows = conn.execute(
        """
        SELECT {tenant}source_object_type, source_object_id, execution_channel,
               COUNT(*) AS cnt
          FROM {table}
         WHERE source_object_type IS NOT NULL
           AND source_object_id IS NOT NULL
           AND execution_channel IS NOT NULL
         GROUP BY {tenant}source_object_type, source_object_id, execution_channel
        HAVING COUNT(*) > 1
        """.format(tenant=tenant_col, table=HEADER_TABLE)).fetchall()
    return list(rows)


def _do_indexes(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, HEADER_TABLE):
        if not _index_exists(conn, HEADER_SOURCE_INDEX):
            conn.execute(_INDEX_DDL.format(
                unique='', name=HEADER_SOURCE_INDEX, table=HEADER_TABLE,
                columns='source_object_type, source_object_id', where=''))
            print('  - [ADD] 索引 {0}'.format(HEADER_SOURCE_INDEX))
        else:
            print('  - [SKIP] 索引 {0} 已存在'.format(HEADER_SOURCE_INDEX))

        duplicates = _duplicate_source_keys(conn)
        unique = 'UNIQUE '
        if duplicates:
            unique = ''
            print('  - [WARN] 历史同来源同通道重复 {0} 组，'
                  '唯一索引降级为普通索引: {1}'.format(
                      len(duplicates), duplicates[:10]))
        if not _index_exists(conn, HEADER_CHANNEL_INDEX):
            # 与 generated_schema 对齐：有 tenant_id 时唯一键带租户前缀
            tenant_col = ('tenant_id, ' if 'tenant_id' in _columns(conn, HEADER_TABLE)
                          else '')
            conn.execute(_INDEX_DDL.format(
                unique=unique, name=HEADER_CHANNEL_INDEX, table=HEADER_TABLE,
                columns=tenant_col
                        + 'source_object_type, source_object_id, execution_channel',
                where=(' WHERE source_object_type IS NOT NULL '
                       'AND source_object_id IS NOT NULL '
                       'AND execution_channel IS NOT NULL')))
            print('  - [ADD] 索引 {0}{1}'.format(
                HEADER_CHANNEL_INDEX, '（unique）' if unique else '（非唯一）'))
        else:
            print('  - [SKIP] 索引 {0} 已存在'.format(HEADER_CHANNEL_INDEX))

    if _table_exists(conn, LINE_TABLE):
        if not _index_exists(conn, LINE_SOURCE_INDEX):
            conn.execute(_INDEX_DDL.format(
                unique='', name=LINE_SOURCE_INDEX, table=LINE_TABLE,
                columns='source_line_object_type, source_line_id', where=''))
            print('  - [ADD] 索引 {0}'.format(LINE_SOURCE_INDEX))
        else:
            print('  - [SKIP] 索引 {0} 已存在'.format(LINE_SOURCE_INDEX))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    if not db_path.exists():
        print('[v495] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v495] 开始: 履约多态来源字段 + 建行敞口快照')
        _add_columns(conn, HEADER_TABLE, HEADER_COLUMNS)
        _add_columns(conn, LINE_TABLE, LINE_COLUMNS)
        _backfill_header(conn)
        _backfill_line(conn)
        _do_indexes(conn)
        conn.commit()
        print('[v495] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v495] 失败: %s' % e)
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v495 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        header_columns = _columns(conn, HEADER_TABLE)
        line_columns = _columns(conn, LINE_TABLE)
        for column, _ddl in HEADER_COLUMNS:
            if header_columns and column not in header_columns:
                print('[v495 verify] FAIL: 缺列 {0}.{1}'.format(
                    HEADER_TABLE, column))
                ok = False
        for column, _ddl in LINE_COLUMNS:
            if line_columns and column not in line_columns:
                print('[v495 verify] FAIL: 缺列 {0}.{1}'.format(
                    LINE_TABLE, column))
                ok = False
        for index, table_present in (
                (HEADER_SOURCE_INDEX, bool(header_columns)),
                (HEADER_CHANNEL_INDEX, bool(header_columns)),
                (LINE_SOURCE_INDEX, bool(line_columns))):
            if table_present and not _index_exists(conn, index):
                print('[v495 verify] FAIL: 缺索引 {0}'.format(index))
                ok = False
        if header_columns:
            duplicates = _duplicate_source_keys(conn)
            if duplicates:
                print('[v495 verify] FAIL: 同来源同通道重复 {0} 组'.format(
                    len(duplicates)))
                ok = False
            inbound_bad = conn.execute(
                """
                SELECT COUNT(*) FROM {table}
                 WHERE direction = 'inbound'
                   AND execution_channel IN ('ship', 'pickup')
                """.format(table=HEADER_TABLE)).fetchone()[0]
            if inbound_bad:
                print('[v495 verify] FAIL: inbound 方向存在发运/提货通道 {0} 行'.
                      format(inbound_bad))
                ok = False
        print('[v495 verify] %s' % ('PASS' if ok else 'FAIL'))
        return ok
    finally:
        conn.close()


def rollback(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v495 rollback] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        for index in (HEADER_SOURCE_INDEX, HEADER_CHANNEL_INDEX,
                      LINE_SOURCE_INDEX):
            if _index_exists(conn, index):
                conn.execute('DROP INDEX IF EXISTS {0}'.format(index))
                print('  - [DROP] 索引 {0}'.format(index))
        conn.commit()
        print('[v495 rollback] 完成（新增列保留）')
        return True
    except Exception as e:
        conn.rollback()
        print('[v495 rollback] 失败: %s' % e)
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