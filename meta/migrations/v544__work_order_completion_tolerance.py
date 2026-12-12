# -*- coding: utf-8 -*-
"""[v544 2026-12-12] 生产工单完工欠产容差（P1-2）

依据: docs/specs/spec-fulfillment-orchestration-p1-2026-12-12.md §5

范围:
  control_parameter_defs 2 条（target_bo='work_order'，domain='tolerance'）:
    wo_completion_short_tolerance_percent  完工欠产容差（百分比） basis=percent
    wo_completion_short_tolerance_qty      完工欠产容差（数量）   basis=absolute

  口径: 0 / 空 = 未启用（零容差）；percent 按计划量折算上限，absolute 直接作为
        欠产上限。同一维度组合不允许同时配置两种基准（读取侧抛
        TOLERANCE_BASIS_CONFLICT，见 meta/services/work_order_completion.py）。

幂等:
  按 code 先查后插/更新，重复执行打印 [SKIP]；不建表（表由既有迁移负责）。

回滚:
  按 code 删除两条参数定义。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v544__work_order_completion_tolerance'

PARAM_TABLE = 'control_parameter_defs'
TARGET_BO = 'work_order'

#: (code, name, domain, value_type, default_value,
#:  tolerance_direction, tolerance_basis, description)
PARAMS = (
    (
        'wo_completion_short_tolerance_percent', '完工欠产容差（百分比）',
        'tolerance', 'number', '0.00', 'under', 'percent',
        '关单时完工入库量低于计划量的允许上限（百分比）；0=零容差',
    ),
    (
        'wo_completion_short_tolerance_qty', '完工欠产容差（数量）',
        'tolerance', 'number', '', 'under', 'absolute',
        '关单时完工入库量低于计划量的允许上限（数量）；空=未启用',
    ),
)

PARAM_CODES = tuple(param[0] for param in PARAMS)


# --------------------------------------------------------------------- helpers

def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table]).fetchone()
    return row is not None


def _param_id(conn, code):
    row = conn.execute(
        'SELECT id FROM %s WHERE code = ?' % PARAM_TABLE, [code]).fetchone()
    return int(row[0]) if row else None


# ---------------------------------------------------------------------- params

def _do_params(conn):
    if not _table_exists(conn, PARAM_TABLE):
        print('[v544] SKIP: %s 表不存在（未建参数）' % PARAM_TABLE)
        return 0
    written = 0
    for (code, name, domain, value_type, default_value,
         tolerance_direction, tolerance_basis, description) in PARAMS:
        existing = _param_id(conn, code)
        if existing:
            conn.execute(
                'UPDATE %s SET name = ?, domain = ?, value_type = ?, '
                'target_bo = ?, default_value = ?, tolerance_direction = ?, '
                "tolerance_basis = ?, status = 'active', description = ? "
                'WHERE id = ?' % PARAM_TABLE,
                [name, domain, value_type, TARGET_BO, default_value,
                 tolerance_direction, tolerance_basis, description, existing])
            print('[v544] SKIP: 参数 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, target_bo, '
            'default_value, tolerance_direction, tolerance_basis, status, '
            "description, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, "
            "datetime('now'))" % PARAM_TABLE,
            [code, name, domain, value_type, TARGET_BO, default_value,
             tolerance_direction, tolerance_basis, description])
        written += 1
        print('[v544] CREATE: 参数 %s' % code)
    return written


# ------------------------------------------------------------------- migrate

def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v544] 开始: 生产工单完工欠产容差参数')
    conn = _connect(db_path)
    try:
        _do_params(conn)
        conn.commit()
        print('[v544] 完成: 生产工单完工欠产容差参数')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -------------------------------------------------------------------- verify

def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    problems = []
    conn = _connect(db_path)
    try:
        if not _table_exists(conn, PARAM_TABLE):
            problems.append('缺少表 %s' % PARAM_TABLE)
        else:
            for code, _name, _domain, _value_type, _default, _direction, \
                    basis, _description in PARAMS:
                row = conn.execute(
                    'SELECT domain, tolerance_basis, target_bo, status '
                    'FROM %s WHERE code = ?' % PARAM_TABLE, [code]).fetchone()
                if not row:
                    problems.append('缺少参数 %s' % code)
                    continue
                if row[0] != 'tolerance':
                    problems.append('参数 %s domain=%r（期望 tolerance）'
                                    % (code, row[0]))
                if row[1] != basis:
                    problems.append('参数 %s tolerance_basis=%r（期望 %r）'
                                    % (code, row[1], basis))
                if row[2] != TARGET_BO:
                    problems.append('参数 %s target_bo=%r（期望 %r）'
                                    % (code, row[2], TARGET_BO))
                if row[3] != 'active':
                    problems.append('参数 %s status=%r' % (code, row[3]))
    finally:
        conn.close()

    if problems:
        for problem in problems:
            print('[v544] FAIL: %s' % problem)
        return False
    print('[v544] PASS: 2 条完工欠产容差参数齐备（percent / quantity）')
    return True


# ------------------------------------------------------------------ rollback

def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    print('[v544] 开始: 回滚生产工单完工欠产容差参数')
    conn = _connect(db_path)
    try:
        if _table_exists(conn, PARAM_TABLE):
            placeholders = ', '.join('?' for _ in PARAM_CODES)
            conn.execute('DELETE FROM %s WHERE code IN (%s)'
                         % (PARAM_TABLE, placeholders), list(PARAM_CODES))
        conn.commit()
        print('[v544] 完成: 已删除 2 条容差参数')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()