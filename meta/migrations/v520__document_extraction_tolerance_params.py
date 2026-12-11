# -*- coding: utf-8 -*-
"""[v520 2026-12-11] 发票抽取预检容差下沉为控制参数

依据:
  docs/superpowers/specs/2026-12-04-domain-generalization（元数据化候选）
  原值散落在 `meta/services/document_extraction/draft_service.py` 常量：
  AMOUNT_TOLERANCE / LINES_TOLERANCE_RATE / LINES_TOLERANCE_MAX。

范围:
  control_parameter_defs 3 条（默认值与代码原常量一致，行为零变化）:
    document_extraction_amount_tolerance        decimal 默认 0.02  domain=tolerance
    document_extraction_lines_tolerance_rate    decimal 默认 0.01  domain=tolerance
    document_extraction_lines_tolerance_max     decimal 默认 0.5   domain=tolerance

  参数为全局政策（不绑定单一 BO），target_bo 置空；值维度留空时
  `read_parameter` 回退 default_value。

幂等:
  按 (tenant_id, code) 先查后插；已存在则对齐定义并打印 [SKIP]。

回滚:
  按 code 删除上述 3 条定义；control_parameter_values 中的覆盖值一并删除。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v520__document_extraction_tolerance_params'

PARAM_TABLE = 'control_parameter_defs'
VALUE_TABLE = 'control_parameter_values'
TENANT_ID = 1

#: (code, name, domain, value_type, default_value, description)
PARAMS = (
    (
        'document_extraction_amount_tolerance', '发票抽取价税合计容差',
        'tolerance', 'decimal', '0.02',
        'V-DE-01 头价税合计与金额+税额差额的绝对容差',
    ),
    (
        'document_extraction_lines_tolerance_rate', '发票抽取行合计相对容差',
        'tolerance', 'decimal', '0.01',
        'V-DE-02 行价税合计与头合计的相对容差（0.01 = 1%）',
    ),
    (
        'document_extraction_lines_tolerance_max', '发票抽取行合计容差上限',
        'tolerance', 'decimal', '0.5',
        'V-DE-02 相对容差换算后的绝对上限',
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
    row = conn.execute(
        'SELECT id FROM %s WHERE tenant_id = ? AND code = ?' % PARAM_TABLE,
        [TENANT_ID, code]).fetchone()
    return row[0] if row else None


def _do_params(conn):
    if not _table_exists(conn, PARAM_TABLE):
        raise RuntimeError('缺少表 %s' % PARAM_TABLE)
    written = 0
    for (code, name, domain, value_type, default_value, description) in PARAMS:
        existing = _param_id(conn, code)
        if existing:
            conn.execute(
                'UPDATE %s SET name = ?, domain = ?, value_type = ?, '
                'default_value = ?, status = ?, description = ? WHERE id = ?'
                % PARAM_TABLE,
                [name, domain, value_type, default_value, 'active',
                 description, existing])
            print('[v520] SKIP: 参数 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, default_value, '
            'status, description, tenant_id, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))"
            % PARAM_TABLE,
            [code, name, domain, value_type, default_value, description,
             TENANT_ID])
        written += 1
        print('[v520] CREATE: 参数 %s' % code)
    return written


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v520] 开始: 发票抽取预检容差控制参数')
    conn = _connect(db_path)
    try:
        _do_params(conn)
        conn.commit()
        print('[v520] 完成: 发票抽取预检容差控制参数')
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
            print('[v520 verify] FAIL: 缺少表 %s' % PARAM_TABLE)
            return False
        problems = []
        for (code, _name, domain, _value_type, default_value,
             _description) in PARAMS:
            row = conn.execute(
                'SELECT domain, default_value, status FROM %s '
                'WHERE tenant_id = ? AND code = ?' % PARAM_TABLE,
                [TENANT_ID, code]).fetchone()
            if not row:
                problems.append('缺参数 %s' % code)
                continue
            if row[0] != domain:
                problems.append('参数 %s 域不符（实际 %s）' % (code, row[0]))
            if str(row[1]) != default_value:
                problems.append('参数 %s 默认值不符（实际 %s）' % (code, row[1]))
            if row[2] != 'active':
                problems.append('参数 %s 未启用' % code)
        for problem in problems:
            print('[v520 verify] FAIL: %s' % problem)
        if problems:
            return False
        print('[v520 verify] OK: %d 个控制参数' % len(PARAMS))
        return True
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        if _table_exists(conn, VALUE_TABLE):
            for code in PARAM_CODES:
                conn.execute(
                    'DELETE FROM %s WHERE control_parameter_id IN '
                    '(SELECT id FROM %s WHERE tenant_id = ? AND code = ?)'
                    % (VALUE_TABLE, PARAM_TABLE), [TENANT_ID, code])
        if _table_exists(conn, PARAM_TABLE):
            for code in PARAM_CODES:
                conn.execute(
                    'DELETE FROM %s WHERE tenant_id = ? AND code = ?'
                    % PARAM_TABLE, [TENANT_ID, code])
        conn.commit()
        print('[v520] 回滚完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v520__document_extraction_tolerance_params.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)