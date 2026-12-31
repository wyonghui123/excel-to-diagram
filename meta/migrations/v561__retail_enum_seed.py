# -*- coding: utf-8 -*-
"""v561 —— 零售 R1b：门店与班次枚举种子。

依据:
  docs/specs/spec-retail-module-scope-2026-12-13.md §12.1（R1b）
  · tender_type 走 DB 枚举（extensible），门店可增支付方式；因此
    store_shift_declarations / retail_payments 的 tender_type **不写 CHECK 约束**
  · 其余为 R1 六表引用的内部状态枚举（值集一期固定）

内容: 9 个枚举类型 / 25 个枚举值
  store_franchise_type(3) / store_price_control_mode(3) / store_profile_status(3) /
  store_calendar_status(3) / store_cash_register_status(2) / store_shift_status(5) /
  shift_declaration_type(2) / cash_drawer_session_status(2) / tender_type(6)

幂等: 按 enum_type id / (enum_type_id, code) 判重，已存在则 [SKIP]。
回滚: 删除本迁移新增的枚举值与枚举类型。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v561__retail_enum_seed'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'

#: 新增枚举类型: (enum_type_id, 中文名, 可变性, ((code, name, name_en), ...))
#:   可变性取值域受 enum_types 约束限制：fullEditable / extensible / locked
#:   locked = 内部状态机，后台不可增删值；extensible = 门店可增值
NEW_ENUMS = (
    ('store_franchise_type', '门店经营类型', 'locked', (
        ('direct', '直营', 'DIRECT'),
        ('franchise', '加盟', 'FRANCHISE'),
        ('joint', '联营', 'JOINT'),
    )),
    ('store_price_control_mode', '门店价格管控模式', 'locked', (
        ('central', '总部定价', 'CENTRAL'),
        ('store_editable', '门店可改', 'STORE_EDITABLE'),
        ('store_range', '区间内可改', 'STORE_RANGE'),
    )),
    ('store_profile_status', '门店经营状态', 'locked', (
        ('active', '营业中', 'ACTIVE'),
        ('suspended', '暂停营业', 'SUSPENDED'),
        ('closed', '已关店', 'CLOSED'),
    )),
    ('store_calendar_status', '门店营业日历状态', 'locked', (
        ('open', '正常营业', 'OPEN'),
        ('closed', '临时闭店', 'CLOSED'),
        ('holiday', '节假日', 'HOLIDAY'),
    )),
    ('store_cash_register_status', '收银台状态', 'locked', (
        ('active', '启用', 'ACTIVE'),
        ('inactive', '停用', 'INACTIVE'),
    )),
    ('store_shift_status', '收银班次状态', 'locked', (
        ('open', '营业中', 'OPEN'),
        ('suspended', '挂起', 'SUSPENDED'),
        ('blind_closed', '已盲关', 'BLIND_CLOSED'),
        ('closed', '已关账', 'CLOSED'),
        ('voided', '已作废', 'VOIDED'),
    )),
    ('shift_declaration_type', '班次声明类型', 'locked', (
        ('start_amount', '起始金额', 'START_AMOUNT'),
        ('tender_declaration', '支付方式声明', 'TENDER_DECLARATION'),
    )),
    ('cash_drawer_session_status', '钱箱会话状态', 'locked', (
        ('open', '开箱', 'OPEN'),
        ('closed', '关箱', 'CLOSED'),
    )),
    # extensible: 门店可增（储值卡 / 积分 / 团购券…），故对应字段不生成 CHECK 约束
    ('tender_type', '支付方式', 'extensible', (
        ('cash', '现金', 'CASH'),
        ('card', '银行卡', 'CARD'),
        ('wechat', '微信', 'WECHAT'),
        ('alipay', '支付宝', 'ALIPAY'),
        ('voucher', '券', 'VOUCHER'),
        ('other', '其他', 'OTHER'),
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
    for enum_type_id, enum_type_name, mutability, values in NEW_ENUMS:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
                "description, created_at) VALUES (?, ?, 'business', ?, NULL, ?, "
                "datetime('now'))" % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, mutability, enum_type_name))
            print('  + INSERT enum_type %s' % enum_type_id)
        _insert_values(conn, enum_type_id, values)
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v561] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v561] 开始: 零售 R1b 枚举种子')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v561] 迁移提交完成')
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
        print('[v561 verify] [SKIP] enum_types 不存在（快照库走 schema 建表）')
        return True
    problems = []
    for enum_type_id, _, _, values in NEW_ENUMS:
        _verify_values(conn, enum_type_id, values, problems)
    if problems:
        print('[v561 verify] FAIL: ' + '；'.join(problems))
        return False
    total = sum(len(values) for _, _, _, values in NEW_ENUMS)
    print('[v561 verify] OK: %d 个枚举类型 / %d 个枚举值'
          % (len(NEW_ENUMS), total))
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


def rollback_conn(conn):
    if _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, _, _, _ in NEW_ENUMS:
            conn.execute('DELETE FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                         (enum_type_id,))
    if _has_table(conn, ENUM_TYPE_TABLE):
        for enum_type_id, _, _, _ in NEW_ENUMS:
            conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                         (enum_type_id,))
    return True


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v561 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        print('[v561 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback
