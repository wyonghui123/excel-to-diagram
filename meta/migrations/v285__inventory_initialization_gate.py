# -*- coding: utf-8 -*-
"""v285 —— 库存期初闸门参数（启用日期 / 结束初始化）。

背景:
  L19 期初建模（docs/TODO_LONGTERM.md）：`inventory_adjustment.adjustment_type='opening'`
  已是唯一期初写入口，但缺启用日期与初始化结束状态 ⇒ 上线后仍可补录期初、红冲期初。

  本迁移只登记两个控制参数定义，不写任何取值：
    · inventory_enable_date            库存启用日期（YYYY-MM-DD，空 = 未设置）
    · inventory_initialization_closed  库存初始化已结束（bool，默认 0）

  取值按组织维度由「控制参数」维护（control_parameter_values.org_id）。
  未配置时闸门不生效，保持存量环境升级后的旧行为。

幂等: 定义已存在时只刷新元数据，不回写 default_value（避免覆盖已配置的启用日期）。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v285__inventory_initialization_gate'

PARAM_DOMAIN = 'inventory'

#: (code, name, value_type, default_value, target_bo, description)
PARAM_DEFS = (
    ('inventory_enable_date', '库存启用日期', 'string', '',
     'inventory_adjustment',
     'YYYY-MM-DD；期初单据日期必须早于该日期，正常单据日期不得早于该日期'),
    ('inventory_initialization_closed', '库存初始化已结束', 'bool', '0',
     'inventory_adjustment',
     '默认 0；置 1 后禁止新增/过账/红冲期初调整单'),
)


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [name]).fetchone())


def _ensure_param(conn: sqlite3.Connection, code: str, name: str,
                  value_type: str, default_value: str, target_bo: str,
                  description: str) -> None:
    row = conn.execute(
        'SELECT id FROM control_parameter_defs WHERE code=?', [code]).fetchone()
    if row:
        conn.execute(
            'UPDATE control_parameter_defs SET name=?, domain=?, value_type=?, '
            'target_bo=?, description=?, status=? WHERE code=?',
            [name, PARAM_DOMAIN, value_type, target_bo, description,
             'active', code])
        print('[v285] [SKIP] 参数定义 %s 已存在（刷新元数据）' % code)
        return
    conn.execute(
        'INSERT INTO control_parameter_defs '
        '(code, name, domain, value_type, target_bo, default_value, '
        ' status, description, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, datetime('now'))",
        [code, name, PARAM_DOMAIN, value_type, target_bo, default_value,
         description])
    print('[v285] [NEW] 参数定义 %s=%r' % (code, default_value))


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v285] 开始: 库存期初闸门参数')
        if not _has_table(conn, 'control_parameter_defs'):
            print('[v285] [SKIP] control_parameter_defs 表不存在')
            return True
        for defs in PARAM_DEFS:
            _ensure_param(conn, *defs)
        conn.commit()
        print('[v285] 完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v285] [ERROR] %s' % e)
        return False
    finally:
        conn.close()
