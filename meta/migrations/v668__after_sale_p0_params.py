# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 控制参数与业务字典（enum_types / enum_values）按平台既有口径直写。
"""v668 —— 交易域售后 P0：6 条控制参数 + 3 组业务字典。

依据:
  docs/specs/spec-commerce-after-sales-customer-service-2026-12-17.md §2.4 / §4.4 / §8 T1

内容:
  · control_parameter_defs 6 条（domain='sales'，默认值与代码兜底一致）:
      after_sale.window_days              7
      after_sale.platform_sla_hours       48
      after_sale.platform_warn_hours      12
      after_sale.refund_approval_amount   1000
      after_sale.cancel_fee_rate          0
      after_sale.cancel_fee_fixed         0
  · enum_types + enum_values（extensible 业务字典）:
      after_sale_return_reason / after_sale_reject_reason /
      after_sale_negotiation_result

幂等: 参数按 (tenant_id, code) 先查后对齐；枚举按 id / (enum_type_id, code) 判重。
回滚: 删除 6 条参数与 3 组业务字典枚举。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
)

MIGRATION_NAME = 'v668__after_sale_p0_params'
SEED_AT = '2026-12-17 00:00:00'

TENANT_ID = 1
PARAM_TABLE = 'control_parameter_defs'
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'

#: (code, name, value_type, default_value, description)
PARAMS = (
    ('after_sale.window_days', '售后退货窗口天数', 'number', '7',
     '无店铺/渠道规则时默认可退窗口天数（替代 DEFAULT_WINDOW_DAYS）'),
    ('after_sale.platform_sla_hours', '平台售后处理时限（小时）', 'number', '48',
     '无平台配置时默认平台售后 SLA 小时数（替代 DEFAULT_PLATFORM_SLA_HOURS）'),
    ('after_sale.platform_warn_hours', '平台售后超时预警提前量（小时）', 'number',
     '12', '平台时限任务预警提前小时数（platform_warn_at）'),
    ('after_sale.refund_approval_amount', '退款审批金额阈值', 'decimal', '1000',
     '退款金额超过该阈值须走审批（case_action approval_pending）'),
    ('after_sale.cancel_fee_rate', '取消手续费率', 'decimal', '0',
     '取消单按比例收取的手续费率（0 表示不收）'),
    ('after_sale.cancel_fee_fixed', '取消固定手续费', 'decimal', '0',
     '取消单固定手续费金额（0 表示不收）'),
)

#: (enum_type_id, name, [(code, name, name_en)])
BUSINESS_ENUMS = (
    ('after_sale_return_reason', '售后退货原因', (
        ('QUALITY_ISSUE', '质量问题', 'QUALITY_ISSUE'),
        ('WRONG_ITEM', '错发漏发', 'WRONG_ITEM'),
        ('DAMAGED', '运输破损', 'DAMAGED'),
        ('NOT_AS_DESCRIBED', '描述不符', 'NOT_AS_DESCRIBED'),
        ('CHANGED_MIND', '七天无理由', 'CHANGED_MIND'),
        ('OTHER', '其他', 'OTHER'),
    )),
    ('after_sale_reject_reason', '售后拒绝原因', (
        ('OUT_OF_WINDOW', '超过售后期限', 'OUT_OF_WINDOW'),
        ('ITEM_NOT_RETURNABLE', '商品不支持退货', 'ITEM_NOT_RETURNABLE'),
        ('QTY_EXCEEDED', '退货数量超限', 'QTY_EXCEEDED'),
        ('EVIDENCE_INSUFFICIENT', '举证不足', 'EVIDENCE_INSUFFICIENT'),
        ('INSPECTION_FAILED', '验货不通过', 'INSPECTION_FAILED'),
        ('ALREADY_REFUNDED', '已退款', 'ALREADY_REFUNDED'),
        ('OTHER', '其他', 'OTHER'),
    )),
    ('after_sale_negotiation_result', '售后协商结果', (
        ('ACCEPTED', '接受', 'ACCEPTED'),
        ('REJECTED', '拒绝', 'REJECTED'),
        ('PARTIAL', '部分接受', 'PARTIAL'),
        ('ESCALATED', '升级仲裁', 'ESCALATED'),
        ('TIMEOUT', '超时', 'TIMEOUT'),
    )),
)

ENUM_TYPE_IDS = tuple(item[0] for item in BUSINESS_ENUMS)


def _has_table(conn, name):
    return _ms_has_table(conn, name)


def _columns(conn, table):
    try:
        return set(_ms_table_columns(conn, table))
    except Exception:  # noqa: BLE001
        return set()


def _do_params(conn):
    if not _has_table(conn, PARAM_TABLE):
        print('  - [SKIP] %s 不存在，跳过参数播种' % PARAM_TABLE)
        return 0
    cols = _columns(conn, PARAM_TABLE)
    has_tenant = 'tenant_id' in cols
    written = 0
    for code, name, value_type, default_value, description in PARAMS:
        if has_tenant:
            row = conn.execute(
                'SELECT id FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
                (TENANT_ID, code)).fetchone()
        else:
            row = conn.execute(
                'SELECT id FROM %s WHERE code=?' % PARAM_TABLE,
                (code,)).fetchone()
        if row:
            updates = {
                'name': name, 'domain': 'sales', 'value_type': value_type,
                'default_value': default_value, 'status': 'active',
                'description': description,
            }
            updates = {k: v for k, v in updates.items() if k in cols}
            if updates:
                conn.execute(
                    'UPDATE %s SET %s WHERE id=?' % (
                        PARAM_TABLE, ', '.join('%s=?' % k for k in updates)),
                    list(updates.values()) + [row[0]])
            print('  - [SKIP] 参数 %s 已存在（已对齐定义）' % code)
            continue
        record = {
            'code': code, 'name': name, 'domain': 'sales',
            'value_type': value_type, 'default_value': default_value,
            'status': 'active', 'description': description,
            'tenant_id': TENANT_ID,
        }
        keys = [k for k in record if k in cols]
        if 'created_at' in cols:
            sql = ("INSERT INTO %s (%s, created_at) VALUES (%s, ?)"
                   % (PARAM_TABLE, ', '.join(keys),
                      ', '.join('?' for _ in keys)))
            params = [record[k] for k in keys] + [SEED_AT]
        else:
            sql = ('INSERT INTO %s (%s) VALUES (%s)'
                   % (PARAM_TABLE, ', '.join(keys),
                      ', '.join('?' for _ in keys)))
            params = [record[k] for k in keys]
        conn.execute(sql, params)
        print('  + INSERT 参数 %s' % code)
        written += 1
    return written


def _do_enums(conn):
    if not (_has_table(conn, ENUM_TYPE_TABLE)
            and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return 0
    written = 0
    for enum_type_id, enum_type_name, values in BUSINESS_ENUMS:
        if not conn.execute(
                'SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                (enum_type_id,)).fetchone():
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
                "description, created_at) VALUES (?, ?, 'business', 'extensible', "
                'NULL, ?, ?)' % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, enum_type_name, SEED_AT))
            print('  + INSERT enum_type %s' % enum_type_id)
        row = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
            % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
        sort_order = int(row[0] or 0)
        for code, name, name_en in values:
            if conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                continue
            sort_order += 1
            conn.execute(
                'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
                'is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, ?)'
                % ENUM_VALUE_TABLE,
                (enum_type_id, code, name, name_en, sort_order, SEED_AT))
            written += 1
    return written


def migrate_conn(conn):
    params = _do_params(conn)
    enums = _do_enums(conn)
    print('  + after_sale P0 params=%d enum_values=%d' % (params, enums))
    return {'params': params, 'enum_values': enums}


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v668] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v668] 开始: 交易域售后 P0 控制参数与业务字典')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v668] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    problems = []
    if not _has_table(conn, PARAM_TABLE):
        problems.append('缺表 %s' % PARAM_TABLE)
    else:
        has_tenant = 'tenant_id' in _columns(conn, PARAM_TABLE)
        for code, *_rest in PARAMS:
            if has_tenant:
                found = conn.execute(
                    'SELECT 1 FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
                    (TENANT_ID, code)).fetchone()
            else:
                found = conn.execute(
                    'SELECT 1 FROM %s WHERE code=?' % PARAM_TABLE,
                    (code,)).fetchone()
            if not found:
                problems.append('缺参数: %s' % code)
    if not _has_table(conn, ENUM_TYPE_TABLE):
        problems.append('缺表 %s' % ENUM_TYPE_TABLE)
    else:
        for enum_type_id in ENUM_TYPE_IDS:
            if not conn.execute(
                    'SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                    (enum_type_id,)).fetchone():
                problems.append('缺 enum_type: %s' % enum_type_id)
    if problems:
        print('[v668 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v668 verify] OK: 6 参数 / 3 业务字典')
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
        print('[v599 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, PARAM_TABLE):
            has_tenant = 'tenant_id' in _columns(conn, PARAM_TABLE)
            for code, *_rest in PARAMS:
                if has_tenant:
                    conn.execute(
                        'DELETE FROM %s WHERE tenant_id=? AND code=?'
                        % PARAM_TABLE, (TENANT_ID, code))
                else:
                    conn.execute(
                        'DELETE FROM %s WHERE code=?' % PARAM_TABLE, (code,))
        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id in ENUM_TYPE_IDS:
                conn.execute(
                    'DELETE FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                    (enum_type_id,))
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id in ENUM_TYPE_IDS:
                conn.execute(
                    'DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                    (enum_type_id,))
        conn.commit()
        print('[v668 rollback] 已回滚参数与业务字典')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
