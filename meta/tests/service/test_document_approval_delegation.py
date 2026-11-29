# -*- coding: utf-8 -*-
"""审批委托接线测试（批次 F / CAP-26 F-1，on-behalf 口径）

单一事实（SSOT）验收：
  · 委托配置唯一真源 = `task_delegations`（有效期内 + 范围命中）；
  · 建单/推进只按策略取人，**不因委托改写 `executor_candidates`**，
    也不写 `executor_config.delegation` 这类第二份委托事实；
  · 代投发生在决策侧：`task_participations.on_behalf_of` 留痕，
    由 `test_task_delegation.py::TestDelegatedDecision` 覆盖，本文件不重复造第二套；
  · 委托表缺失 / 过期 / 范围不符 → 建单照常，候选池仍是策略解析结果。

本文件只锁「建单不写第二份委托事实」这一条，防止回退到替换候选人语义。
"""

import json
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


def test_active_delegation_does_not_rewrite_candidates(conn, ds):
    """有效委托不参与建单取人：候选池仍是策略解析出的原审批人。"""
    _insert_order(conn)
    _insert_delegation(conn)
    task_id = ApprovalTaskService(ds).create_task(
        'purchase_order', 1, policy_snapshot=_snapshot(), actor='tester')

    row = _created_task(ds, task_id)
    assert json.loads(row['executor_candidates']) == ['manager']
    assert 'delegation' not in json.loads(row['executor_config'])


def test_expired_delegation_has_no_effect_on_candidates(conn, ds):
    _insert_order(conn)
    _insert_delegation(conn, effective_to='2020-01-01')
    task_id = ApprovalTaskService(ds).create_task(
        'purchase_order', 1, policy_snapshot=_snapshot(), actor='tester')

    row = _created_task(ds, task_id)
    assert json.loads(row['executor_candidates']) == ['manager']


def test_scope_mismatch_has_no_effect_on_candidates(conn, ds):
    _insert_order(conn)
    _insert_delegation(conn, scope_type='doc_ref_type', scope_value='sales_order')
    task_id = ApprovalTaskService(ds).create_task(
        'purchase_order', 1, policy_snapshot=_snapshot(), actor='tester')

    row = _created_task(ds, task_id)
    assert json.loads(row['executor_candidates']) == ['manager']


def test_missing_delegation_table_does_not_block_creation(conn, ds):
    """委托表缺失（未迁移）是 fail-open：建单照常，候选池不变。"""
    _insert_order(conn)
    conn.execute('DROP TABLE task_delegations')
    task_id = ApprovalTaskService(ds).create_task(
        'purchase_order', 1, policy_snapshot=_snapshot(), actor='tester')

    row = _created_task(ds, task_id)
    assert json.loads(row['executor_candidates']) == ['manager']