# -*- coding: utf-8 -*-
"""[资产规则模型接线 2026-11-28] 批次 4：工作许可字典

依据:
  docs/specs/plan-asset-rule-model-wiring-2026-11-22.md 批次 4（v391）

内容:
  · `PERMIT_TYPE`：许可类型字典（electrical / thermal / confined_space /
    work_at_height / hot_work），`work_order_permits.permit_type` 存码值、无 FK；
  · `work_order_permit_status`：许可状态字典（draft → issued → returned/closed）。

单一真源:
  - 表结构真源 = `meta/schemas/work_order_permit.yaml`（→ generated_schema.sql）；
    本迁移**不写 DDL**，只做字典数据播种与存量回填；
  - 字典值必须与 yaml 的 `enum_values` 完全一致（LINT-2 口径）。

不变量:
  - 幂等：已存在的枚举类型/值只打印 [SYNC]，不重复插入；
  - 新库由快照建表 + 本迁移播种字典。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v391__work_order_permit_dictionary'

PERMIT_TYPE_ID = 'PERMIT_TYPE'
PERMIT_TYPE_NAME = '工作许可类型'
STATUS_TYPE_ID = 'work_order_permit_status'
STATUS_TYPE_NAME = '工作许可状态'

#: (code, name) —— 顺序即 sort_order
PERMIT_TYPES = (
    ('electrical', '电气'),
    ('thermal', '热工'),
    ('confined_space', '受限空间'),
    ('work_at_height', '高处作业'),
    ('hot_work', '动火作业'),
)

PERMIT_STATUSES = (
    ('draft', '草稿'),
    ('requested', '已申请'),
    ('approved', '已审批'),
    ('issued', '已签发'),
    ('returned', '已交回'),
    ('closed', '已关闭'),
    ('cancelled', '已取消'),
)


def _now() -> str:
    from datetime import datetime
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone() is not None


def _ensure_type(conn: sqlite3.Connection, type_id: str, name: str) -> None:
    row = conn.execute(
        'SELECT id FROM enum_types WHERE id = ?', (type_id,)).fetchone()
    if row:
        print('  - [SYNC] 枚举类型 %s 已存在' % type_id)
        return
    conn.execute(
        'INSERT INTO enum_types (id, name, category, mutability, created_at) '
        "VALUES (?, ?, 'business', 'extensible', ?)",
        (type_id, name, _now()))
    print('  - [NEW] 枚举类型 %s' % type_id)


def _ensure_values(conn: sqlite3.Connection, type_id: str,
                   values) -> None:
    for order, (code, name) in enumerate(values):
        row = conn.execute(
            'SELECT id FROM enum_values WHERE enum_type_id = ? AND code = ?',
            (type_id, code)).fetchone()
        if row:
            print('  - [SYNC] %s.%s 已存在' % (type_id, code))
            continue
        conn.execute(
            'INSERT INTO enum_values (enum_type_id, code, name, sort_order, '
            'is_active, created_at) VALUES (?, ?, ?, ?, 1, ?)',
            (type_id, code, name, order, _now()))
        print('  - [NEW] %s.%s' % (type_id, code))


def _do_seed(conn: sqlite3.Connection) -> None:
    for table in ('enum_types', 'enum_values'):
        if not _table_exists(conn, table):
            print('  - [SKIP] 缺平台字典表 %s（新库由快照建表）' % table)
            return
    _ensure_type(conn, PERMIT_TYPE_ID, PERMIT_TYPE_NAME)
    _ensure_values(conn, PERMIT_TYPE_ID, PERMIT_TYPES)
    _ensure_type(conn, STATUS_TYPE_ID, STATUS_TYPE_NAME)
    _ensure_values(conn, STATUS_TYPE_ID, PERMIT_STATUSES)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v391] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v391] 开始: 工作许可字典播种')
        conn.execute('BEGIN IMMEDIATE')
        _do_seed(conn)
        conn.commit()
        print('[v391] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v391] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v391 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        for table in ('enum_types', 'enum_values'):
            if not _table_exists(conn, table):
                print('[v391 verify] SKIP: 缺表 %s' % table)
                return True
        expected = {PERMIT_TYPE_ID: len(PERMIT_TYPES),
                    STATUS_TYPE_ID: len(PERMIT_STATUSES)}
        for type_id, count in expected.items():
            exists = conn.execute(
                'SELECT COUNT(*) FROM enum_types WHERE id = ?',
                (type_id,)).fetchone()[0]
            if not exists:
                print('[v391 verify] FAIL: 缺枚举类型 %s' % type_id)
                return False
            actual = conn.execute(
                'SELECT COUNT(*) FROM enum_values WHERE enum_type_id = ? '
                'AND is_active = 1', (type_id,)).fetchone()[0]
            if actual < count:
                print('[v391 verify] FAIL: %s 值不足（%d < %d）'
                      % (type_id, actual, count))
                return False
        print('[v391 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v391 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if not _table_exists(conn, 'enum_values'):
            print('[v391 rollback] SKIP: 缺平台字典表')
            return True
        for type_id in (PERMIT_TYPE_ID, STATUS_TYPE_ID):
            conn.execute('DELETE FROM enum_values WHERE enum_type_id = ?',
                         (type_id,))
            conn.execute('DELETE FROM enum_types WHERE id = ?', (type_id,))
        conn.commit()
        print('[v391 rollback] 已删除工作许可字典')
        return True
    finally:
        conn.close()
