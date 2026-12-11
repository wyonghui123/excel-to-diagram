# -*- coding: utf-8 -*-
"""v520 —— HCM 计件计量：枚举种子 + 动作权限码。

依据:
  docs/specs/spec-hcm-piece-rate-2026-12-11.md §2.1（枚举载体）/ §6（动作权限）/ §7（迁移种子）

范围:
  1. 新增枚举字典（piece_rate_record.yaml 引用）:
       piece_rate_status  DRAFT / CONFIRMED / REVERSED
       piece_rate_source  MES / WORK_REPORT / MANUAL
  2. 既有枚举字典追加值（与 yaml enum_values 一一对应）:
       payroll_item_code  + ATT_PIECE_RATE_AMOUNT（计件工资）
       payroll_line_unit  + PIECE（件）
  3. 动作权限码（CRUD 四码由派生覆盖，动作码需显式播种）:
       piece_rate_record:confirm / piece_rate_record:reverse

不在本迁移:
  · piece_rate_records 建表（DDL 由 meta/schemas/piece_rate_record.yaml +
    sync_schema --generate 落地）
  · 菜单 / BO 注册（HCM 统一 skip_auto_menu，随 schema 同步脚本落地）

幂等: 枚举按 (enum_type_id, code)、权限按 code 判重，重复执行打印 [SKIP]。
回滚: 删除本迁移新增的枚举值、枚举类型与权限码。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v520__hcm_piece_rate_enums'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PERMISSION_TABLE = 'permissions'

# 新增枚举类型: (enum_type_id, 中文名, ((code, name, name_en), ...))
NEW_ENUMS = (
    ('piece_rate_status', '计件记录状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('CONFIRMED', '已确认', 'CONFIRMED'),
        ('REVERSED', '已冲正', 'REVERSED'),
    )),
    ('piece_rate_source', '计件产量来源', (
        ('MES', 'MES 报工', 'MES'),
        ('WORK_REPORT', '工时报工', 'WORK_REPORT'),
        ('MANUAL', '手工录入', 'MANUAL'),
    )),
)

# 既有枚举类型追加值: (enum_type_id, ((code, name, name_en), ...))
EXTRA_ENUM_VALUES = (
    ('payroll_item_code', (
        ('ATT_PIECE_RATE_AMOUNT', '计件工资', 'ATT_PIECE_RATE_AMOUNT'),
    )),
    ('payroll_line_unit', (
        ('PIECE', '件', 'PIECE'),
    )),
)

PERMISSION_SEED = (
    ('piece_rate_record:confirm', '计件记录确认'),
    ('piece_rate_record:reverse', '计件记录冲正'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _columns(conn, table):
    if not _has_table(conn, table):
        return set()
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _insert_enum_type(conn, enum_type_id, enum_type_name):
    if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                    (enum_type_id,)).fetchone():
        print('  - [SKIP] enum_type %s' % enum_type_id)
        return False
    conn.execute(
        'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
        "description, created_at) VALUES (?, ?, 'business', 'extensible', NULL, ?, "
        "datetime('now'))" % ENUM_TYPE_TABLE,
        (enum_type_id, enum_type_name, enum_type_name))
    print('  + INSERT enum_type %s' % enum_type_id)
    return True


def _append_enum_values(conn, enum_type_id, values):
    """按 code 判重追加枚举值；sort_order 续接该类型当前最大值。"""
    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
        (enum_type_id,)).fetchone()
    sort_order = int(row[0] or 0)
    for code, name, name_en in values:
        if conn.execute(
                'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                (enum_type_id, code)).fetchone():
            print('  - [SKIP] enum_value %s.%s' % (enum_type_id, code))
            continue
        sort_order += 1
        conn.execute(
            'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
            "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
            "datetime('now'))" % ENUM_VALUE_TABLE,
            (enum_type_id, code, name, name_en, sort_order))
        print('  + INSERT enum_value %s.%s' % (enum_type_id, code))


def _do_enums(conn):
    if not (_has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in NEW_ENUMS:
        _insert_enum_type(conn, enum_type_id, enum_type_name)
        _append_enum_values(conn, enum_type_id, values)
    for enum_type_id, values in EXTRA_ENUM_VALUES:
        if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                            (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s 不存在（先跑 v490）' % enum_type_id)
            continue
        _append_enum_values(conn, enum_type_id, values)


def _do_permissions(conn):
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] permissions 不存在')
        return
    columns = _columns(conn, PERMISSION_TABLE)
    insert_cols = [c for c in ('code', 'name', 'resource_type', 'action') if c in columns]
    for code, name in PERMISSION_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=? LIMIT 1' % PERMISSION_TABLE,
                        [code]).fetchone():
            print('  - [SKIP] 权限码 %s' % code)
            continue
        values = {'code': code, 'name': name,
                  'resource_type': code.split(':', 1)[0],
                  'action': code.split(':', 1)[1]}
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (PERMISSION_TABLE, ', '.join(insert_cols),
               ', '.join('?' for _ in insert_cols)),
            [values[c] for c in insert_cols])
        print('  + INSERT 权限码 %s' % code)


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v520] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v520] 开始: 计件枚举种子 + 动作权限码')
        conn.execute('BEGIN IMMEDIATE')
        _do_enums(conn)
        _do_permissions(conn)
        conn.commit()
        print('[v520] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    """校验枚举值/权限码落地完整（只读，不提交事务）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v520 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems = []
        for enum_type_id, _name, values in NEW_ENUMS:
            for code, _label, _en in values:
                if not conn.execute(
                        'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                        (enum_type_id, code)).fetchone():
                    problems.append('%s.%s 缺失' % (enum_type_id, code))
        for enum_type_id, values in EXTRA_ENUM_VALUES:
            for code, _label, _en in values:
                if not conn.execute(
                        'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                        (enum_type_id, code)).fetchone():
                    problems.append('%s.%s 缺失' % (enum_type_id, code))
        for code, _name in PERMISSION_SEED:
            if not conn.execute(
                    'SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                    (code,)).fetchone():
                problems.append('权限码 %s 缺失' % code)
        if problems:
            print('[v520 verify] FAIL: %s' % '; '.join(problems))
            return False
        print('[v520 verify] OK')
        return True
    finally:
        conn.close()


def rollback(db_path):
    """删除本迁移新增的枚举值、枚举类型与权限码（幂等）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v520 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for enum_type_id, _name, values in NEW_ENUMS:
            for code, _label, _en in values:
                conn.execute(
                    'DELETE FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                    (enum_type_id, code))
            conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE, (enum_type_id,))
        for enum_type_id, values in EXTRA_ENUM_VALUES:
            for code, _label, _en in values:
                conn.execute(
                    'DELETE FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                    (enum_type_id, code))
        for code, _name in PERMISSION_SEED:
            conn.execute('DELETE FROM %s WHERE code=?' % PERMISSION_TABLE, (code,))
        conn.commit()
        print('[v520 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    migrate(target)