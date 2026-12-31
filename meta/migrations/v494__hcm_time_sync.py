# -*- coding: utf-8 -*-
"""v494 — HCM 时间协同（P7 / §13.11 / 验收 47–52）

依据:
  docs/specs/spec-oms-generic-fulfillment-execution-2026-12-10.md
  §13.11.3 / §13.11.5 / §13.11.6 / §13.8.2 P7
  docs/specs/decision-hcm-fulfillment-boundary-2026-12-10.md §8.2

范围:
  1. time_entries 增可空字段（全部向后兼容，off 时行为与现状一致）:
     source_system / origin_key / started_at / ended_at /
     ot_minutes / approval_status / approval_ref
  2. 唯一索引 uq_time_entry_origin_key（tenant_id + origin_key，非空唯一；
     SQLite 唯一索引允许多个 NULL）
  3. 巡检索引 idx_time_entry_resource_started（C21 时段重叠）
  4. 枚举字典：source_system / approval_status（F-2 六态）

服务层（labor_service.py）负责: origin_key 幂等、起止偏差 ≤1 分钟、
ot_minutes / approval_* 仅 HCM 回填、hcm_time_sync 三级开关。
C20 / C21: meta/core/fulfillment_reconcile.py（C21 默认启用）。

幂等 / 回滚:
  · 列已存在则跳过（PRAGMA table_info 判定）
  · 枚举按 (enum_type_id, code) 幂等
  · 回滚先删索引再删列（SQLite DROP COLUMN 不接受带索引列）
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v494__hcm_time_sync'

COLUMNS = (
    ('time_entries', 'source_system', 'TEXT'),
    ('time_entries', 'origin_key', 'TEXT'),
    ('time_entries', 'started_at', 'DATETIME'),
    ('time_entries', 'ended_at', 'DATETIME'),
    ('time_entries', 'ot_minutes', 'INTEGER'),
    ('time_entries', 'approval_status', 'TEXT'),
    ('time_entries', 'approval_ref', 'TEXT'),
)

ENUMS = (
    ('source_system', '工时来源系统', (
        ('erp', '本平台', 'erp'),
        ('hcm', 'HCM 认定', 'hcm'),
        ('hcm_device', 'HCM 考勤设备', 'hcm_device'),
        ('device', '外部设备', 'device'),
        ('supplier', '供应商报送', 'supplier'),
    )),
    ('approval_status', '工时审批状态', (
        ('not_submitted', '未提交', 'not_submitted'),
        ('submitted', '已提交', 'submitted'),
        ('approved', '已认定', 'approved'),
        ('rejected', '申诉驳回', 'rejected'),
        ('cancelled', '已撤销', 'cancelled'),
        ('expired', '超期未处理', 'expired'),
    )),
)

ENUM_TYPE_IDS = tuple(item[0] for item in ENUMS)

INDEXES = (
    ('uq_time_entry_origin_key',
     'CREATE UNIQUE INDEX IF NOT EXISTS uq_time_entry_origin_key '
     'ON time_entries(tenant_id, origin_key)'),
    ('idx_time_entry_resource_started',
     'CREATE INDEX IF NOT EXISTS idx_time_entry_resource_started '
     'ON time_entries(resource_id, started_at)'),
)


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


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


def _do_indexes(conn):
    if not _table_exists(conn, 'time_entries'):
        return
    columns = _columns(conn, 'time_entries')
    for name, sql in INDEXES:
        if name == 'uq_time_entry_origin_key' and 'tenant_id' not in columns:
            sql = (sql.replace('ON time_entries(tenant_id, origin_key)',
                               'ON time_entries(origin_key)'))
        conn.execute(sql)
        print('  + CREATE INDEX {0}'.format(name))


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
        except sqlite3.OperationalError as exc:  # SQLite < 3.35
            print('  - [SKIP] 无法删除列 {0}.{1}: {2}'.format(table, column, exc))


def migrate_conn(conn) -> bool:
    print('[v494] 开始: HCM 时间协同字段与字典')
    _do_columns(conn)
    _do_indexes(conn)
    _do_enums(conn)
    conn.commit()
    print('[v494] 迁移提交完成')
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v494] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return migrate_conn(conn)
    except Exception as e:
        conn.rollback()
        print('[v494] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    print('[v494 rollback] 开始: 回收 HCM 时间协同结构与字典')
    if _table_exists(conn, 'time_entries'):
        for name, _sql in INDEXES:
            conn.execute('DROP INDEX IF EXISTS {0}'.format(name))
    _do_remove_enums(conn)
    _do_drop_columns(conn)
    conn.commit()
    print('[v494 rollback] 回滚提交完成')
    return True


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v494 rollback] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return rollback_conn(conn)
    except Exception as e:
        conn.rollback()
        print('[v494 rollback] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


#: 迁移协议别名（与既有迁移保持一致）
downgrade = rollback


def verify_conn(conn) -> bool:
    for table, column, _ddl in COLUMNS:
        if not _table_exists(conn, table) or column not in _columns(conn, table):
            print('[v494 verify] FAIL: 缺列 {0}.{1}'.format(table, column))
            return False
    if _table_exists(conn, 'time_entries'):
        indexes = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND tbl_name='time_entries'")}
        for name, _sql in INDEXES:
            if name not in indexes:
                print('[v494 verify] FAIL: 缺索引 {0}'.format(name))
                return False
    if _table_exists(conn, 'enum_types'):
        for enum_type_id, _, values in ENUMS:
            if not conn.execute(
                    'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
                print('[v494 verify] FAIL: 缺枚举类型 {0}'.format(enum_type_id))
                return False
            for code, _, _ in values:
                if not conn.execute(
                        'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                        (enum_type_id, code)).fetchone():
                    print('[v494 verify] FAIL: 缺枚举值 {0}.{1}'.format(
                        enum_type_id, code))
                    return False
    print('[v494 verify] OK')
    return True


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v494 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()