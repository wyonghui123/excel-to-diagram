# -*- coding: utf-8 -*-
"""v489 — 服务履约双链路验收（P3）

依据:
  docs/specs/spec-oms-generic-fulfillment-execution-2026-12-10.md
  §13.4 P3 / §15.5 / §15.8 / §16.6

范围:
  1. sales_order_schedules：accepted_qty / accepted_at / accepted_by /
     acceptance_evidence_ref（可空，验收事实物化列）
  2. service_events：dedupe_key（幂等键，唯一索引；SQLite 唯一索引允许多 NULL）
  3. sales_order_billing_plans：acceptance_gate（默认 none）/ billing_qty
  4. purchase_order_lines：service_value_limit（可空，采购服务验收金额上限）
  5. fulfillment_source_profiles：acceptance_source / service_settlement_mode
  6. 枚举字典：开票验收门禁 / 验收来源 / 服务结算模式

幂等 / 回滚:
  · 列已存在则跳过（PRAGMA table_info 判定）
  · 枚举按 (enum_type_id, code) 幂等
  · 回滚仅删除本迁移新增列与枚举（SQLite 3.35+ 支持 DROP COLUMN）
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v489__service_acceptance_dual_link'

COLUMNS = (
    ('sales_order_schedules', 'accepted_qty', 'REAL'),
    ('sales_order_schedules', 'accepted_at', 'TEXT'),
    ('sales_order_schedules', 'accepted_by', 'INTEGER'),
    ('sales_order_schedules', 'acceptance_evidence_ref', 'TEXT'),
    ('service_events', 'dedupe_key', 'TEXT'),
    ('sales_order_billing_plans', 'acceptance_gate', "TEXT NOT NULL DEFAULT 'none'"),
    ('sales_order_billing_plans', 'billing_qty', 'REAL'),
    ('purchase_order_lines', 'service_value_limit', 'REAL'),
    ('fulfillment_source_profiles', 'acceptance_source', "TEXT NOT NULL DEFAULT 'none'"),
    ('fulfillment_source_profiles', 'service_settlement_mode', 'TEXT'),
)

ENUMS = (
    ('sales_order_billing_plan_acceptance_gate', '开票验收门禁', (
        ('none', '不校验', 'none'),
        ('plan_line_completed', '计划行完成', 'plan_line_completed'),
        ('accepted_qty', '按已验收数量', 'accepted_qty'),
    )),
    ('fulfillment_acceptance_source', '验收来源', (
        ('none', '无需验收', 'none'),
        ('customer_signoff', '客户签字', 'customer_signoff'),
        ('receipt', '收货验收', 'receipt'),
        ('milestone', '里程碑验收', 'milestone'),
    )),
    ('fulfillment_service_settlement_mode', '服务结算模式', (
        ('per_visit', '按次', 'per_visit'),
        ('work_hours', '按工时', 'work_hours'),
        ('milestone', '按里程碑', 'milestone'),
        ('amount', '按金额', 'amount'),
    )),
)

ENUM_TYPE_IDS = tuple(item[0] for item in ENUMS)

#: profile_key → (acceptance_source, service_settlement_mode)
PROFILE_SEEDS = {
    'service_order.acceptance': ('customer_signoff', 'per_visit'),
    'sales_order.ship': ('none', None),
    'transfer_order.receipt': ('none', None),
    'sales_return.receipt': ('none', None),
}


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


def _do_index(conn):
    if not _table_exists(conn, 'service_events'):
        return
    conn.execute(
        'CREATE UNIQUE INDEX IF NOT EXISTS uidx_service_event_dedupe '
        'ON service_events(dedupe_key)')
    print('  + CREATE UNIQUE INDEX uidx_service_event_dedupe')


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


def _do_profile_seeds(conn):
    if not _table_exists(conn, 'fulfillment_source_profiles'):
        return
    columns = _columns(conn, 'fulfillment_source_profiles')
    if 'acceptance_source' not in columns:
        return
    for profile_key, (source, mode) in PROFILE_SEEDS.items():
        if not conn.execute(
                'SELECT 1 FROM fulfillment_source_profiles WHERE profile_key=?',
                (profile_key,)).fetchone():
            continue
        if mode is None:
            conn.execute(
                'UPDATE fulfillment_source_profiles SET acceptance_source=? '
                'WHERE profile_key=?', (source, profile_key))
        else:
            conn.execute(
                'UPDATE fulfillment_source_profiles '
                'SET acceptance_source=?, service_settlement_mode=? '
                'WHERE profile_key=?', (source, mode, profile_key))
        print('  ~ UPDATE profile {0} acceptance_source={1}'.format(profile_key, source))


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


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v489] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v489] 开始: 服务履约双链路验收')
        _do_columns(conn)
        _do_index(conn)
        _do_enums(conn)
        _do_profile_seeds(conn)
        conn.commit()
        print('[v489] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v489] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v489 rollback] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v489 rollback] 开始: 回收服务履约验收结构与字典')
        if _table_exists(conn, 'service_events'):
            conn.execute('DROP INDEX IF EXISTS uidx_service_event_dedupe')
        _do_remove_enums(conn)
        _do_drop_columns(conn)
        conn.commit()
        print('[v489 rollback] 回滚提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v489 rollback] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


#: 迁移协议别名（与既有迁移保持一致）
downgrade = rollback


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v489 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        for table, column, _ddl in COLUMNS:
            if not _table_exists(conn, table) or column not in _columns(conn, table):
                print('[v489 verify] FAIL: 缺列 {0}.{1}'.format(table, column))
                return False
        if _table_exists(conn, 'enum_types'):
            for enum_type_id, _, values in ENUMS:
                if not conn.execute(
                        'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
                    print('[v489 verify] FAIL: 缺枚举类型 {0}'.format(enum_type_id))
                    return False
                for code, _, _ in values:
                    if not conn.execute(
                            'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                            (enum_type_id, code)).fetchone():
                        print('[v489 verify] FAIL: 缺枚举值 {0}.{1}'.format(
                            enum_type_id, code))
                        return False
        print('[v489 verify] OK')
        return True
    finally:
        conn.close()