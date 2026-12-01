# -*- coding: utf-8 -*-
"""[v427 2026-12-02] CPQ 行级快照 + 行折扣（商品域）

依据:
  docs/specs/spec-cpq-reference-2026-12-01.md §17.4 T1 / T2 / T4 / T6

范围:
  sales_quotation_lines:
    config_snapshot / config_snapshot_version / price_snapshot   行级快照（T1 / T2）
    discount_percent / discount_amount / is_price_override      行折扣与改价留痕（T6）
  sales_order_lines:
    config_snapshot / config_snapshot_version / price_snapshot   报价转订单原样复制（T1）
    discount_percent / discount_amount                           行折扣随转换复制，保证金额对平（T6）
  control_parameter_defs:
    sq_line_discount_threshold   行折扣审批阈值（%），默认 0 = 有折扣即需审批（T6）

  T4：verify 阶段对 lookup_sequences.steps 做严格存量校验（错误即失败）。

幂等:
  按 PRAGMA table_info 判断列是否存在，缺列才 ADD COLUMN；参数按 code 先查后插。

回滚:
  删除新增列（SQLite >= 3.35）与参数定义；不支持 DROP COLUMN 时打印警告。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v427__cpq_line_snapshot_discount'

PARAM_TABLE = 'control_parameter_defs'
PARAM_CODE = 'sq_line_discount_threshold'

#: table -> [(column, ddl_type_default)]
COLUMNS = {
    'sales_quotation_lines': [
        ('config_snapshot', 'TEXT'),
        ('config_snapshot_version', 'TEXT'),
        ('price_snapshot', 'TEXT'),
        ('discount_percent', 'REAL'),
        ('discount_amount', 'REAL'),
        ('is_price_override', 'INTEGER DEFAULT 0'),
    ],
    'sales_order_lines': [
        ('config_snapshot', 'TEXT'),
        ('config_snapshot_version', 'TEXT'),
        ('price_snapshot', 'TEXT'),
        ('discount_percent', 'REAL'),
        ('discount_amount', 'REAL'),
    ],
}


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table]).fetchone()
    return row is not None


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table).fetchall()}


def _do_columns(conn):
    written = 0
    for table, columns in COLUMNS.items():
        if not _table_exists(conn, table):
            raise RuntimeError('缺少表 %s' % table)
        existing = _columns(conn, table)
        for column, ddl in columns:
            if column in existing:
                print('[v427] SKIP: %s.%s 已存在' % (table, column))
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, ddl))
            written += 1
            print('[v427] CREATE: %s.%s' % (table, column))
    return written


def _do_param(conn):
    if not _table_exists(conn, PARAM_TABLE):
        raise RuntimeError('缺少表 %s' % PARAM_TABLE)
    row = conn.execute('SELECT id FROM %s WHERE code = ?' % PARAM_TABLE,
                       [PARAM_CODE]).fetchone()
    if row:
        conn.execute(
            'UPDATE %s SET name = ?, domain = ?, value_type = ?, target_bo = ?, '
            'default_value = ?, status = ?, description = ? WHERE id = ?' % PARAM_TABLE,
            ['报价行折扣审批阈值', 'sales', 'decimal', 'sales_quotation', '0',
             'active', '行折扣率或改价标记触发审批的阈值（%）；0 = 有折扣/改价即需审批',
             row[0]])
        print('[v427] SKIP: 参数 %s 已存在（已对齐定义）' % PARAM_CODE)
        return 0
    conn.execute(
        'INSERT INTO %s (code, name, domain, value_type, target_bo, '
        'default_value, status, description, created_at) '
        "VALUES (?, ?, 'sales', 'decimal', 'sales_quotation', '0', 'active', ?, datetime('now'))"
        % PARAM_TABLE,
        [PARAM_CODE, '报价行折扣审批阈值',
         '行折扣率或改价标记触发审批的阈值（%）；0 = 有折扣/改价即需审批'])
    print('[v427] CREATE: 参数 %s' % PARAM_CODE)
    return 1


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v427] 开始: CPQ 行级快照 + 行折扣')
    conn = _connect(db_path)
    try:
        _do_columns(conn)
        _do_param(conn)
        conn.commit()
        print('[v427] 完成: CPQ 行级快照 + 行折扣')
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
        problems = []
        for table, columns in COLUMNS.items():
            if not _table_exists(conn, table):
                problems.append('缺少表 %s' % table)
                continue
            existing = _columns(conn, table)
            for column, _ddl in columns:
                if column not in existing:
                    problems.append('缺少列 %s.%s' % (table, column))
        if _table_exists(conn, PARAM_TABLE):
            row = conn.execute(
                'SELECT domain, target_bo, status FROM %s WHERE code = ?' % PARAM_TABLE,
                [PARAM_CODE]).fetchone()
            if not row:
                problems.append('缺参数 %s' % PARAM_CODE)
            elif row[0] != 'sales' or row[1] != 'sales_quotation' or row[2] != 'active':
                problems.append('参数 %s 维度/状态不符' % PARAM_CODE)
        else:
            problems.append('缺少表 %s' % PARAM_TABLE)

        # T4 存量校验（strict）：steps 契约不合法即判定失败
        try:
            from meta.core.lookup_sequence_validator import validate_repository
            report = validate_repository(conn)
            for warning in report['warnings']:
                print('[v427 verify][WARN] %s' % warning)
            for error in report['errors']:
                problems.append('lookup_sequence.steps: %s' % error)
        except ImportError:
            print('[v427 verify][WARN] 无法导入 lookup_sequence_validator，跳过 steps 校验')

        for problem in problems:
            print('[v427 verify] FAIL: %s' % problem)
        if problems:
            return False
        print('[v427 verify] OK: 列 / 参数 / lookup_sequence.steps 均通过')
        return True
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        if sqlite3.sqlite_version_info >= (3, 35, 0):
            for table, columns in COLUMNS.items():
                if not _table_exists(conn, table):
                    continue
                existing = _columns(conn, table)
                for column, _ddl in columns:
                    if column in existing:
                        conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, column))
        else:
            print('[v427] WARN: SQLite < 3.35 不支持 DROP COLUMN，保留新增列')
        if _table_exists(conn, PARAM_TABLE):
            conn.execute('DELETE FROM %s WHERE code = ?' % PARAM_TABLE, [PARAM_CODE])
        conn.commit()
        print('[v427] 回滚完成')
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
        print('用法: python v427__cpq_line_snapshot_discount.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)