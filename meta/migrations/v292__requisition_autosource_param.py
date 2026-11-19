# -*- coding: utf-8 -*-
"""请购转单合同自动寻源参数（Wave B / 阶段 10）。

依据: docs/specs/spec-purchase-contract-wave-b-2026-11-17.md §2.4

范围:
  控制参数 pc_req_autosource_mode（enum，默认 off，取值 off|auto），
  domain=procurement，target_bo=purchase_contract。

幂等: 先查后用；已存在则更新为当前定义并打印 [SKIP]。
表缺失（老库 / 单测内存库）SKIP，不阻断迁移链。
"""
import sqlite3
import sys
from pathlib import Path

PARAM_TABLE = 'control_parameter_defs'
DOMAIN = 'procurement'
SCOPE_BO = 'purchase_contract'

PARAM = (
    'pc_req_autosource_mode',
    '请购转单合同自动寻源',
    'enum',
    'off',
    '请购转采购订单时按 active 合同自动匹配来源：off = 不寻源（现状），'
    'auto = 命中合同行时写 contract_line_id 并带出合同默认价',
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _do_param(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, PARAM_TABLE):
        print(f'  - [SKIP] 表 {PARAM_TABLE} 不存在')
        return
    code, name, value_type, default_value, desc = PARAM
    row = conn.execute(
        'SELECT id FROM control_parameter_defs WHERE code=?', (code,)).fetchone()
    if row:
        conn.execute(
            'UPDATE control_parameter_defs SET name=?, domain=?, value_type=?, '
            'target_bo=?, default_value=?, description=?, status=? WHERE id=?',
            (name, DOMAIN, value_type, SCOPE_BO, default_value, desc,
             'active', row[0]))
        print(f'  - [SKIP] 参数 {code} 已存在 (id={row[0]})')
        return
    conn.execute(
        'INSERT INTO control_parameter_defs '
        '(code, name, domain, value_type, target_bo, default_value, status, '
        ' description, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, datetime('now'))",
        (code, name, DOMAIN, value_type, SCOPE_BO, default_value, desc))
    print(f'  - [CREATE] 参数 {code}')


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    if not db_path.exists():
        print(f'[v292] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v292] 开始: 请购转单自动寻源参数')
        _do_param(conn)
        conn.commit()
        print('[v292] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v292] 失败: {e}')
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v292 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, PARAM_TABLE):
            print(f'[v292 verify] FAIL: 缺表 {PARAM_TABLE}')
            return False
        row = conn.execute(
            'SELECT id, default_value FROM control_parameter_defs WHERE code=?',
            (PARAM[0],)).fetchone()
        if not row:
            print(f'[v292 verify] FAIL: 缺参数 {PARAM[0]}')
            return False
        print(f'[v292 verify] OK (id={row[0]}, default={row[1]})')
        return True
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    """回滚：删除本迁移种下的参数（仅当与种子定义一致时）。"""
    if not db_path.exists():
        print(f'[v292] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if _table_exists(conn, PARAM_TABLE):
            conn.execute(
                'DELETE FROM control_parameter_defs WHERE code=? AND domain=?',
                (PARAM[0], DOMAIN))
        conn.commit()
        print(f'[v292] 回滚完成（删除参数 {PARAM[0]}）')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v292] 回滚失败: {e}')
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v292__requisition_autosource_param.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)
