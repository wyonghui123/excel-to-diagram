# -*- coding: utf-8 -*-
"""[v525 2026-12-12] 资质复审窗口下沉为控制参数

依据:
  docs/superpowers/specs/2026-12-04-domain-generalization（元数据化候选）
  原值散落在 `meta/services/qualification_recertification_service.py` 常量：
  EXPIRING_WINDOW_DAYS（进入 expiring 的提前量与扫描窗口，默认 90 天）。

范围:
  control_parameter_defs 1 条（默认值与代码原常量一致，行为零变化）:
    hcm_qualification_expiring_window_days  int 默认 90  domain=platform

  参数为全局政策（不绑定单一 BO），target_bo 置空；值维度留空时
  `read_parameter` 回退 default_value。

幂等:
  按 (tenant_id, code) 先查后插；已存在则对齐定义并打印 [SKIP]。

回滚:
  按 code 删除该定义；control_parameter_values 中的覆盖值一并删除。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v525__qualification_recertification_params'

PARAM_TABLE = 'control_parameter_defs'
VALUE_TABLE = 'control_parameter_values'
TENANT_ID = 1

#: (code, name, domain, value_type, default_value, description)
PARAMS = (
    (
        'hcm_qualification_expiring_window_days', '资质复审提前量（天）',
        'platform', 'int', '90',
        '资质持有记录进入 expiring 的提前量，同时是复审任务扫描窗口（§5.2）',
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
            print('[v525] SKIP: 参数 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, default_value, '
            'status, description, tenant_id, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))"
            % PARAM_TABLE,
            [code, name, domain, value_type, default_value, description,
             TENANT_ID])
        written += 1
        print('[v525] CREATE: 参数 %s' % code)
    return written


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v525] 开始: 资质复审窗口控制参数')
    conn = _connect(db_path)
    try:
        _do_params(conn)
        conn.commit()
        print('[v525] 完成: 资质复审窗口控制参数')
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
            print('[v525 verify] FAIL: 缺少表 %s' % PARAM_TABLE)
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
            print('[v525 verify] FAIL: %s' % problem)
        if problems:
            return False
        print('[v525 verify] OK: %d 个控制参数' % len(PARAMS))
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
        print('[v525] 回滚完成')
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
        print('用法: python v525__qualification_recertification_params.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)