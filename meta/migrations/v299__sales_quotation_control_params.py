# -*- coding: utf-8 -*-
"""[v299 2026-11-17] 销售报价单控制参数种子

依据:
  docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4 §4.7 / §5.2 / §7.3

范围:
  control_parameter_defs 5 条（domain=sales，target_bo=sales_quotation）:
    quote_default_validity_days      int      默认 30   新建报价默认有效期天数
    quote_allow_multiple_conversion  bool     默认 0    是否允许多次转化
    quote_conversion_qty_tolerance   decimal  默认 100  累计转化数量上限（%）
    quote_min_margin_percent         decimal  默认空    P2：最低毛利（未配不校验）
    quote_accept_requires_proof      bool     默认 0    P2：接受前需客户接受凭证

  复用型参数（qty_required / price_required / default_incoterm）由既有种子提供，
  本迁移不重复定义。

幂等:
  按 code 先查后插；已存在则对齐定义并打印 [SKIP]。

回滚:
  按 code 删除上述 5 条定义；其 control_parameter_values 不在本迁移范围。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v299__sales_quotation_control_params'

PARAM_TABLE = 'control_parameter_defs'
SCOPE_BO = 'sales_quotation'
DOMAIN = 'sales'

#: (code, name, value_type, default_value, description)
PARAMS = (
    (
        'quote_default_validity_days', '报价默认有效期天数', 'int', '30',
        '新建报价未指定 valid_to 时，按 quote_date + N 天补默认（R-SQ-4）',
    ),
    (
        'quote_allow_multiple_conversion', '报价允许多次转化', 'bool', '0',
        '关闭时每张报价仅可转一次订单；开启后按累计数量容差校验（R-SQ-10）',
    ),
    (
        'quote_conversion_qty_tolerance', '报价累计转化数量容差', 'decimal', '100',
        '多次转化时每行累计数量上限 = 报价数量 × N%（100 = 不可超）',
    ),
    (
        'quote_min_margin_percent', '报价最低毛利百分比', 'decimal', '',
        'P2：低于该毛利的报价禁止提交（未配置不校验；毛利读 calc_result）',
    ),
    (
        'quote_accept_requires_proof', '报价接受需客户凭证', 'bool', '0',
        'P2：开启时接受前必须存在 customer_acceptance 类别附件',
    ),
)

PARAM_CODES = tuple(param[0] for param in PARAMS)


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table]).fetchone()
    return row is not None


def _param_id(conn, code):
    row = conn.execute('SELECT id FROM %s WHERE code = ?' % PARAM_TABLE,
                       [code]).fetchone()
    return row[0] if row else None


def _do_params(conn):
    if not _table_exists(conn, PARAM_TABLE):
        raise RuntimeError('缺少表 %s' % PARAM_TABLE)
    written = 0
    for (code, name, value_type, default_value, description) in PARAMS:
        existing = _param_id(conn, code)
        if existing:
            conn.execute(
                'UPDATE %s SET name = ?, domain = ?, value_type = ?, '
                'target_bo = ?, default_value = ?, status = ?, description = ? '
                'WHERE id = ?' % PARAM_TABLE,
                [name, DOMAIN, value_type, SCOPE_BO, default_value,
                 'active', description, existing])
            print('[v299] SKIP: 参数 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, target_bo, '
            'default_value, status, description, created_at) '
            "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, datetime('now'))"
            % PARAM_TABLE,
            [code, name, DOMAIN, value_type, SCOPE_BO, default_value, description])
        written += 1
        print('[v299] CREATE: 参数 %s' % code)
    return written


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v299] 开始: 销售报价单控制参数')
    conn = _connect(db_path)
    try:
        _do_params(conn)
        conn.commit()
        print('[v299] 完成: 销售报价单控制参数')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        if not _table_exists(conn, PARAM_TABLE):
            print('[v299 verify] FAIL: 缺少表 %s' % PARAM_TABLE)
            return False
        problems = []
        for code, _name, _value_type, _default, _description in PARAMS:
            row = conn.execute(
                'SELECT domain, target_bo, status FROM %s WHERE code = ?'
                % PARAM_TABLE, [code]).fetchone()
            if not row:
                problems.append('缺参数 %s' % code)
                continue
            if row[0] != DOMAIN or row[1] != SCOPE_BO:
                problems.append('参数 %s 维度不符' % code)
            if row[2] != 'active':
                problems.append('参数 %s 未启用' % code)
        for problem in problems:
            print('[v299 verify] FAIL: %s' % problem)
        if problems:
            return False
        print('[v299 verify] OK: %d 个控制参数' % len(PARAMS))
        return True
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        if _table_exists(conn, PARAM_TABLE):
            for code in PARAM_CODES:
                conn.execute(
                    'DELETE FROM %s WHERE code = ?' % PARAM_TABLE, [code])
        conn.commit()
        print('[v299] 回滚完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v299__sales_quotation_control_params.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)
