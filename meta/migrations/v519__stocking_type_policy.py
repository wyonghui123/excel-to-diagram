# -*- coding: utf-8 -*-
"""v519 —— 库位用途（stocking_type）7 值枚举 + 段×用途允许矩阵（P1-a）。

依据:
  docs/specs/research-mto-fulfillment-fusion-2026-12-11.md §4.5.5
  meta/schemas/location.yaml（列定义）
  meta/schemas/inventory_count.yaml（盘点范围列）
  meta/schemas/stock_segment_stocking_policy.yaml（矩阵唯一真源）

内容（五项同批的库侧基础设施）:
  1. locations 加列 stocking_type（默认 standard）；
  2. inventory_counts 加列 stocking_type（nullable，盘点范围用途）；
  3. 回填：location_type='transit' 的库位 → stocking_type='transit'；
  4. 建矩阵表 + 索引（新库由 generated_schema 建）+ 种入 7×6=42 行；
  5. 作业：无（纯配置，不登记调度）。

幂等: 列存在即跳过；表/索引 IF NOT EXISTS；种子 INSERT OR IGNORE。
回滚: 矩阵表只增不删（配置审计价值）；新增列可留空（NULL/默认值），
      代码侧对缺列/缺行均为 fail-open，回滚不阻断过账。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v519__stocking_type_policy'

LOCATION_TABLE = 'locations'
COUNT_TABLE = 'inventory_counts'
POLICY_TABLE = 'stock_segment_stocking_policies'

STOCKING_TYPES = ('standard', 'transit', 'qc_hold', 'receiving', 'line_side',
                  'service_van', 'returns')
SEGMENT_TYPES = ('owned', 'project_task', 'sales_order_line',
                 'supplier_consignment', 'supplier_custody', 'customer_owned')

STOCKING_LABELS = {
    'standard': '标准存储',
    'transit': '在途',
    'qc_hold': '质检冻结',
    'receiving': '收货暂存',
    'line_side': '线边',
    'service_van': '服务车',
    'returns': '退货',
}
SEGMENT_LABELS = {
    'owned': '自有',
    'project_task': '项目任务',
    'sales_order_line': '销售订单行',
    'supplier_consignment': '供应商寄售',
    'supplier_custody': '供应商保管',
    'customer_owned': '客户所有',
}

#: 用途 × 段允许矩阵（1=允许；0=拒绝）。customer_owned 段本期不启用，全 0。
ALLOW_MATRIX = {
    'standard': ('owned', 'project_task', 'sales_order_line',
                 'supplier_consignment', 'supplier_custody'),
    'transit': ('owned', 'project_task', 'sales_order_line',
                'supplier_consignment'),
    'qc_hold': ('owned', 'project_task', 'sales_order_line',
                'supplier_consignment'),
    'receiving': ('owned', 'project_task', 'sales_order_line',
                  'supplier_consignment'),
    'line_side': ('owned', 'project_task', 'sales_order_line'),
    'service_van': ('owned', 'project_task'),
    'returns': ('owned', 'sales_order_line'),
}

STOCKING_CHECK = ('standard', 'transit', 'qc_hold', 'receiving', 'line_side',
                  'service_van', 'returns')
SEGMENT_CHECK = ('owned', 'project_task', 'sales_order_line',
                 'supplier_consignment', 'supplier_custody', 'customer_owned')


def _enum_sql(values) -> str:
    return ', '.join("'%s'" % value for value in values)


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [name]).fetchone())


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    if not _has_table(conn, table):
        return False
    return any(row[1] == column
               for row in conn.execute('PRAGMA table_info(%s)' % table))


def _add_column(conn: sqlite3.Connection, table: str, column: str,
                ddl: str) -> bool:
    if not _has_table(conn, table):
        print('[v519] [SKIP] 表 %s 不存在，跳过加列 %s' % (table, column))
        return False
    if _has_column(conn, table, column):
        print('[v519] [SKIP] %s.%s 已存在' % (table, column))
        return False
    conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, ddl))
    print('[v519] [ADD] %s.%s' % (table, column))
    return True


def _create_policy_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        'CREATE TABLE IF NOT EXISTS %s ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
        ' stocking_type VARCHAR(20) NOT NULL CHECK (stocking_type IN (%s)),'
        ' stock_segment_type VARCHAR(32) NOT NULL'
        '   CHECK (stock_segment_type IN (%s)),'
        ' allowed INTEGER NOT NULL DEFAULT 1,'
        ' remark VARCHAR(200),'
        ' created_at DATETIME,'
        ' updated_at DATETIME)'
        % (POLICY_TABLE, _enum_sql(STOCKING_CHECK), _enum_sql(SEGMENT_CHECK)))
    conn.execute(
        'CREATE UNIQUE INDEX IF NOT EXISTS uq_stock_segment_stocking_policy '
        'ON %s(stocking_type, stock_segment_type)' % POLICY_TABLE)
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_stock_segment_stocking_policy_type '
        'ON %s(stocking_type)' % POLICY_TABLE)
    print('[v519] [DDL] %s 就绪' % POLICY_TABLE)


def _seed_policy(conn: sqlite3.Connection) -> int:
    inserted = 0
    for stocking_type in STOCKING_TYPES:
        allowed_segs = ALLOW_MATRIX.get(stocking_type, ())
        for segment in SEGMENT_TYPES:
            allowed = 1 if segment in allowed_segs else 0
            remark = '%s %s存放%s' % (
                STOCKING_LABELS[stocking_type],
                '允许' if allowed else '禁止',
                SEGMENT_LABELS[segment])
            cursor = conn.execute(
                'INSERT OR IGNORE INTO %s (stocking_type, stock_segment_type, '
                "allowed, remark, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))"
                % POLICY_TABLE,
                [stocking_type, segment, allowed, remark])
            inserted += cursor.rowcount or 0
    print('[v519] 矩阵种子: +%d 行（应有 %d 行）'
          % (inserted, len(STOCKING_TYPES) * len(SEGMENT_TYPES)))
    return inserted


def _backfill_transit(conn: sqlite3.Connection) -> int:
    if not _has_column(conn, LOCATION_TABLE, 'stocking_type'):
        print('[v519] [SKIP] 回填在途（缺列）')
        return 0
    if not _has_column(conn, LOCATION_TABLE, 'location_type'):
        print('[v519] [SKIP] 回填在途（无 location_type 列）')
        return 0
    cursor = conn.execute(
        "UPDATE %s SET stocking_type = 'transit' "
        "WHERE location_type = 'transit' "
        "AND (stocking_type IS NULL OR stocking_type = 'standard')"
        % LOCATION_TABLE)
    print('[v519] 回填在途库位: %d 行' % (cursor.rowcount or 0))
    return cursor.rowcount or 0


def migrate(db_path, skip_backup: bool = False) -> bool:
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复整库备份
    path = Path(db_path)
    if not path.exists():
        print('[v519] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60, isolation_level=None)
    try:
        print('[v519] 开始: 库位用途枚举 + 段×用途矩阵')
        conn.execute('BEGIN IMMEDIATE')
        _add_column(
            conn, LOCATION_TABLE, 'stocking_type',
            "VARCHAR(20) NOT NULL DEFAULT 'standard' CHECK (stocking_type IN (%s))"
            % _enum_sql(STOCKING_CHECK))
        _add_column(
            conn, COUNT_TABLE, 'stocking_type',
            'VARCHAR(20) CHECK (stocking_type IN (%s))'
            % _enum_sql(STOCKING_CHECK))
        _backfill_transit(conn)
        _create_policy_table(conn)
        _seed_policy(conn)
        if _has_column(conn, LOCATION_TABLE, 'stocking_type'):
            conn.execute(
                'CREATE INDEX IF NOT EXISTS idx_location_stocking_type '
                'ON %s(stocking_type)' % LOCATION_TABLE)
        conn.commit()
        print('[v519] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v519 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        problems = []
        if not _has_column(conn, LOCATION_TABLE, 'stocking_type'):
            problems.append('locations.stocking_type 缺失')
        if not _has_column(conn, COUNT_TABLE, 'stocking_type'):
            problems.append('inventory_counts.stocking_type 缺失')
        if not _has_table(conn, POLICY_TABLE):
            problems.append('%s 未建' % POLICY_TABLE)
        else:
            row = conn.execute(
                'SELECT COUNT(*) FROM %s' % POLICY_TABLE).fetchone()
            expected = len(STOCKING_TYPES) * len(SEGMENT_TYPES)
            if (row[0] if row else 0) < expected:
                problems.append('矩阵种子不足: %s < %s'
                                % (row[0] if row else 0, expected))
            row = conn.execute(
                'SELECT COUNT(*) FROM %s WHERE stocking_type=?' % POLICY_TABLE,
                ['transit']).fetchone()
            if (row[0] if row else 0) != len(SEGMENT_TYPES):
                problems.append('transit 用途策略行不完整')
        if problems:
            print('[v519 verify] FAIL: %s' % '; '.join(problems))
            return False
        print('[v519 verify] OK')
        return True
    finally:
        conn.close()