# -*- coding: utf-8 -*-
"""返利结算单审批接线（F-3 / TBD-5）。

范围:
  1. rebate_settlement 增审批相关列（approval_status / approval_policy_code /
     approval_snapshot / rejected_by / rejected_at / reject_reason）；
  2. 种审批策略 RB_SETTLEMENT_APPROVAL（scope_bo='rebate_settlement'，
     trigger_action='submit'）：业务负责人 → 财务 两级，金额分段；
  3. 播种 `rebate_settlement:approve` / `rebate_settlement:reject` 权限码。

口径:
  · 审批注册真源是 BO YAML `approval:`（meta/core/approval_meta_loader.py），
    本迁移只落策略 / 条件 / 步骤；
  · 无命中策略 = 免审批（approval_status='not_required'），合同类型阈值作为
    未配置策略时的兼容兜底；
  · 历史单据列默认 not_required，不受影响。

幂等: 列 / 策略 / 条件 / 步骤 / 权限码均先查后用，重复执行打印 [SKIP]。
回滚: 删策略（含条件 / 步骤）与权限码；列保留（向后兼容）。
"""
import sqlite3
from pathlib import Path

SETTLEMENT_TABLE = 'rebate_settlement'
POLICY_TABLE = 'approval_policies'
CONDITION_TABLE = 'approval_policy_conditions'
STEP_TABLE = 'approval_policy_steps'

COLUMNS = (
    ('approval_status', "TEXT DEFAULT 'not_required'"),
    ('approval_policy_code', 'TEXT'),
    ('approval_snapshot', 'TEXT'),
    ('rejected_by', 'TEXT'),
    ('rejected_at', 'TEXT'),
    ('reject_reason', 'TEXT'),
)

SCOPE_BO = 'rebate_settlement'
POLICY_CODE = 'RB_SETTLEMENT_APPROVAL'
POLICY_NAME = '返利结算单审批（默认两级）'
POLICY_PRIORITY = 100
TRIGGER_ACTION = 'submit'

CONDITION = ('gross_amount', '>=', 0.0)

#: (stage_no, step_no, approver_type, approver_ref, approve_mode, min_amount, max_amount)
STEPS = (
    (1, 1, 'role', 'sales_manager', 'any', 0.0, 50000.0),
    (1, 2, 'role', 'sales_director', 'any', 50000.0, None),
    (2, 3, 'role', 'finance_manager', 'any', 0.0, 500000.0),
    (2, 4, 'role', 'finance_director', 'any', 500000.0, None),
)

PERMISSIONS = (
    ('rebate_settlement:approve', '返利结算单审批通过', 'approve'),
    ('rebate_settlement:reject', '返利结算单审批驳回', 'reject'),
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn: sqlite3.Connection, table: str) -> set:
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute(f'PRAGMA table_info({table})').fetchall()}


def _do_columns(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, SETTLEMENT_TABLE):
        print(f'  - [SKIP] 表 {SETTLEMENT_TABLE} 不存在')
        return
    existing = _columns(conn, SETTLEMENT_TABLE)
    for column, ctype in COLUMNS:
        if column in existing:
            print(f'  - [SKIP] 列 {SETTLEMENT_TABLE}.{column} 已存在')
            continue
        conn.execute(
            f'ALTER TABLE {SETTLEMENT_TABLE} ADD COLUMN {column} {ctype}')
        print(f'  - [ADD] 列 {SETTLEMENT_TABLE}.{column} {ctype}')


def _policy_id(conn: sqlite3.Connection):
    row = conn.execute(
        'SELECT id FROM approval_policies WHERE code=?', (POLICY_CODE,)).fetchone()
    return row[0] if row else None


def _do_policy(conn: sqlite3.Connection) -> None:
    for table in (POLICY_TABLE, CONDITION_TABLE, STEP_TABLE):
        if not _table_exists(conn, table):
            print(f'  - [SKIP] 表 {table} 不存在，跳过审批策略种子')
            return

    policy_id = _policy_id(conn)
    if policy_id:
        print(f'  - [SKIP] 审批策略 {POLICY_CODE} 已存在 (id={policy_id})')
    else:
        cur = conn.execute(
            'INSERT INTO approval_policies '
            '(code, name, scope_bo, trigger_action, priority, status, '
            ' description, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, datetime('now'))",
            (POLICY_CODE, POLICY_NAME, SCOPE_BO, TRIGGER_ACTION,
             POLICY_PRIORITY,
             '返利结算单默认审批策略：业务负责人 → 财务（金额分段）'))
        policy_id = int(cur.lastrowid)
        print(f'  - [CREATE] 审批策略 {POLICY_CODE} (id={policy_id})')

    field_id, operator, value = CONDITION
    row = conn.execute(
        'SELECT id FROM approval_policy_conditions WHERE policy_id=?',
        (policy_id,)).fetchone()
    if row:
        print(f'  - [SKIP] 策略条件已存在 (id={row[0]})')
    else:
        conn.execute(
            'INSERT INTO approval_policy_conditions '
            '(policy_id, group_no, logic, field_id, operator, value_number, '
            ' created_at) '
            "VALUES (?, 1, 'and', ?, ?, ?, datetime('now'))",
            (policy_id, field_id, operator, value))
        print(f'  - [CREATE] 策略条件 {field_id} {operator} {value:g}')

    for (stage_no, step_no, approver_type, approver_ref,
         approve_mode, min_amount, max_amount) in STEPS:
        row = conn.execute(
            'SELECT id FROM approval_policy_steps WHERE policy_id=? AND step_no=?',
            (policy_id, step_no)).fetchone()
        if row:
            print(f'  - [SKIP] 策略步骤 {step_no} 已存在 (id={row[0]})')
            continue
        conn.execute(
            'INSERT INTO approval_policy_steps '
            '(policy_id, step_no, stage_no, approver_type, approver_ref, '
            ' approve_mode, min_amount, max_amount, created_at) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))",
            (policy_id, step_no, stage_no, approver_type, approver_ref,
             approve_mode, min_amount, max_amount))
        print(f'  - [CREATE] 策略步骤 {stage_no}-{step_no} '
              f'{approver_type}:{approver_ref} [{min_amount},{max_amount})')


def _do_permissions(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'permissions'):
        print('  - [SKIP] 表 permissions 不存在，跳过权限码种子')
        return
    for code, name, action in PERMISSIONS:
        row = conn.execute(
            'SELECT 1 FROM permissions WHERE code=?', (code,)).fetchone()
        if row:
            print(f'  - [SKIP] 权限码 {code} 已存在')
            continue
        conn.execute(
            'INSERT INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)', (code, name, SCOPE_BO, action))
        print(f'  - [CREATE] 权限码 {code}')


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print(f'[v435] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v435] 开始: 返利结算单审批接线')
        _do_columns(conn)
        _do_policy(conn)
        _do_permissions(conn)
        conn.commit()
        print('[v435] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v435] 失败: {e}')
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v435 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        existing = _columns(conn, SETTLEMENT_TABLE)
        for column, _ctype in COLUMNS:
            if column not in existing:
                print(f'[v435 verify] FAIL: 缺列 {SETTLEMENT_TABLE}.{column}')
                ok = False
        if _table_exists(conn, POLICY_TABLE):
            policy_id = _policy_id(conn)
            if not policy_id:
                print(f'[v435 verify] FAIL: 缺审批策略 {POLICY_CODE}')
                ok = False
            else:
                if _table_exists(conn, CONDITION_TABLE) and not conn.execute(
                        'SELECT 1 FROM approval_policy_conditions WHERE policy_id=?',
                        (policy_id,)).fetchone():
                    print('[v435 verify] FAIL: 策略缺条件')
                    ok = False
                if _table_exists(conn, STEP_TABLE) and not conn.execute(
                        'SELECT 1 FROM approval_policy_steps WHERE policy_id=?',
                        (policy_id,)).fetchone():
                    print('[v435 verify] FAIL: 策略缺步骤')
                    ok = False
        if _table_exists(conn, 'permissions'):
            for code, _name, _action in PERMISSIONS:
                if not conn.execute(
                        'SELECT 1 FROM permissions WHERE code=?', (code,)).fetchone():
                    print(f'[v435 verify] FAIL: 缺权限码 {code}')
                    ok = False
        if ok:
            print('[v435 verify] OK')
        return ok
    finally:
        conn.close()