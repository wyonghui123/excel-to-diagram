# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: v301 迁移文件库用例为 sqlite-only 保留，状态机/动作用例已后端中性
"""销售报价状态推进 / 审批决策 / P2 动作验收

合并自 test_sales_quotation_actions.py + test_sales_quotation_p2_actions.py。

依据 docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4
      §5.1 状态机 · §15.3 详情动作 · §4.8 / R-SQ-8 审批 · R-SQ-17 撤回 · §12 P2

覆盖:
  · submit / accept / cancel 正常推进与非法来源态
  · reject 原因必填 + reject_reason 落库
  · withdraw 审批已通过拒绝、待审批撤回并作废 tasks
  · approve / approval_reject 只改 approval_status
  · 详情页 source_doc_id 入参兼容
  · v301 reject_reason 列迁移
  · P2：行拒绝 / 批量过期 / 毛利预览 / accept 预检 / convert dry_run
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
from meta.tests.test_db_support import new_compat_conn


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    """玩具 DDL 无 tenant_id 列，PG 侧关闭严格租户守卫。"""
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)

SCHEMA = """
CREATE TABLE sales_quotations (
    id INTEGER PRIMARY KEY,
    quote_no TEXT,
    status TEXT,
    approval_status TEXT,
    org_id INTEGER,
    document_type_id INTEGER,
    valid_to TEXT,
    updated_at TEXT,
    reject_reason TEXT
);
CREATE TABLE sales_quotation_lines (
    id INTEGER PRIMARY KEY,
    quote_id INTEGER,
    line_no TEXT,
    status TEXT,
    reject_reason TEXT,
    line_type_id INTEGER,
    item_id INTEGER,
    qty REAL,
    unit_price REAL
);
CREATE TABLE tasks (
    id TEXT PRIMARY KEY,
    type TEXT,
    doc_ref TEXT,
    status TEXT
);
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY,
    scope_bo TEXT,
    level TEXT,
    code TEXT,
    name TEXT,
    line_category TEXT,
    delivery_relevant INTEGER,
    status TEXT
);
CREATE TABLE calc_results (
    id INTEGER PRIMARY KEY,
    document_type TEXT,
    document_id INTEGER,
    document_line_id INTEGER,
    result_semantic TEXT,
    status TEXT,
    sign TEXT,
    amount REAL
);
"""


class _Result:
    def __init__(self, success=True, message=None):
        self.success = success
        self.message = message
        self.error = None


class _Framework:
    """按 bo 后缀分流：_line → 行表，其余 → 头表。"""

    def __init__(self, ds):
        self.ds = ds

    def execute(self, bo, action, payload):
        table = 'sales_quotation_lines' if str(bo).endswith('line') \
            else 'sales_quotations'
        fields = [key for key in payload if key != 'id']
        if fields:
            self.ds.execute(
                'UPDATE %s SET %s WHERE id = ?'
                % (table, ', '.join('%s = ?' % f for f in fields)),
                [payload[f] for f in fields] + [payload['id']])
        return _Result()


@pytest.fixture
def env(monkeypatch):
    conn = new_compat_conn('sales_quotation.db')
    conn.executescript(SCHEMA)
    ds = MemDS(conn)
    framework = _Framework(ds)
    monkeypatch.setattr(actions, '_get_ds', lambda: ds)
    monkeypatch.setattr(actions, 'inject_user_context', lambda *a, **k: False)
    import meta.core.bo_framework as bo_framework_module
    monkeypatch.setattr(bo_framework_module.bo_framework, 'execute',
                        framework.execute)
    return conn, ds


def _quote(conn, quote_id=1, status='draft', approval='not_required',
           reject_reason=None, valid_to='2026-12-31'):
    conn.execute(
        'INSERT INTO sales_quotations (id, quote_no, status, approval_status, '
        'org_id, document_type_id, valid_to, reject_reason) '
        'VALUES (?, ?, ?, ?, 1, 1, ?, ?)',
        [quote_id, 'SQ-202611-%05d' % quote_id, status, approval, valid_to,
         reject_reason])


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
    assert spec['id_key'] == 'quote_id'
    assert spec['decision_actions'] == {
        'approve': 'sales_quotation.approve',
        'reject': 'sales_quotation.approval_reject',
    }


# ---------------------------------------------------------------------------
# v301
# ---------------------------------------------------------------------------

def test_v301_adds_reject_reason_is_idempotent(tmp_path):
    conn = new_compat_conn('app.db', tmp_path=tmp_path)
    try:
        conn.execute('CREATE TABLE sales_quotations (id INTEGER PRIMARY KEY)')
        conn.commit()

        assert v301.migrate_conn(conn) is True
        conn.commit()
        assert v301.verify_conn(conn) is True
        assert v301.migrate_conn(conn) is True
        conn.commit()
        assert v301.verify_conn(conn) is True

        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(sales_quotations)')}
        assert 'reject_reason' in columns
        assert v301.rollback_conn(conn) is True
    finally:
        conn.close()


# ============================================================================
# P2 Action：行拒绝 / 批量过期 / 毛利预览（Spec §12 P2）
# ============================================================================

def _line(conn, line_id=11, quote_id=1, status='open', line_type_id=1,
          item_id=1, qty=2, unit_price=100, reject_reason=None):
    conn.execute(
        'INSERT INTO sales_quotation_lines (id, quote_id, line_no, status, '
        'reject_reason, line_type_id, item_id, qty, unit_price) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [line_id, quote_id, str(line_id * 10), status, reject_reason,
         line_type_id, item_id, qty, unit_price])


def _types(conn):
    conn.execute("INSERT INTO type_definitions (id, scope_bo, level, code, "
                 "name, line_category, delivery_relevant, status) VALUES "
                 "(1, 'sales_quotation', 'line', 'SQL_STD', '标准行', "
                 "'material', 1, 'active')")
    conn.execute("INSERT INTO type_definitions (id, scope_bo, level, code, "
                 "name, line_category, delivery_relevant, status) VALUES "
                 "(2, 'sales_quotation', 'line', 'SQL_TXT', '文本行', "
                 "'text', 0, 'active')")


# ---------------------------------------------------------------- 行拒绝
def test_reject_line_sets_cancelled_and_reason(env):
    conn, _ds = env
    _quote(conn)
    _line(conn)

    result = actions.reject_line_handler(
        {'sales_quotation_line_id': 11, 'reason': '客户不要这一项'})

    assert result['success'] is True
    row = conn.execute(
        'SELECT status, reject_reason FROM sales_quotation_lines WHERE id = 11'
    ).fetchone()
    assert row == ('cancelled', '客户不要这一项')


def test_reject_line_requires_reason(env):
    conn, _ds = env
    _quote(conn)
    _line(conn)

    result = actions.reject_line_handler({'sales_quotation_line_id': 11})

    assert result['success'] is False
    assert result.get('code') == 'SQ_ERR_REJECT_REASON_REQUIRED'


def test_reject_line_blocked_for_accepted_quote(env):
    conn, _ds = env
    _quote(conn, status='accepted')
    _line(conn)

    result = actions.reject_line_handler(
        {'sales_quotation_line_id': 11, 'reason': '迟到'})

    assert result['success'] is False
    assert result.get('code') == 'SQ_ERR_LINE_LOCKED'


def test_reject_line_is_idempotent(env):
    conn, _ds = env
    _quote(conn)
    _line(conn, status='cancelled', reject_reason='已拒')

    result = actions.reject_line_handler(
        {'sales_quotation_line_id': 11, 'reason': '重复'})

    assert result['success'] is True
    assert result['data']['new_status'] == 'cancelled'


# ---------------------------------------------------------------- 批量过期
def test_expire_stale_dry_run_then_execute(env):
    conn, _ds = env
    _quote(conn, quote_id=1, status='submitted', valid_to='2026-01-01')
    _quote(conn, quote_id=2, status='accepted', valid_to='2026-01-01')

    preview = actions.expire_stale_handler({'dry_run': True})
    assert preview['success'] is True
    assert preview['data']['count'] == 1
    assert conn.execute(
        'SELECT status FROM sales_quotations WHERE id = 1').fetchone()[0] \
        == 'submitted'

    executed = actions.expire_stale_handler({'dry_run': False})
    assert executed['success'] is True
    assert [row['quote_no'] for row in executed['data']['quotes']] \
        == ['SQ-202611-00001']
    statuses = dict(conn.execute(
        'SELECT id, status FROM sales_quotations').fetchall())
    assert statuses == {1: 'expired', 2: 'accepted'}


# ---------------------------------------------------------------- 毛利预览
def test_margin_preview_reads_cost_and_skips_text_lines(env):
    conn, _ds = env
    _quote(conn)
    _types(conn)
    _line(conn, line_id=11, line_type_id=1, qty=2, unit_price=100)
    _line(conn, line_id=12, line_type_id=2, item_id=None)
    conn.execute(
        "INSERT INTO calc_results (document_type, document_id, "
        "document_line_id, result_semantic, status, sign, amount) VALUES "
        "('sales_quotation', 1, 11, 'cost', 'active', '+', 150)")

    result = actions.margin_preview_handler({'sales_quotation_id': 1})

    assert result['success'] is True
    lines = result['data']['lines']
    assert len(lines) == 1
    assert lines[0]['line_id'] == 11
    assert lines[0]['revenue'] == 200.0
    assert lines[0]['cost'] == 150.0
    assert lines[0]['margin_percent'] == 25.0
    assert result['data']['total_margin_percent'] == 25.0


# ---------------------------------------------------------------- 动作预检
def test_accept_validate_does_not_change_status(env):
    conn, _ds = env
    _quote(conn, status='submitted')
    _line(conn)

    result = actions.accept_quotation_handler(
        {'sales_quotation_id': 1, 'mode': 'validate'})

    assert result['success'] is True
    assert result['data']['dry_run'] is True
    assert result['data']['new_status'] == 'accepted'
    assert conn.execute(
        'SELECT status FROM sales_quotations WHERE id = 1').fetchone()[0] \
        == 'submitted'


def test_accept_validate_rejects_illegal_state(env):
    conn, _ds = env
    _quote(conn, status='draft')
    _line(conn)

    result = actions.accept_quotation_handler(
        {'sales_quotation_id': 1, 'mode': 'validate'})

    assert result['success'] is False
    assert result['code'] == 'SQ_ERR_STATE_TRANSITION'


def test_convert_handler_passes_dry_run(monkeypatch):
    from meta.services import sales_quotation_conversion_service as conv

    captured = {}

    class _Service:
        def convert(self, quote_id, header, lines, price_mode=None,
                    dry_run=False):
            captured['dry_run'] = dry_run
            return {'dry_run': dry_run, 'line_count': 2, 'order_no': None}

    monkeypatch.setattr(conv, 'SalesQuotationConversionService', _Service)
    monkeypatch.setattr(conv, 'inject_user_context', lambda *a, **k: False)

    result = conv.convert_quotation_handler(
        {'quote_id': 1, 'mode': 'validate'})

    assert captured['dry_run'] is True
    assert result['success'] is True
    assert '预检' in result['message']

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
