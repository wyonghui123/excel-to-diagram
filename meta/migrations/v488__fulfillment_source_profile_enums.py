# -*- coding: utf-8 -*-
"""v488 — 履约来源配置枚举注册

依据:
  docs/specs/spec-oms-generic-fulfillment-execution-2026-12-10.md
  §13.14 M4（F17：新增枚举写入 enum_values 并挂 enum_type_id）
  meta/schemas/fulfillment_source_profile.yaml

范围:
  仅做字典播种（enum_types / enum_values），不改表结构；字典值与 YAML
  enum_values 一一对应（schema_lint LINT-2 口径）。

幂等 / 回滚:
  · 按 enum_type_id 判类型、按 (enum_type_id, code) 判值，重复执行只跳过
  · 回滚只删除本迁移注册的 4 个 fulfillment_* 字典
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v488__fulfillment_source_profile_enums'

ENUMS = (
    ('fulfillment_source_object_type', '履约来源对象类型', (
        ('sales_order', '销售订单', 'sales_order'),
        ('transfer_order', '调拨单', 'transfer_order'),
        ('sales_return', '销售退货', 'sales_return'),
        ('service_order', '服务订单', 'service_order'),
    )),
    ('fulfillment_source_line_object_type', '履约来源行对象类型', (
        ('sales_order_line', '销售订单行', 'sales_order_line'),
        ('transfer_order_line', '调拨单行', 'transfer_order_line'),
        ('sales_return_line', '销售退货行', 'sales_return_line'),
        ('service_order_line', '服务订单行', 'service_order_line'),
    )),
    ('fulfillment_direction', '履约方向', (
        ('outbound', '出库', 'outbound'),
        ('inbound', '入库', 'inbound'),
    )),
    ('fulfillment_completion_basis', '履约完成口径', (
        ('fulfilled_qty', '已履约数量', 'fulfilled_qty'),
        ('delivered_qty', '已交付数量', 'delivered_qty'),
        ('accepted_qty', '已验收数量', 'accepted_qty'),
    )),
)

ENUM_TYPE_IDS = tuple(item[0] for item in ENUMS)


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _do_enums(conn):
    """注册枚举（create-only，按 enum_type_id + code 幂等）。"""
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
    """回滚：删除本迁移注册的字典值/类型。"""
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    placeholders = ','.join('?' for _ in ENUM_TYPE_IDS)
    conn.execute('DELETE FROM enum_values WHERE enum_type_id IN ({0})'.format(
        placeholders), ENUM_TYPE_IDS)
    conn.execute('DELETE FROM enum_types WHERE id IN ({0})'.format(
        placeholders), ENUM_TYPE_IDS)
    print('  - DELETE {0} 个枚举类型'.format(len(ENUM_TYPE_IDS)))


def migrate_conn(conn) -> bool:
    print('[v488] 开始: 履约来源配置枚举注册')
    try:
        _do_enums(conn)
        conn.commit()
        print('[v488] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v488] 失败: {0}'.format(e))
        raise


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v488] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    print('[v488 rollback] 开始: 回收履约来源配置枚举')
    try:
        _do_remove_enums(conn)
        conn.commit()
        print('[v488 rollback] 回滚提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v488 rollback] 失败: {0}'.format(e))
        raise


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v488 rollback] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


#: 迁移协议别名（与既有迁移保持一致）
downgrade = rollback


def verify_conn(conn) -> bool:
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        print('[v488 verify] FAIL: 缺 enum_types / enum_values')
        return False
    for enum_type_id, _, values in ENUMS:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
            print('[v488 verify] FAIL: 缺枚举类型 {0}'.format(enum_type_id))
            return False
        for code, _, _ in values:
            if not conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=? AND is_active=1',
                    (enum_type_id, code)).fetchone():
                print('[v488 verify] FAIL: 缺枚举值 {0}.{1}'.format(
                    enum_type_id, code))
                return False
    print('[v488 verify] OK: {0} 个枚举类型'.format(len(ENUMS)))
    return True


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v488 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()