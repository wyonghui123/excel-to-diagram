# -*- coding: utf-8 -*-
"""[v300 2026-12-11] 领域政策值下沉为控制参数（PII 导出 / 外协结算对账）

依据:
  docs/superpowers/specs/2026-12-04-domain-generalization（元数据化候选）
  原值散落在服务模块常量：pii_export_service.MAX_EXPORT_ROWS、
  external_worker_settlement_service.AMOUNT_TOLERANCE_ABS/RATE。

范围:
  control_parameter_defs 3 条（默认值与代码原常量一致，行为零变化）:
    pii_export_max_rows                          int     默认 5000   domain=platform
    external_worker_settlement_tolerance_abs     decimal 默认 0.01   domain=procurement
    external_worker_settlement_tolerance_rate    decimal 默认 0.01   domain=procurement

  参数为全局政策（不绑定单一 BO），target_bo 置空。

幂等:
  按 (tenant_id, code) 先查后插；已存在则对齐定义并打印 [SKIP]。

回滚:
  按 code 删除上述 3 条定义；control_parameter_values 中的覆盖值一并删除。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v300__domain_policy_control_params'

PARAM_TABLE = 'control_parameter_defs'
VALUE_TABLE = 'control_parameter_values'
TENANT_ID = 1

#: (code, name, domain, value_type, default_value, description)
PARAMS = (
    (
        'pii_export_max_rows', 'PII 单次导出行数上限', 'platform', 'int', '5000',
        '单次 PII 导出允许的最大行数，防止内存与审计放大',
    ),
    (
        'external_worker_settlement_tolerance_abs', '外协结算金额绝对容差',
        'procurement', 'decimal', '0.01',
        '供应商发票与工时汇总对账的绝对容差；最终容差取绝对与相对的最大值',
    ),
    (
        'external_worker_settlement_tolerance_rate', '外协结算金额相对容差',
        'procurement', 'decimal', '0.01',
        '对账相对容差（0.01 = 1%）；最终容差取绝对与相对的最大值',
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
            print('[v300] SKIP: 参数 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, default_value, '
            'status, description, tenant_id, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))"
            % PARAM_TABLE,
            [code, name, domain, value_type, default_value, description,
             TENANT_ID])
        written += 1
        print('[v300] CREATE: 参数 %s' % code)
    return written


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v300] 开始: 领域政策值控制参数')
    conn = _connect(db_path)
    try:
        _do_params(conn)
        conn.commit()
        print('[v300] 完成: 领域政策值控制参数')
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
            print('[v300 verify] FAIL: 缺少表 %s' % PARAM_TABLE)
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
            print('[v300 verify] FAIL: %s' % problem)
        if problems:
            return False
        print('[v300 verify] OK: %d 个控制参数' % len(PARAMS))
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
        print('[v300] 回滚完成')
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
        print('用法: python v300__domain_policy_control_params.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)