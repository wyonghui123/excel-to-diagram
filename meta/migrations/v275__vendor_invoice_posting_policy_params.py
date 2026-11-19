"""[v275 2026-11-15] 采购发票过账策略参数（W12 R-VI-55 / R-VI-56）

依据:
  docs/specs/spec-vendor-invoice-object-model-2026-11-11.md
  §25.9 EXC-02 / EXC-03、§25.10 错误码与参数表、§25.11 W12

范围:
  control_parameter_defs 3 条（domain=procurement，target_bo=vendor_invoice）:
    vi_require_supplier_invoice_no  bool   默认 '1'  供应商发票号必填开关（R-VI-55）
    vi_period_open_months_back      int    默认 '2'  过账期间回溯月数（R-VI-56 下界）
    vi_posting_date_forward_days    int    默认 '0'  过账日期允许的未来天数（R-VI-56 上界）

幂等:
  按 code 先查后插；已存在则对齐定义（[SKIP]）。

回滚:
  按 code 删除 3 条参数定义（其 control_parameter_values 由外键/平台清理，不在本迁移范围）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v275__vendor_invoice_posting_policy_params'

PARAM_TABLE = 'control_parameter_defs'
SCOPE_BO = 'vendor_invoice'

#: (code, name, value_type, default_value, description)
PARAMS = (
    (
        'vi_require_supplier_invoice_no', '采购发票号必填开关', 'bool', '1',
        '开启时供应商发票号为空禁止提交/过账（R-VI-55）；关闭仅允许停留草稿',
    ),
    (
        'vi_period_open_months_back', '采购发票过账期间回溯月数', 'int', '2',
        '过账日期不得早于当前月往前推 N 个月的月初（R-VI-56）',
    ),
    (
        'vi_posting_date_forward_days', '采购发票过账日期未来天数', 'int', '0',
        '过账日期不得晚于系统日 + M 天（R-VI-56）',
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


def _columns(conn, table):
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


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
                [name, 'procurement', value_type, SCOPE_BO, default_value,
                 'active', description, existing])
            print('[v275] SKIP: 参数 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, target_bo, '
            'default_value, status, description, created_at) '
            "VALUES (?, ?, 'procurement', ?, ?, ?, 'active', ?, datetime('now'))"
            % PARAM_TABLE,
            [code, name, value_type, SCOPE_BO, default_value, description])
        written += 1
        print('[v275] CREATE: 参数 %s' % code)
    return written


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v275] 开始: 采购发票过账策略参数（W12）')
    conn = _connect(db_path)
    try:
        _do_params(conn)
        conn.commit()
        print('[v275] 完成: 采购发票过账策略参数（W12）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    problems = []
    conn = _connect(db_path)
    try:
        if not _table_exists(conn, PARAM_TABLE):
            problems.append('缺少表 %s' % PARAM_TABLE)
        else:
            for (code, name, value_type, default_value, _desc) in PARAMS:
                row = conn.execute(
                    'SELECT name, value_type, default_value, status '
                    'FROM %s WHERE code = ?' % PARAM_TABLE, [code]).fetchone()
                if not row:
                    problems.append('缺少参数 %s' % code)
                    continue
                if row[0] != name:
                    problems.append('参数 %s name=%r（期望 %r）' % (code, row[0], name))
                if row[1] != value_type:
                    problems.append('参数 %s value_type=%r（期望 %r）'
                                    % (code, row[1], value_type))
                if str(row[2]) != str(default_value):
                    problems.append('参数 %s default_value=%r（期望 %r）'
                                    % (code, row[2], default_value))
                if row[3] != 'active':
                    problems.append('参数 %s status=%r（期望 active）' % (code, row[3]))
    finally:
        conn.close()
    if problems:
        for problem in problems:
            print('[v275] VERIFY FAIL: %s' % problem)
        return False
    print('[v275] VERIFY OK: %d 条参数' % len(PARAMS))
    return True


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v275] 开始: 回滚采购发票过账策略参数（W12）')
    conn = _connect(db_path)
    try:
        if _table_exists(conn, PARAM_TABLE):
            placeholders = ', '.join('?' for _ in PARAM_CODES)
            conn.execute('DELETE FROM %s WHERE code IN (%s)'
                         % (PARAM_TABLE, placeholders), list(PARAM_CODES))
        conn.commit()
        print('[v275] 完成: 回滚采购发票过账策略参数（W12）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()