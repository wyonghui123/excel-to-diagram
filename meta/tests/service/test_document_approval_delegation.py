# -*- coding: utf-8 -*-
"""审批委托接线测试（批次 F / CAP-26 F-1）

覆盖「建审批待办时把候选审批人换为有效受托人」这一层：
  ① 有效委托 → 候选池换成受托人，`executor_config.delegation` 留痕；
  ② 委托过期 / 范围不匹配 → 保持原审批人；
  ③ 受托人停用/离职 → 回落到原审批人并 WARNING；
  ④ 受托人正是提交人（四眼约束）→ 回落到原审批人并 WARNING；
  ⑤ 只展开一层（A→B→C 只取 B）。

决策侧（`decide_with_participation` 的 on_behalf_of 通道）已有既有测试覆盖，
本文件只验证「换处理人」的解析入口。
"""

import json
import logging
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services.approval_task_service import ApprovalTaskService

_SCHEMA = """
CREATE TABLE purchase_orders (
    id INTEGER PRIMARY KEY, order_no TEXT, org_id INTEGER, document_type_id INTEGER,
    status TEXT, approval_status TEXT, gross_amount REAL, net_amount REAL
);
CREATE TABLE tasks (
    id TEXT PRIMARY KEY, code TEXT UNIQUE, title TEXT NOT NULL, type TEXT NOT NULL,
    status TEXT NOT NULL, priority TEXT, app_id TEXT, executor_type TEXT NOT NULL,
    assign_policy TEXT, executor_candidates TEXT, executor_config TEXT,
    inputs TEXT, doc_ref TEXT, doc_ref_type TEXT, doc_ref_id TEXT,
    created_by TEXT, created_at TEXT, attempt INTEGER
);
CREATE TABLE task_delegations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delegator TEXT NOT NULL, delegate TEXT NOT NULL,
    scope_type TEXT NOT NULL DEFAULT 'any', scope_value TEXT,
    effective_from TEXT, effective_to TEXT,
    status TEXT NOT NULL DEFAULT 'active', reason TEXT,
    created_by TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE users (username TEXT PRIMARY KEY, status TEXT);
"""


class _MemDS:
    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or []))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, list(params or []))


@pytest.fixture
def conn():
    connection = sqlite3.connect(':memory:')
    connection.executescript(_SCHEMA)
    yield connection
    connection.close()


@pytest.fixture
def ds(conn):
    return _MemDS(conn)


def _insert_order(conn, order_id=1):
    conn.execute(
        'INSERT INTO purchase_orders (id, order_no, org_id, document_type_id, '
        'status, approval_status, gross_amount) '
        "VALUES (?, 'PO-202611-000001', 1, 1, 'draft', 'not_required', 12000.0)",
        [order_id])


def _insert_delegation(conn, delegation_id=1, delegator='manager', delegate='alice',
                       scope_type='any', scope_value=None,
                       effective_from=None, effective_to=None, status='active'):
    conn.execute(
        'INSERT INTO task_delegations (id, delegator, delegate, scope_type, '
        'scope_value, effective_from, effective_to, status) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [delegation_id, delegator, delegate, scope_type, scope_value,
         effective_from, effective_to, status])


def _snapshot(approver='manager', stage_no=1, step_no=1):
    return {
        'policy_code': 'PO_AMOUNT',
        'steps': [{
            'step_no': step_no,
            'stage_no': stage_no,
            'approver_type': 'user',
            'approver_ref': approver,
            'approve_mode': 'any',
            'action_type': 'approve',
        }],
    }


def _created_task(ds, task_id):
    return ds.query('SELECT * FROM tasks WHERE id = ?', [task_id])[0]


def test_active_delegation_replaces_candidate(conn, ds):
    _insert_order(conn)
    _insert_delegation(conn)
    task_id = ApprovalTaskService(ds).create_task(
        'purchase_order', 1, policy_snapshot=_snapshot(), actor='tester')

    row = _created_task(ds, task_id)
    assert json.loads(row['executor_candidates']) == ['alice']
    config = json.loads(row['executor_config'])
    assert config['delegation'] == [
        {'from': 'manager', 'to': 'alice', 'delegation_id': 1}]


def test_expired_delegation_keeps_original(conn, ds):
    _insert_order(conn)
    _insert_delegation(conn, effective_to='2020-01-01')
    task_id = ApprovalTaskService(ds).create_task(
        'purchase_order', 1, policy_snapshot=_snapshot(), actor='tester')

    row = _created_task(ds, task_id)
    assert json.loads(row['executor_candidates']) == ['manager']
    assert 'delegation' not in json.loads(row['executor_config'])


def test_scope_mismatch_keeps_original(conn, ds):
    _insert_order(conn)
    _insert_delegation(conn, scope_type='doc_ref_type', scope_value='sales_order')
    task_id = ApprovalTaskService(ds).create_task(
        'purchase_order', 1, policy_snapshot=_snapshot(), actor='tester')

    row = _created_task(ds, task_id)
    assert json.loads(row['executor_candidates']) == ['manager']


def test_inactive_delegate_falls_back_with_warning(conn, ds, caplog):
    _insert_order(conn)
    _insert_delegation(conn)
    conn.execute("INSERT INTO users (username, status) VALUES ('alice', 'disabled')")

    with caplog.at_level(logging.WARNING):
        task_id = ApprovalTaskService(ds).create_task(
            'purchase_order', 1, policy_snapshot=_snapshot(), actor='tester')

    row = _created_task(ds, task_id)
    assert json.loads(row['executor_candidates']) == ['manager']
    assert '受托人已停用/离职' in caplog.text


def test_delegate_is_submitter_rejected_by_four_eyes(conn, ds, caplog):
    """受托人 = 提交人：maker-checker 失效，回落到原审批人。"""
    _insert_order(conn)
    _insert_delegation(conn, delegate='tester')
    conn.execute("INSERT INTO users (username, status) VALUES ('tester', 'active')")

    with caplog.at_level(logging.WARNING):
        task_id = ApprovalTaskService(ds).create_task(
            'purchase_order', 1, policy_snapshot=_snapshot(), actor='tester')

    row = _created_task(ds, task_id)
    assert json.loads(row['executor_candidates']) == ['manager']
    assert '四眼约束' in caplog.text


def test_delegation_expands_only_one_layer(conn, ds):
    _insert_order(conn)
    _insert_delegation(conn, delegation_id=1, delegator='manager', delegate='alice')
    _insert_delegation(conn, delegation_id=2, delegator='alice', delegate='bob')
    task_id = ApprovalTaskService(ds).create_task(
        'purchase_order', 1, policy_snapshot=_snapshot(), actor='tester')

    row = _created_task(ds, task_id)
    assert json.loads(row['executor_candidates']) == ['alice']