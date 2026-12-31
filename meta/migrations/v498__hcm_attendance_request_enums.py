# -*- coding: utf-8 -*-
"""v498 —— HCM 考勤补签 / 申诉枚举注册（S0 元数据前置）。

依据:
  docs/specs/spec-hcm-attendance-leave-2026-12-10.md §6.3 / §12.5 S0
  补签（attendance_makeup_request）与申诉（attendance_exception_appeal）
  两个新 BO 的状态 / 异常类型字典。

范围（2 个 type id）:
  1. attendance_request_status：补签 + 申诉共用状态机
     DRAFT → SUBMITTED → APPROVED / REJECTED / CANCELLED
     注：与 v490 的 absence_request_status / overtime_request_status 同值；
     三套同值枚举的收敛已登记为后续待办，本轮不动存量。
  2. attendance_appeal_type：申诉可救济的异常类型（V1 仅 LATE / EARLY；
     缺卡走补签、旷工走 HR 复核，均不在此枚举内）。

不在本迁移:
  - 建表（DDL 由 meta/schemas/*.yaml + sync_schema --generate 落地）
  - 权限 / 菜单（随各 BO 的迁移播种）

幂等: 逐 type / 逐 value 先查后插，重复执行打印 [SKIP]。
回滚: 只删除本迁移注册的 2 个 type id 及其值。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v498__hcm_attendance_request_enums'

ENUMS = (
    ('attendance_appeal_type', '考勤异常申诉类型', (
        ('LATE', '迟到', 'LATE'),
        ('EARLY', '早退', 'EARLY'),
    )),
    ('attendance_request_status', '考勤申请状态（补签/申诉共用）', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('SUBMITTED', '已提交', 'SUBMITTED'),
        ('APPROVED', '已通过', 'APPROVED'),
        ('REJECTED', '已驳回', 'REJECTED'),
        ('CANCELLED', '已取消', 'CANCELLED'),
    )),
)

ENUM_TYPE_IDS = tuple(item[0] for item in ENUMS)


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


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
            print('  + INSERT enum_type %s' % enum_type_id)
        else:
            print('  - [SKIP] enum_type %s' % enum_type_id)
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
            print('    + INSERT enum_value %s.%s' % (enum_type_id, code))


def migrate_conn(conn):
    try:
        print('[v498] 开始: 考勤补签 / 申诉枚举注册')
        _do_enums(conn)
        conn.commit()
        print('[v498] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v498] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn) -> bool:
    if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
        print('[v498 verify] FAIL: enum_types / enum_values 不存在')
        return False
    ok = True
    for enum_type_id, _, values in ENUMS:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
            print('[v498 verify] FAIL: 缺枚举类型 %s' % enum_type_id)
            ok = False
            continue
        codes = {row[0] for row in conn.execute(
            'SELECT code FROM enum_values WHERE enum_type_id=?', (enum_type_id,))}
        missing = [code for code, _, _ in values if code not in codes]
        if missing:
            print('[v498 verify] FAIL: %s 缺值 %s'
                  % (enum_type_id, ', '.join(missing)))
            ok = False
    if ok:
        print('[v498 verify] PASS')
    return ok


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v498 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    try:
        if _table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values'):
            placeholders = ','.join('?' for _ in ENUM_TYPE_IDS)
            conn.execute('DELETE FROM enum_values WHERE enum_type_id IN (%s)' % placeholders,
                         ENUM_TYPE_IDS)
            conn.execute('DELETE FROM enum_types WHERE id IN (%s)' % placeholders,
                         ENUM_TYPE_IDS)
            print('  - DELETE 枚举 %s' % ', '.join(ENUM_TYPE_IDS))
        conn.commit()
        print('[v498 rollback] 回滚提交完成')
        return True
    except Exception:
        conn.rollback()
        raise


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v498 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


downgrade = rollback