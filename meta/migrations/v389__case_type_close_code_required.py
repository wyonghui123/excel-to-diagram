# -*- coding: utf-8 -*-
"""[资产规则模型接线 2026-11-28] 批次 2：案例关闭代码门禁

依据:
  docs/specs/plan-asset-rule-model-wiring-2026-11-22.md 批次 2（v389）

内容:
  `case_types` 增加 `is_close_code_required`（默认 0）。

单一真源:
  - 字段定义真源 = `meta/schemas/case_type.yaml`；本迁移只做存量库升级与回填，
    列类型/默认值必须与 yaml 保持一致；
  - 关闭门禁的服务实现与违规码见
    `meta/services/case_service.py::_assert_close_codes` 与
    `meta/core/asset_rule_codes.py::CASE_CLOSE_CODE_REQUIRED`。

不变量:
  - 幂等：列存在时不再 ALTER；重复执行只打印 [SYNC]；
  - 新库由快照建表，已含该列，迁移直接跳过。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v389__case_type_close_code_required'

TABLE = 'case_types'
COLUMN = 'is_close_code_required'


def _now() -> str:
    from datetime import datetime
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone() is not None


def _columns(conn: sqlite3.Connection) -> set:
    if not _table_exists(conn, TABLE):
        return set()
    return {row[1] for row in conn.execute(
        'PRAGMA table_info({0})'.format(TABLE))}


def _do_upgrade(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, TABLE):
        print('[%s] %s 不存在，跳过（新库由快照建表）' % (MIGRATION_NAME, TABLE))
        return
    if COLUMN in _columns(conn):
        print('  - [SYNC] %s.%s 已存在' % (TABLE, COLUMN))
    else:
        conn.execute(
            'ALTER TABLE {0} ADD COLUMN {1} INTEGER NOT NULL DEFAULT 0'.format(
                TABLE, COLUMN))
        print('  - [NEW] %s.%s' % (TABLE, COLUMN))
    conn.execute(
        'UPDATE {0} SET {1} = 0 WHERE {1} IS NULL'.format(TABLE, COLUMN))


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v389] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v389] 开始: 案例类型关闭代码门禁字段')
        conn.execute('BEGIN IMMEDIATE')
        _do_upgrade(conn)
        conn.commit()
        print('[v389] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v389] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v389 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if not _table_exists(conn, TABLE):
            print('[v389 verify] FAIL: 缺表 %s' % TABLE)
            return False
        if COLUMN not in _columns(conn):
            print('[v389 verify] FAIL: 缺列 %s.%s' % (TABLE, COLUMN))
            return False
        bad = conn.execute(
            'SELECT COUNT(*) FROM {0} WHERE {1} IS NULL'.format(TABLE, COLUMN)
        ).fetchone()[0]
        if bad:
            print('[v389 verify] FAIL: %s 条 %s 为空' % (bad, COLUMN))
            return False
        print('[v389 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """回退说明：列保留。

    SQLite 旧版本不支持 DROP COLUMN，且该列默认 0 不影响旧行为；
    门禁只由 case_types.close_code_required=1 触发，保留列即可安全回退。
    """
    print('[v389 rollback] 保留 %s.%s（默认 0，不触发门禁）' % (TABLE, COLUMN))
    return True
