# -*- coding: utf-8 -*-
"""[资产规则模型接线 2026-11-28] 批次 6：超预算审批策略

依据:
  docs/specs/plan-asset-rule-model-wiring-2026-11-22.md 批次 6（v393）

内容:
  · `approval_policies` 播种 WO_OVER_BUDGET
    （scope_bo='work_order'，trigger_action='over_budget'，status='active'）；
  · `approval_policy_steps` 播种步骤 1：角色 planner，单人审批（approve_mode='any'）；
  · 是否触发由控制参数 `asset.budget.control_mode`（off|warn|block，默认 off）
    + `asset.budget.overrun_tolerance_pct` 决定。

单一真源:
  - 审批对象元数据真源 = `meta/schemas/work_order.yaml` 的 `approval:`；
  - 字段 / DDL 真源 = generated_schema.sql，本迁移**不写 DDL**；
  - 本迁移只落策略 / 步骤数据，表缺失时跳过。

幂等: 策略 / 步骤均先查后用，重复执行打印 [SKIP]。
回滚: 删策略与步骤；其余不动。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v393__over_budget_approval_policy'

POLICY_TABLE = 'approval_policies'
STEP_TABLE = 'approval_policy_steps'

SCOPE_BO = 'work_order'
POLICY_CODE = 'WO_OVER_BUDGET'
POLICY_NAME = '工单超预算审批'
POLICY_PRIORITY = 100
TRIGGER_ACTION = 'over_budget'

#: 策略步骤 (step_no, approver_type, approver_ref, approve_mode)
STEP = (1, 'role', 'planner', 'any')


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone() is not None


def _policy_id(conn: sqlite3.Connection):
    row = conn.execute(
        'SELECT id FROM approval_policies WHERE code=?',
        (POLICY_CODE,)).fetchone()
    return row[0] if row else None


def _do_policy(conn: sqlite3.Connection) -> None:
    for table in (POLICY_TABLE, STEP_TABLE):
        if not _table_exists(conn, table):
            print('  - [SKIP] 表 %s 不存在，跳过审批策略种子' % table)
            return

    policy_id = _policy_id(conn)
    if policy_id:
        print('  - [SKIP] 审批策略 %s 已存在 (id=%s)' % (POLICY_CODE, policy_id))
    else:
        cur = conn.execute(
            'INSERT INTO approval_policies '
            '(code, name, scope_bo, trigger_action, priority, status, '
            ' description, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, datetime('now'))",
            (POLICY_CODE, POLICY_NAME, SCOPE_BO, TRIGGER_ACTION,
             POLICY_PRIORITY,
             '工单承诺超预算审批（参数 asset.budget.control_mode 驱动）'))
        policy_id = int(cur.lastrowid)
        print('  - [CREATE] 审批策略 %s (id=%s)' % (POLICY_CODE, policy_id))

    step_no, approver_type, approver_ref, approve_mode = STEP
    row = conn.execute(
        'SELECT id FROM approval_policy_steps WHERE policy_id=? AND step_no=?',
        (policy_id, step_no)).fetchone()
    if row:
        print('  - [SKIP] 策略步骤 %s 已存在 (id=%s)' % (step_no, row[0]))
        return
    conn.execute(
        'INSERT INTO approval_policy_steps '
        '(policy_id, step_no, approver_type, approver_ref, approve_mode, '
        ' created_at) '
        "VALUES (?, ?, ?, ?, ?, datetime('now'))",
        (policy_id, step_no, approver_type, approver_ref, approve_mode))
    print('  - [CREATE] 策略步骤 %s %s:%s' % (step_no, approver_type, approver_ref))


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v393] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v393] 开始: 超预算审批策略播种')
        conn.execute('BEGIN IMMEDIATE')
        _do_policy(conn)
        conn.commit()
        print('[v393] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v393] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v393 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if not _table_exists(conn, POLICY_TABLE):
            print('[v393 verify] SKIP: 缺表 %s' % POLICY_TABLE)
            return True
        policy_id = _policy_id(conn)
        if not policy_id:
            print('[v393 verify] FAIL: 缺审批策略 %s' % POLICY_CODE)
            return False
        row = conn.execute(
            'SELECT scope_bo, trigger_action, status FROM approval_policies '
            'WHERE id=?', (policy_id,)).fetchone()
        if (row[0] or '') != SCOPE_BO or (row[1] or '') != TRIGGER_ACTION \
                or (row[2] or '') != 'active':
            print('[v393 verify] FAIL: 审批策略 scope / trigger / status 不符')
            return False
        if _table_exists(conn, STEP_TABLE) and not conn.execute(
                'SELECT 1 FROM approval_policy_steps WHERE policy_id=?',
                (policy_id,)).fetchone():
            print('[v393 verify] FAIL: 策略缺步骤')
            return False
        print('[v393 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v393 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        policy_id = _policy_id(conn) if _table_exists(conn, POLICY_TABLE) else None
        if policy_id is not None:
            if _table_exists(conn, STEP_TABLE):
                conn.execute('DELETE FROM approval_policy_steps WHERE policy_id=?',
                             (policy_id,))
            conn.execute('DELETE FROM approval_policies WHERE id=?', (policy_id,))
        conn.commit()
        print('[v393 rollback] 已删除超预算审批策略')
        return True
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v393__over_budget_approval_policy.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)
