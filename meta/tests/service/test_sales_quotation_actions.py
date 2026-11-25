# -*- coding: utf-8 -*-
"""销售报价状态推进 / 审批决策 Action 验收

依据 docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4
      §5.1 状态机 · §15.3 详情动作 · §4.8 / R-SQ-8 审批 · R-SQ-17 撤回

覆盖:
  · submit / accept / cancel 正常推进与非法来源态
  · reject 原因必填 + reject_reason 落库
  · withdraw 审批已通过拒绝、待审批撤回并作废 tasks
  · approve / approval_reject 只改 approval_status
  · 详情页 source_doc_id 入参兼容
  · v301 reject_reason 列迁移
"""

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v301__sales_quotation_reject_reason as v301
from meta.services import sales_quotation_actions as actions
from meta.services import sales_quotation_conversion_service as conversion
from meta.core import generic_action
from meta.core.action_kernel import ActionSpec, resolve_target_id
from meta.core.approval_meta_loader import get_approval_meta
from meta.tests.inventory_test_doubles import MemDS

SCHEMA = """
CREATE TABLE sales_quotations (
    id INTEGER PRIMARY KEY,
    quote_no TEXT,
    status TEXT,
    approval_status TEXT,
    reject_reason TEXT
);
CREATE TABLE tasks (
    id TEXT PRIMARY KEY,
    type TEXT,
    doc_ref TEXT,
    status TEXT
);
"""


class _Result:
    success = True
    message = None
    error = None


class _Framework:
    def __init__(self, ds):
        self.ds = ds

    def execute(self, bo, action, payload):
        fields = [key for key in payload if key != 'id']
        if fields:
            self.ds.execute(
                'UPDATE sales_quotations SET %s WHERE id = ?'
                % ', '.join('%s = ?' % f for f in fields),
                [payload[f] for f in fields] + [payload['id']])
        return _Result()


@pytest.fixture
def env(monkeypatch):
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.executescript(SCHEMA)
    ds = MemDS(conn)
    framework = _Framework(ds)
    monkeypatch.setattr(actions, '_get_ds', lambda: ds)
    monkeypatch.setattr(actions, '_set_user_context', lambda: None)
    import meta.core.bo_framework as bo_framework_module
    monkeypatch.setattr(bo_framework_module.bo_framework, 'execute',
                        framework.execute)
    return conn, ds


def _quote(conn, status='draft', approval='not_required', quote_id=1,
           reject_reason=None):
    conn.execute(
        'INSERT INTO sales_quotations (id, quote_no, status, approval_status, '
        'reject_reason) VALUES (?, ?, ?, ?, ?)',
        [quote_id, 'SQ-202611-00001', status, approval, reject_reason])


def _row(conn, quote_id=1):
    return conn.execute(
        'SELECT status, approval_status, reject_reason FROM sales_quotations '
        'WHERE id = ?', [quote_id]).fetchone()


def _task(conn, status='pending', quote_id=1):
    conn.execute("INSERT INTO tasks (id, type, doc_ref, status) VALUES (?, "
                 "'approval', ?, ?)", ['t1', str(quote_id), status])


# ---------------------------------------------------------------------------
# 状态推进
# ---------------------------------------------------------------------------

def test_submit_accept_cancel(env):
    conn, _ = env
    _quote(conn, status='draft')
    result = actions.submit_quotation_handler({'source_doc_id': 1})
    assert result['success'] is True
    assert _row(conn)[0] == 'submitted'

    result = actions.accept_quotation_handler({'source_doc_id': 1})
    assert result['success'] is True
    assert _row(conn)[0] == 'accepted'

    _quote(conn, status='draft', quote_id=2)
    result = actions.cancel_quotation_handler({'sales_quotation_id': 2})
    assert result['success'] is True
    assert _row(conn, 2)[0] == 'cancelled'


def test_submit_rejects_illegal_source_state(env):
    conn, _ = env
    _quote(conn, status='accepted')
    result = actions.submit_quotation_handler({'id': 1})
    assert result['success'] is False
    assert result['code'] == 'SQ_ERR_STATE_TRANSITION'


def test_transition_is_idempotent(env):
    conn, _ = env
    _quote(conn, status='submitted')
    result = actions.submit_quotation_handler({'id': 1})
    assert result['success'] is True
    assert _row(conn)[0] == 'submitted'


def test_reject_requires_reason_and_persists_it(env):
    conn, _ = env
    _quote(conn, status='submitted')
    result = actions.reject_quotation_handler({'id': 1})
    assert result['success'] is False
    assert result['code'] == 'SQ_ERR_REJECT_REASON_REQUIRED'

    result = actions.reject_quotation_handler({'id': 1, 'reason': '价格偏高'})
    assert result['success'] is True
    assert _row(conn) == ('rejected', 'not_required', '价格偏高')


def test_withdraw_blocks_approved_and_cancels_pending_tasks(env):
    conn, _ = env
    _quote(conn, status='submitted', approval='approved')
    result = actions.withdraw_quotation_handler({'id': 1})
    assert result['success'] is False
    assert result['code'] == 'SQ_ERR_WITHDRAW_APPROVED'

    _quote(conn, status='submitted', approval='pending', quote_id=2)
    _task(conn, quote_id=2)
    result = actions.withdraw_quotation_handler({'id': 2})
    assert result['success'] is True
    assert _row(conn, 2)[:2] == ('draft', 'not_required')
    assert conn.execute(
        'SELECT status FROM tasks WHERE doc_ref = ?', ['2']).fetchone()[0] \
        == 'cancelled'


# ---------------------------------------------------------------------------
# 审批决策（[G-B] 由 generic_action 按 YAML 声明执行，无 Python handler）
# ---------------------------------------------------------------------------

APPROVE_OPTIONS = {
    'approval_only': True, 'approval_status': 'approved',
    'approval_from': 'pending', 'require_status': ['submitted'],
}
REJECT_OPTIONS = {
    'approval_only': True, 'approval_status': 'rejected',
    'approval_from': 'pending', 'require_status': ['submitted'],
    'copy_fields': {'reject_reason': 'comment'},
}


def test_approve_keeps_submitted_and_marks_approved(env):
    conn, ds = env
    _quote(conn, status='submitted', approval='pending')
    result = generic_action.execute(
        ds, 'sales_quotation', 'approve', {'id': 1}, options=APPROVE_OPTIONS)
    assert result['success'] is True
    assert result['data']['new_status'] == 'submitted'
    assert _row(conn)[:2] == ('submitted', 'approved')


def test_approval_reject_marks_rejected_with_comment(env):
    conn, ds = env
    _quote(conn, status='submitted', approval='pending')
    result = generic_action.execute(
        ds, 'sales_quotation', 'approval_reject',
        {'id': 1, 'comment': '折扣超限'}, options=REJECT_OPTIONS)
    assert result['success'] is True
    assert _row(conn) == ('submitted', 'rejected', '折扣超限')


def test_approval_requires_pending(env):
    conn, ds = env
    _quote(conn, status='submitted', approval='approved')
    result = generic_action.execute(
        ds, 'sales_quotation', 'approve', {'id': 1}, options=APPROVE_OPTIONS)
    assert result['success'] is True          # 同值幂等
    result = generic_action.execute(
        ds, 'sales_quotation', 'approval_reject', {'id': 1},
        options=REJECT_OPTIONS)
    assert result['success'] is False
    assert result['code'] == 'INVALID_STATUS'


def test_approval_requires_submitted_status(env):
    conn, ds = env
    _quote(conn, status='draft', approval='pending')
    result = generic_action.execute(
        ds, 'sales_quotation', 'approve', {'id': 1}, options=APPROVE_OPTIONS)
    assert result['success'] is False
    assert result['code'] == 'INVALID_STATUS'


def test_approval_actions_declared_without_handler():
    from meta.core.action_runtime_loader import load_declarations

    declarations = {item.action_ref: item for item in load_declarations()}
    approve = declarations['sales_quotation.approve']
    assert approve.is_generic
    assert approve.generic_options()['approval_status'] == 'approved'
    assert approve.generic_options()['require_status'] == ['submitted']
    reject = declarations['sales_quotation.approval_reject']
    assert reject.is_generic
    assert reject.generic_options()['copy_fields'] == {
        'reject_reason': 'comment'}


# ---------------------------------------------------------------------------
# 契约
# ---------------------------------------------------------------------------

def test_detail_page_source_doc_id_is_accepted():
    assert actions._record_id({'source_doc_id': 7}) == 7
    assert resolve_target_id(
        {'source_doc_id': 8},
        ActionSpec('sales_quotation.approve',
                   object_type='sales_quotation')) == 8
    assert conversion._quote_id({'source_doc_id': 9}) == 9


def test_approval_task_wiring_for_sales_quotation():
    # M1 收敛：审批元数据统一走 YAML approval: 段（APPROVAL_TASK_SPECS 已删除）
    spec = get_approval_meta('sales_quotation')
    assert spec['table'] == 'sales_quotations'
    assert spec['id_key'] == 'sales_quotation_id'
    assert spec['decision_actions'] == {
        'approve': 'sales_quotation.approve',
        'reject': 'sales_quotation.reject',
    }


# ---------------------------------------------------------------------------
# v301
# ---------------------------------------------------------------------------

def test_v301_adds_reject_reason_is_idempotent(tmp_path):
    path = tmp_path / 'app.db'
    conn = sqlite3.connect(str(path))
    conn.execute('CREATE TABLE sales_quotations (id INTEGER PRIMARY KEY)')
    conn.commit()
    conn.close()

    assert v301.migrate(path) is True
    assert v301.verify(path) is True
    assert v301.migrate(path) is True
    assert v301.verify(path) is True

    conn = sqlite3.connect(str(path))
    columns = {row[1] for row in conn.execute(
        'PRAGMA table_info(sales_quotations)')}
    conn.close()
    assert 'reject_reason' in columns
    assert v301.rollback(path) is True
