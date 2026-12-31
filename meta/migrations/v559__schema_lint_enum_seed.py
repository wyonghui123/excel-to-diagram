# -*- coding: utf-8 -*-
"""v559 —— 补齐 schema lint LINT-2 引用的枚举类型种子。

依据:
  meta/tools/schema_lint.py（LINT-2：enum_values 必须配已注册的 value_help.source）
  meta/schemas/location.yaml / inventory_count.yaml / stock_segment_stocking_policy.yaml
  meta/schemas/freight_order.yaml / piece_rate_warning.yaml

内容:
  1. 新枚举类型: stocking_type（7 值）、freight_order_status（4 值）、
     piece_rate_warning_severity（2 值）；
  2. 既有枚举类型 stock_segment_type 追加 supplier_custody（v395 起参与 CHECK 约束，
     但 v205 的枚举种子未同步）。

幂等: 按 enum_type id / (enum_type_id, code) 判重，已存在则 [SKIP]。
回滚: 删除本迁移新增的枚举值与枚举类型。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v559__schema_lint_enum_seed'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'

#: 新增枚举类型: (enum_type_id, 中文名, ((code, name, name_en), ...))
NEW_ENUMS = (
    ('stocking_type', '库位用途', (
        ('standard', '标准存储', 'STANDARD'),
        ('transit', '在途', 'TRANSIT'),
        ('qc_hold', '质检冻结', 'QC_HOLD'),
        ('receiving', '收货暂存', 'RECEIVING'),
        ('line_side', '线边', 'LINE_SIDE'),
        ('service_van', '服务车', 'SERVICE_VAN'),
        ('returns', '退货', 'RETURNS'),
    )),
    ('freight_order_status', '运费单状态', (
        ('draft', '草稿', 'DRAFT'),
        ('rated', '已计费', 'RATED'),
        ('invoiced', '已开票', 'INVOICED'),
        ('closed', '已关闭', 'CLOSED'),
    )),
    ('piece_rate_warning_severity', '计件预警严重级别', (
        ('WARN', '提示', 'WARN'),
        ('BLOCK', '阻断', 'BLOCK'),
    )),
)

#: 既有枚举类型追加值: (enum_type_id, ((code, name, name_en), ...))
EXTRA_ENUM_VALUES = (
    ('stock_segment_type', (
        ('supplier_custody', '供应商保管', 'SUPPLIER_CUSTODY'),
    )),
)


def _has_table(conn, name):
    from meta.migrations._migration_schema import has_table
    return has_table(conn, name)


def _insert_values(conn, enum_type_id, values):
    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
        % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
    sort_order = int(row[0] or 0)
    for code, name, name_en in values:
        if conn.execute(
                'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
            print('  - [SKIP] enum_value %s.%s' % (enum_type_id, code))
            continue
        sort_order += 1
        conn.execute(
            'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
            "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
            "datetime('now'))" % ENUM_VALUE_TABLE,
            (enum_type_id, code, name, name_en, sort_order))
        print('  + INSERT enum_value %s.%s' % (enum_type_id, code))


def migrate_conn(conn):
    """在已打开连接上播种枚举（内存库 / 测试用；事务由调用方控制）。"""
    if not (_has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return True
    for enum_type_id, enum_type_name, values in NEW_ENUMS:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
                "description, created_at) VALUES (?, ?, 'business', 'extensible', NULL, ?, "
                "datetime('now'))" % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, enum_type_name))
            print('  + INSERT enum_type %s' % enum_type_id)
        _insert_values(conn, enum_type_id, values)
    for enum_type_id, values in EXTRA_ENUM_VALUES:
        if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                            (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s 不存在，跳过追增值' % enum_type_id)
            continue
        _insert_values(conn, enum_type_id, values)
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v559] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v559] 开始: schema lint 枚举种子')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v559] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _verify_values(conn, enum_type_id, values, problems):
    if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
        problems.append('缺枚举类型: %s' % enum_type_id)
        return
    codes = {row[0] for row in conn.execute(
        'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
        (enum_type_id,)).fetchall()}
    miss = [v[0] for v in values if v[0] not in codes]
    if miss:
        problems.append('枚举 %s 缺值: %s' % (enum_type_id, ', '.join(miss)))


def verify_conn(conn):
    if not _has_table(conn, ENUM_TYPE_TABLE):
        print('[v559 verify] [SKIP] enum_types 不存在（快照库走 schema 建表）')
        return True
    problems = []
    for enum_type_id, _, values in NEW_ENUMS:
        _verify_values(conn, enum_type_id, values, problems)
    for enum_type_id, values in EXTRA_ENUM_VALUES:
        _verify_values(conn, enum_type_id, values, problems)
    if problems:
        print('[v559 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v559 verify] OK: 3 个枚举类型 / 14 个枚举值')
    return True


def rollback_conn(conn) -> bool:
    if _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, _, _ in NEW_ENUMS:
            conn.execute('DELETE FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                         (enum_type_id,))
        for enum_type_id, values in EXTRA_ENUM_VALUES:
            for code, _, _ in values:
                conn.execute(
                    'DELETE FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code))
    if _has_table(conn, ENUM_TYPE_TABLE):
        for enum_type_id, _, _ in NEW_ENUMS:
            conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                         (enum_type_id,))
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v559 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        print('[v559 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback