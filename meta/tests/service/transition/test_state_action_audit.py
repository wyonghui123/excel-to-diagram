# -*- coding: utf-8 -*-
"""[v5.57] `apply_state` 字段级审计：conn 级共享事务下必须真正落库。

背景：HCM 服务用 `sqlite3.Connection` 调 `apply_state`，而审计分支依赖
`data_source.insert`；`Connection` 没有该方法时审计只打 warning、业务照常，
导致审计链路在测试里长期"空转"。本文件锁定两条契约：

1. `audit=True`（默认）→ `audit_logs` 必须新增 status 字段的 old/new 记录；
2. `audit=False` → 不写任何审计行（迁移/种子脚本的显式豁免）。

不覆盖迁移/结构演进类 DDL 场景（那类测试的建表语句本身是被测对象）。
"""
# ALLOW_RAW_SQL: 本文件用最小建表夹具（业务表 + audit_logs）验证 apply_state
# 的审计写回，被测对象就是状态写回与审计落库，无对应 Factory 可复用；
# 仅声明本文件豁免，不设置 ALLOW_RAW_SQL 环境变量（避免全局放行）。
import sqlite3

import pytest

from meta.core.state_action import apply_state
from meta.tests.shared.db_schema import create_audit_logs

_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS attendance_shift_swaps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    updated_at TEXT,
    shift_id INTEGER,
    seq INTEGER,
    work_date TEXT,
    target_employee_id INTEGER,
    reason TEXT,
    peer_confirmed_at TEXT,
    approver_id INTEGER,
    approved_at TEXT,
    applied_at TEXT
)
"""

_EXTRA = {
    'shift_id': 9,
    'seq': 1,
    'work_date': '2026-12-14',
    'target_employee_id': None,
}


@pytest.fixture
def conn():
    connection = sqlite3.connect(':memory:')
    connection.executescript(_TABLE_DDL)
    create_audit_logs(connection)
    connection.execute(
        'INSERT INTO attendance_shift_swaps '
        '(tenant_id, status, shift_id, seq, work_date) VALUES (1, ?, 9, 1, ?)',
        ('DRAFT', '2026-12-14'))
    connection.commit()
    yield connection
    connection.close()


def _audit_rows(connection):
    return connection.execute(
        'SELECT object_type, object_id, action, field_name, old_value, new_value '
        'FROM audit_logs ORDER BY id').fetchall()


def test_apply_state_writes_field_audit_to_connection(conn):
    """conn 路径下 audit=True 必须把状态变更写进 audit_logs（此前静默失败）。"""
    apply_state(conn, 'attendance_shift_swap', 'attendance_shift_swaps',
                'submit', 1, extra_fields=dict(_EXTRA))

    rows = _audit_rows(conn)
    assert rows, 'audit=True 时 audit_logs 不得为空'
    status_rows = [row for row in rows if row[3] == 'status']
    assert status_rows, '状态列变更必须产生字段级审计: %r' % (rows,)
    assert status_rows[0][0] == 'attendance_shift_swap'
    assert status_rows[0][1] == 1
    assert status_rows[0][4] == 'DRAFT'
    assert status_rows[0][5] == 'PENDING_PEER'


def test_apply_state_audit_false_skips_field_audit(conn):
    """audit=False 仅限迁移/种子脚本，不应产生任何审计行。"""
    apply_state(conn, 'attendance_shift_swap', 'attendance_shift_swaps',
                'submit', 1, extra_fields=dict(_EXTRA), audit=False)

    assert _audit_rows(conn) == []
