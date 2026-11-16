# -*- coding: utf-8 -*-
"""采购合同审批接线（Wave A）。

依据: docs/specs/spec-purchase-contract-object-model-2026-11-16.md
      §5.2（审批逐条对称）/ §9（权限码）

范围:
  1. purchase_contracts 增列 approval_status（v286 已建则应 [SKIP]）；
  2. 种审批策略 PC_APPROVAL_DEFAULT（scope_bo='purchase_contract'，
     trigger_action='submit'），条件 net_amount >= 阈值，
     阈值取控制参数 pc_approval_threshold 的 default_value（缺省 0 = 全量必审）；
  3. 策略步骤 1：采购经理角色单人会签（approve_mode='any'）；
  4. 播种 `purchase_contract:approve` / `purchase_contract:reject` 权限码
     （决策动作在 bo_action_registrations 注册，权限码需先入库才可授权）。

口径:
  · 审批注册真源是 BO YAML approval:（meta/core/approval_meta_loader.py），
    本迁移只落策略 / 条件 / 步骤；
  · 无命中策略 = 免审批（approval_status='not_required'）；
  · 策略条件内的阈值是种子时快照。调整 pc_approval_threshold 只影响
    C-PC-5 的存量写路径（manage_api / Excel 导入），策略条件需同步维护；
  · 历史 active 合同因列默认值 not_required 不受影响。

幂等: 列 / 策略 / 条件 / 步骤 / 权限码均先查后用；重复执行打印 [SKIP]。
回滚: 删策略（含条件 / 步骤）与权限码；列保留（向后兼容）。
"""
import sqlite3
import sys
from pathlib import Path

CONTRACT_TABLE = 'purchase_contracts'
POLICY_TABLE = 'approval_policies'
CONDITION_TABLE = 'approval_policy_conditions'
STEP_TABLE = 'approval_policy_steps'
PARAM_TABLE = 'control_parameter_defs'

COLUMN = 'approval_status'
COLUMN_TYPE = "TEXT DEFAULT 'not_required'"

SCOPE_BO = 'purchase_contract'
POLICY_CODE = 'PC_APPROVAL_DEFAULT'
POLICY_NAME = '采购合同审批（默认）'
POLICY_PRIORITY = 100
TRIGGER_ACTION = 'submit'
THRESHOLD_PARAM = 'pc_approval_threshold'

#: 策略条件 (field_id, operator, value_number)
CONDITION = ('net_amount', '>=', 0.0)
#: 策略步骤 (step_no, approver_type, approver_ref, approve_mode)
STEP = (1, 'role', 'purchase_manager', 'any')

#: 审批决策动作权限码 (code, name, action)
PERMISSIONS = (
    ('purchase_contract:approve', '采购合同审批通过', 'approve'),
    ('purchase_contract:reject', '采购合同审批驳回', 'reject'),
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn: sqlite3.Connection, table: str) -> set:
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute(f'PRAGMA table_info({table})').fetchall()}


def _do_column(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, CONTRACT_TABLE):
        print(f'  - [SKIP] 表 {CONTRACT_TABLE} 不存在')
        return
    if COLUMN in _columns(conn, CONTRACT_TABLE):
        print(f'  - [SKIP] 列 {CONTRACT_TABLE}.{COLUMN} 已存在')
        return
    conn.execute(
        f'ALTER TABLE {CONTRACT_TABLE} ADD COLUMN {COLUMN} {COLUMN_TYPE}')
    print(f'  - [ADD] 列 {CONTRACT_TABLE}.{COLUMN} {COLUMN_TYPE}')


def _threshold(conn: sqlite3.Connection) -> float:
    """策略门槛取控制参数默认值；表缺失 / 取值异常 → 0（全量必审）。"""
    if not _table_exists(conn, PARAM_TABLE):
        return 0.0
    row = conn.execute(
        'SELECT default_value FROM control_parameter_defs WHERE code=?',
        (THRESHOLD_PARAM,)).fetchone()
    if not row:
        return 0.0
    try:
        return float(row[0])
    except (TypeError, ValueError):
        return 0.0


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
             '采购合同 draft→active 默认审批策略（按未税金额阈值触发）'))
        policy_id = int(cur.lastrowid)
        print(f'  - [CREATE] 审批策略 {POLICY_CODE} (id={policy_id})')

    field_id, operator, _value = CONDITION
    threshold = _threshold(conn)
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
            (policy_id, field_id, operator, threshold))
        print(f'  - [CREATE] 策略条件 {field_id} {operator} {threshold:g}')

    step_no, approver_type, approver_ref, approve_mode = STEP
    row = conn.execute(
        'SELECT id FROM approval_policy_steps WHERE policy_id=? AND step_no=?',
        (policy_id, step_no)).fetchone()
    if row:
        print(f'  - [SKIP] 策略步骤 {step_no} 已存在 (id={row[0]})')
    else:
        conn.execute(
            'INSERT INTO approval_policy_steps '
            '(policy_id, step_no, approver_type, approver_ref, approve_mode, '
            ' created_at) '
            "VALUES (?, ?, ?, ?, ?, datetime('now'))",
            (policy_id, step_no, approver_type, approver_ref, approve_mode))
        print(f'  - [CREATE] 策略步骤 {step_no} {approver_type}:{approver_ref}')


def _do_permissions(conn: sqlite3.Connection) -> None:
    """播种审批决策动作权限码（权限表由早期迁移建立）。"""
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
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    if not db_path.exists():
        print(f'[v290] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v290] 开始: 采购合同审批接线')
        _do_column(conn)
        _do_policy(conn)
        _do_permissions(conn)
        conn.commit()
        print('[v290] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v290] 失败: {e}')
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v290 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        if COLUMN not in _columns(conn, CONTRACT_TABLE):
            print(f'[v290 verify] FAIL: 缺列 {CONTRACT_TABLE}.{COLUMN}')
            ok = False

        if _table_exists(conn, POLICY_TABLE):
            policy_id = _policy_id(conn)
            if not policy_id:
                print(f'[v290 verify] FAIL: 缺审批策略 {POLICY_CODE}')
                ok = False
            else:
                row = conn.execute(
                    'SELECT scope_bo, trigger_action, status FROM '
                    'approval_policies WHERE id=?', (policy_id,)).fetchone()
                if (row[0] or '') != SCOPE_BO \
                        or (row[1] or '') != TRIGGER_ACTION \
                        or (row[2] or '') != 'active':
                    print('[v290 verify] FAIL: 审批策略 scope / trigger / status 不符')
                    ok = False
                if _table_exists(conn, CONDITION_TABLE) and not conn.execute(
                        'SELECT 1 FROM approval_policy_conditions WHERE policy_id=?',
                        (policy_id,)).fetchone():
                    print('[v290 verify] FAIL: 策略缺条件')
                    ok = False
                if _table_exists(conn, STEP_TABLE) and not conn.execute(
                        'SELECT 1 FROM approval_policy_steps WHERE policy_id=?',
                        (policy_id,)).fetchone():
                    print('[v290 verify] FAIL: 策略缺步骤')
                    ok = False

        if _table_exists(conn, 'permissions'):
            for code, _name, _action in PERMISSIONS:
                if not conn.execute(
                        'SELECT 1 FROM permissions WHERE code=?', (code,)).fetchone():
                    print(f'[v290 verify] FAIL: 缺权限码 {code}')
                    ok = False

        if ok:
            print('[v290 verify] OK')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    """回滚：删策略（条件 / 步骤随策略清理）与权限码；列保留（向后兼容）。"""
    if not db_path.exists():
        print(f'[v290] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        policy_id = _policy_id(conn) if _table_exists(conn, POLICY_TABLE) else None
        if policy_id is not None:
            for table in (STEP_TABLE, CONDITION_TABLE):
                if _table_exists(conn, table):
                    conn.execute(
                        f'DELETE FROM {table} WHERE policy_id=?', (policy_id,))
            conn.execute('DELETE FROM approval_policies WHERE id=?', (policy_id,))
        if _table_exists(conn, 'permissions'):
            for code, _name, _action in PERMISSIONS:
                conn.execute('DELETE FROM permissions WHERE code=?', (code,))
        conn.commit()
        print(f'[v290] 回滚完成（列 {COLUMN} 保留）')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v290] 回滚失败: {e}')
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v290__purchase_contract_approval.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)
