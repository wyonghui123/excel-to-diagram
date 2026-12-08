# -*- coding: utf-8 -*-
"""审批流合并测试：策略求值 / 建审批待办 / BO 决策 / 撤回 / 投影纪律 / 策略配置服务。

合并覆盖三块（原三个文件已由本文件取代）：
  ① 单据审批规则（DocumentApprovalResolver 求值、ApprovalTaskService 建单、
     purchase_order.approve / .reject BO Action、withdraw 撤回）；
  ② 审批投影纪律（审批引擎可执行代码不得读 approval_status，tokenize 静态扫描）；
  ③ 审批策略配置服务（CRUD / 版本、fail-closed 校验、preview 薄适配、路由 401）。
"""

import json
import os
import sqlite3
import tokenize
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api.approval_policy_api import approval_policy_bp
from meta.core import generic_action
from meta.services import approval_policy_admin_service as policy_admin_service
from meta.services import document_approval_decision
from meta.services.approval_task_service import ApprovalTaskService
from meta.services.document_approval_decision import withdraw_approval
from meta.services.document_approval_service import DocumentApprovalResolver

# ===========================================================================
# ① 单据审批规则（来源：test_document_approval.py）
# ===========================================================================

_APPROVAL_SCHEMA = """
CREATE TABLE purchase_orders (
    id INTEGER PRIMARY KEY, order_no TEXT, org_id INTEGER, document_type_id INTEGER,
    status TEXT, approval_status TEXT, gross_amount REAL, net_amount REAL
);
CREATE TABLE approval_policies (
    id INTEGER PRIMARY KEY, code TEXT, name TEXT, scope_bo TEXT,
    trigger_action TEXT, task_type TEXT, status TEXT, priority INTEGER,
    effective_from TEXT, effective_to TEXT
);
CREATE TABLE approval_policy_conditions (
    id INTEGER PRIMARY KEY, policy_id INTEGER, group_no INTEGER, field_id TEXT,
    operator TEXT, value_number REAL, value_text TEXT, value_json TEXT
);
CREATE TABLE approval_policy_steps (
    id INTEGER PRIMARY KEY, policy_id INTEGER, step_no INTEGER,
    stage_no INTEGER, approver_type TEXT, approver_ref TEXT,
    min_amount REAL, max_amount REAL,
    approve_mode TEXT, action_type TEXT, routing_json TEXT, sla_hours INTEGER
);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, domain TEXT,
    value_type TEXT, target_bo TEXT, default_value TEXT, description TEXT,
    status TEXT
);
CREATE TABLE control_parameter_values (
    id INTEGER PRIMARY KEY, control_parameter_id INTEGER, org_id INTEGER,
    document_type_id INTEGER, line_type_id INTEGER, item_group_id INTEGER,
    specificity_rank INTEGER, value TEXT, status TEXT, description TEXT
);
CREATE TABLE tasks (
    id TEXT PRIMARY KEY, code TEXT UNIQUE, title TEXT NOT NULL, type TEXT NOT NULL,
    status TEXT NOT NULL, priority TEXT, app_id TEXT, executor_type TEXT NOT NULL,
    assign_policy TEXT, executor_candidates TEXT, executor_config TEXT,
    inputs TEXT, doc_ref TEXT, doc_ref_type TEXT, doc_ref_id TEXT,
    created_by TEXT, created_at TEXT, attempt INTEGER
);
INSERT INTO control_parameter_defs
    (id, code, name, domain, value_type, target_bo, default_value, status)
VALUES (1, 'approval_enabled', '启用审批', 'procurement', 'bool',
        'purchase_order', 'true', 'active');
"""


class _ApprovalMemDS:
    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or []))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, list(params or []))


@pytest.fixture
def da_conn():
    connection = sqlite3.connect(':memory:')
    connection.executescript(_APPROVAL_SCHEMA)
    yield connection
    connection.close()


@pytest.fixture
def da_ds(da_conn):
    return _ApprovalMemDS(da_conn)


def _da_insert_order(da_conn, order_id=1, gross_amount=12000.0, document_type_id=1,
                     org_id=1, status='draft'):
    da_conn.execute(
        'INSERT INTO purchase_orders (id, order_no, org_id, document_type_id, '
        'status, approval_status, gross_amount) '
        "VALUES (?, 'PO-202611-000001', ?, ?, ?, 'not_required', ?)",
        [order_id, org_id, document_type_id, status, gross_amount])


def _da_insert_policy(da_conn, policy_id=1, code='PO_AMOUNT', scope_bo='purchase_order',
                      trigger_action='submit', status='active', priority=0,
                      effective_from=None, effective_to=None):
    da_conn.execute(
        'INSERT INTO approval_policies (id, code, name, scope_bo, trigger_action, '
        'status, priority, effective_from, effective_to) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [policy_id, code, code, scope_bo, trigger_action, status, priority,
         effective_from, effective_to])


def _da_insert_condition(da_conn, condition_id=1, policy_id=1, field_id='gross_amount',
                         operator='>=', value_number=10000, value_text=None,
                         value_json=None):
    da_conn.execute(
        'INSERT INTO approval_policy_conditions '
        '(id, policy_id, group_no, field_id, operator, value_number, value_text, '
        'value_json) VALUES (?, ?, 1, ?, ?, ?, ?, ?)',
        [condition_id, policy_id, field_id, operator, value_number,
         value_text, value_json])


def _da_insert_step(da_conn, step_id=1, policy_id=1, step_no=1, approver_ref='manager',
                    min_amount=None, max_amount=None):
    da_conn.execute(
        'INSERT INTO approval_policy_steps (id, policy_id, step_no, approver_type, '
        'approver_ref, min_amount, max_amount, approve_mode, sla_hours) '
        "VALUES (?, ?, ?, 'role', ?, ?, ?, 'any', 24)",
        [step_id, policy_id, step_no, approver_ref, min_amount, max_amount])


# ---------------- 策略求值 ----------------

def test_no_policy_means_not_required(da_conn, da_ds):
    _da_insert_order(da_conn)
    result = DocumentApprovalResolver(da_ds).resolve('purchase_order', 1)
    assert result['required'] is False
    assert result['reason'] == 'no_policy'
    assert result['amount'] == 12000.0


def test_record_not_found_is_not_required(da_ds):
    result = DocumentApprovalResolver(da_ds).resolve('purchase_order', 999)
    assert result['required'] is False
    assert result['reason'] == 'record_not_found'


def test_invalid_object_rejected(da_ds):
    result = DocumentApprovalResolver(da_ds).resolve('unknown_bo', 1)
    assert result['required'] is False
    assert result['reason'] == 'invalid_object'


def test_approval_disabled_by_control_parameter(da_conn, da_ds):
    """组织级紧急旁路：approval_enabled=false 直接免审批。"""
    _da_insert_order(da_conn)
    _da_insert_policy(da_conn)
    da_conn.execute(
        'INSERT INTO control_parameter_values (id, control_parameter_id, org_id, '
        'specificity_rank, value, status) '
        "VALUES (1, 1, 1, 1, 'false', 'active')")
    result = DocumentApprovalResolver(da_ds).resolve('purchase_order', 1)
    assert result['required'] is False
    assert result['reason'] == 'disabled'
    assert result['policy_code'] is None


def test_amount_condition_match(da_conn, da_ds):
    _da_insert_order(da_conn, gross_amount=12000.0)
    _da_insert_policy(da_conn)
    _da_insert_condition(da_conn, value_number=10000)
    _da_insert_step(da_conn)
    result = DocumentApprovalResolver(da_ds).resolve('purchase_order', 1)
    assert result['required'] is True
    assert result['reason'] == 'matched'
    assert result['policy_code'] == 'PO_AMOUNT'
    assert result['snapshot']['amount'] == 12000.0


def test_amount_condition_miss(da_conn, da_ds):
    _da_insert_order(da_conn, gross_amount=5000.0)
    _da_insert_policy(da_conn)
    _da_insert_condition(da_conn, value_number=10000)
    result = DocumentApprovalResolver(da_ds).resolve('purchase_order', 1)
    assert result['required'] is False
    assert result['reason'] == 'no_policy'


def test_condition_in_operator(da_conn, da_ds):
    """多值条件：value_text 逗号分隔 + in。"""
    _da_insert_order(da_conn, document_type_id=3, gross_amount=1000.0)
    _da_insert_policy(da_conn)
    _da_insert_condition(da_conn, field_id='document_type_id', operator='in',
                         value_number=None, value_text='1,3,5')
    _da_insert_step(da_conn)
    assert DocumentApprovalResolver(da_ds).resolve(
        'purchase_order', 1)['required'] is True


def test_condition_between_operator(da_conn, da_ds):
    _da_insert_order(da_conn, gross_amount=8000.0)
    _da_insert_policy(da_conn)
    _da_insert_condition(da_conn, operator='between', value_number=None,
                         value_json='[5000, 10000]')
    _da_insert_step(da_conn)
    assert DocumentApprovalResolver(da_ds).resolve(
        'purchase_order', 1)['required'] is True


def test_priority_and_effective_window(da_conn, da_ds):
    _da_insert_order(da_conn)
    _da_insert_policy(da_conn, policy_id=1, code='LOW', priority=5)
    _da_insert_policy(da_conn, policy_id=2, code='HIGH', priority=10)
    _da_insert_step(da_conn, step_id=1, policy_id=2)
    result = DocumentApprovalResolver(da_ds).resolve('purchase_order', 1)
    assert result['policy_code'] == 'HIGH'


def test_expired_policy_ignored(da_conn, da_ds):
    _da_insert_order(da_conn)
    _da_insert_policy(da_conn, effective_to='2020-01-01')
    result = DocumentApprovalResolver(da_ds).resolve('purchase_order', 1)
    assert result['required'] is False
    assert result['reason'] == 'no_policy'


def test_future_policy_ignored(da_conn, da_ds):
    _da_insert_order(da_conn)
    _da_insert_policy(da_conn, effective_from='2030-01-01')
    assert DocumentApprovalResolver(da_ds).resolve(
        'purchase_order', 1)['required'] is False


def test_cross_object_policy_ignored(da_conn, da_ds):
    """E13：scope_bo 不是当前对象的策略不得参与求值。"""
    _da_insert_order(da_conn)
    _da_insert_policy(da_conn, code='SR_POLICY', scope_bo='service_request')
    assert DocumentApprovalResolver(da_ds).resolve(
        'purchase_order', 1)['required'] is False


def test_step_amount_band(da_conn, da_ds):
    """R5：步骤按金额分段，只返回命中分段的步骤。"""
    _da_insert_order(da_conn, gross_amount=8000.0)
    _da_insert_policy(da_conn)
    _da_insert_step(da_conn, step_id=1, step_no=1, approver_ref='buyer',
                    min_amount=0, max_amount=5000)
    _da_insert_step(da_conn, step_id=2, step_no=2, approver_ref='cfo',
                    min_amount=5000, max_amount=None)
    result = DocumentApprovalResolver(da_ds).resolve('purchase_order', 1)
    assert len(result['steps']) == 1
    assert result['steps'][0]['approver_ref'] == 'cfo'


def test_snapshot_contains_policy_and_conditions(da_conn, da_ds):
    _da_insert_order(da_conn, gross_amount=12000.0)
    _da_insert_policy(da_conn)
    _da_insert_condition(da_conn, value_number=10000)
    _da_insert_step(da_conn)
    snapshot = DocumentApprovalResolver(da_ds).resolve(
        'purchase_order', 1)['snapshot']
    assert snapshot['object_type'] == 'purchase_order'
    assert snapshot['trigger_action'] == 'submit'
    assert snapshot['policy_code'] == 'PO_AMOUNT'
    assert snapshot['conditions']
    # M2：审批侧 explain 走统一谓词求值器（field / op / expected / actual / passed）
    assert snapshot['conditions_explain'] == [{
        'field': 'gross_amount',
        'op': 'ge',
        'expected': 10000,
        'actual': 12000.0,
        'passed': True,
    }]
    assert snapshot['steps'][0]['approver_ref'] == 'manager'
    assert snapshot['resolved_at']


# ---------------- 建审批待办 ----------------

def test_create_task_fields(da_conn, da_ds):
    _da_insert_order(da_conn)
    snapshot = {'policy_code': 'PO_AMOUNT', 'steps': []}
    task_id = ApprovalTaskService(da_ds).create_task(
        'purchase_order', 1, policy_snapshot=snapshot, actor='tester')
    assert task_id

    row = da_ds.query('SELECT * FROM tasks WHERE id = ?', [task_id])[0]
    assert row['title'] == '采购订单审批 #PO-202611-000001'
    assert row['type'] == 'approval'
    assert row['status'] == 'waiting_approval'
    assert row['app_id'] == 'procurement'
    assert row['doc_ref'] == '1'
    assert row['doc_ref_type'] == 'purchase_order'
    assert row['doc_ref_id'] == '1'
    assert row['created_by'] == 'tester'
    executor = json.loads(row['executor_config'])
    assert executor['decision_actions'] == {
        'approve': 'purchase_order.approve', 'reject': 'purchase_order.reject'}
    inputs = json.loads(row['inputs'])
    assert inputs['purchase_order_id'] == 1
    assert inputs['policy_snapshot'] == snapshot


def test_create_task_idempotent(da_conn, da_ds):
    _da_insert_order(da_conn)
    service = ApprovalTaskService(da_ds)
    first = service.create_task('purchase_order', 1)
    assert first
    assert service.create_task('purchase_order', 1) is None


def test_create_task_after_terminal(da_conn, da_ds):
    _da_insert_order(da_conn)
    service = ApprovalTaskService(da_ds)
    first = service.create_task('purchase_order', 1)
    da_ds.execute("UPDATE tasks SET status = 'done' WHERE id = ?", [first])
    second = service.create_task('purchase_order', 1)
    assert second and second != first


def test_create_task_skips_unknown_object(da_ds):
    assert ApprovalTaskService(da_ds).create_task('unknown_bo', 1) is None
    assert ApprovalTaskService(da_ds).create_task('purchase_order', None) is None


# ---------------- BO Action ----------------

def _da_ok_result():
    return SimpleNamespace(success=True, message='', error=None)


# [G-B2] 审批决策已声明化：与 purchase_order.yaml 的 action_runtime 同口径
APPROVE_OPTIONS = {
    'approval_status': 'approved', 'require_status': ['submitted'],
    'framework_update': True, 'bo_status': 'confirmed',
}
REJECT_OPTIONS = {
    'approval_status': 'rejected', 'require_status': ['submitted'],
    'framework_update': True, 'bo_status': 'draft',
}


def _da_patch_ds(monkeypatch, da_ds):
    monkeypatch.setattr(document_approval_decision, '_get_ds', lambda: da_ds)


def _da_patch_update(da_conn, monkeypatch, apply_change=True):
    """替换 BO 框架更新：模拟 crud_update 落库（守卫在真实框架里，这里只验形状）。"""
    from meta.core.bo_framework import bo_framework

    def fake_execute(object_type, action, payload):
        if apply_change:
            da_conn.execute(
                'UPDATE purchase_orders SET status = ?, approval_status = ? '
                'WHERE id = ?',
                [payload.get('status'), payload.get('approval_status'),
                 payload.get('id')])
        return _da_ok_result()

    monkeypatch.setattr(bo_framework, 'execute', fake_execute)


def test_approve_moves_to_confirmed(da_conn, da_ds, monkeypatch):
    _da_insert_order(da_conn, status='submitted')
    da_conn.execute("UPDATE purchase_orders SET approval_status = 'pending'")
    _da_patch_update(da_conn, monkeypatch)

    result = generic_action.execute(
        da_ds, 'purchase_order', 'approve', {'purchase_order_id': 1},
        options=APPROVE_OPTIONS)
    assert result['success'] is True
    assert result['data']['new_status'] == 'confirmed'
    row = da_ds.query('SELECT status, approval_status FROM purchase_orders WHERE id=1')[0]
    assert row['status'] == 'confirmed'
    assert row['approval_status'] == 'approved'


def test_reject_moves_back_to_draft(da_conn, da_ds, monkeypatch):
    _da_insert_order(da_conn, status='submitted')
    da_conn.execute("UPDATE purchase_orders SET approval_status = 'pending'")
    _da_patch_update(da_conn, monkeypatch)

    result = generic_action.execute(
        da_ds, 'purchase_order', 'reject', {'id': 1}, options=REJECT_OPTIONS)
    assert result['success'] is True
    assert result['data']['new_status'] == 'draft'
    row = da_ds.query('SELECT status, approval_status FROM purchase_orders WHERE id=1')[0]
    assert row['status'] == 'draft'
    assert row['approval_status'] == 'rejected'


def test_decide_requires_id(da_conn, da_ds, monkeypatch):
    result = generic_action.execute(
        da_ds, 'purchase_order', 'approve', {}, options=APPROVE_OPTIONS)
    assert result['success'] is False
    assert 'ID' in result['message']


def test_decide_missing_record(da_conn, da_ds, monkeypatch):
    result = generic_action.execute(
        da_ds, 'purchase_order', 'approve', {'purchase_order_id': 999},
        options=APPROVE_OPTIONS)
    assert result['success'] is False
    assert result['code'] == 'NOT_FOUND'


def test_decide_rejects_non_submitted(da_conn, da_ds, monkeypatch):
    _da_insert_order(da_conn, status='draft')
    result = generic_action.execute(
        da_ds, 'purchase_order', 'approve', {'purchase_order_id': 1},
        options=APPROVE_OPTIONS)
    assert result['success'] is False
    assert result['code'] == 'INVALID_STATUS'


def test_decide_same_status_is_noop_success(da_conn, da_ds, monkeypatch):
    _da_insert_order(da_conn, status='confirmed')
    result = generic_action.execute(
        da_ds, 'purchase_order', 'approve', {'purchase_order_id': 1},
        options=APPROVE_OPTIONS)
    assert result['success'] is True
    assert result['data']['new_status'] == 'confirmed'


def test_decide_detects_effect_not_applied(da_conn, da_ds, monkeypatch):
    """框架对未知动作可能返回 success=True，必须复核落库结果。"""
    _da_insert_order(da_conn, status='submitted')
    _da_patch_update(da_conn, monkeypatch, apply_change=False)
    result = generic_action.execute(
        da_ds, 'purchase_order', 'approve', {'purchase_order_id': 1},
        options=APPROVE_OPTIONS)
    assert result['success'] is False
    assert result['code'] == 'EFFECT_NOT_APPLIED'


def test_approval_actions_declared_without_handler():
    """[G-B2] 审批决策动作在 YAML 声明为 framework_update，不再挂 Python handler。"""
    from meta.core.action_runtime_loader import load_declarations

    declarations = {item.action_ref: item for item in load_declarations()}
    approve = declarations['purchase_order.approve']
    assert approve.is_generic
    assert approve.generic_options()['framework_update'] is True
    assert approve.generic_options()['bo_status'] == 'confirmed'
    assert approve.generic_options()['require_status'] == ['submitted']
    reject = declarations['purchase_order.reject']
    assert reject.is_generic
    assert reject.generic_options()['bo_status'] == 'draft'


# ---------------- 撤回（withdraw） ----------------

def test_withdraw_moves_submitted_back_to_draft(da_conn, da_ds, monkeypatch):
    _da_insert_order(da_conn, status='submitted')
    da_conn.execute("UPDATE purchase_orders SET approval_status = 'pending'")
    _da_patch_ds(monkeypatch, da_ds)
    _da_patch_update(da_conn, monkeypatch)

    result = withdraw_approval('purchase_order', 1)

    assert result['success'] is True
    assert result['data']['new_status'] == 'draft'
    row = da_ds.query('SELECT status, approval_status FROM purchase_orders WHERE id=1')[0]
    assert row['status'] == 'draft'
    assert row['approval_status'] == 'withdrawn'


def test_withdraw_is_idempotent_on_draft(da_conn, da_ds, monkeypatch):
    """重复撤回：已在草稿 → 同值 no-op success，不再写库。"""
    _da_insert_order(da_conn, status='draft')
    _da_patch_ds(monkeypatch, da_ds)
    called = []

    from meta.core.bo_framework import bo_framework

    def fake_execute(object_type, action, payload):
        called.append(payload.get('id'))
        return _da_ok_result()

    monkeypatch.setattr(bo_framework, 'execute', fake_execute)

    result = withdraw_approval('purchase_order', 1)

    assert result['success'] is True
    assert result['data']['idempotent'] is True
    assert called == []


def test_withdraw_rejects_unregistered_object_type(da_conn, da_ds, monkeypatch):
    """未提供回退处理器的单据类型 fail-closed（任务侧据此拒绝撤回）。

    [CAP-07] transfer_order 已注册撤回；未注册类型改用 lead 验证兜底。
    """
    _da_insert_order(da_conn, status='submitted')
    _da_patch_ds(monkeypatch, da_ds)

    result = withdraw_approval('lead', 1)

    assert result['success'] is False
    assert result['code'] == 'WITHDRAW_NOT_SUPPORTED'


def test_withdraw_rejects_non_submitted_status(da_conn, da_ds, monkeypatch):
    _da_insert_order(da_conn, status='confirmed')
    _da_patch_ds(monkeypatch, da_ds)

    result = withdraw_approval('purchase_order', 1)

    assert result['success'] is False
    assert result['code'] == 'INVALID_STATUS'


# ===========================================================================
# ② 审批投影纪律（来源：test_approval_status_projection.py）
# ===========================================================================

_ASP_PROJECT_ROOT = Path(__file__).resolve().parents[3]

#: 审批引擎模块（判定链路），白名单外的新增模块需在此显式登记
_ASP_ENGINE_MODULES = (
    'meta/core/approval_meta_loader.py',
    'meta/core/decision_effect.py',
    'meta/services/approval_task_service.py',
    'meta/services/document_approval_service.py',
)

_ASP_FORBIDDEN_NAME = 'approval_status'


def _asp_code_names(path: Path):
    with path.open('rb') as handle:
        for token in tokenize.tokenize(handle.readline):
            if token.type in (tokenize.COMMENT, tokenize.STRING):
                continue
            yield token


@pytest.mark.parametrize('module', _ASP_ENGINE_MODULES)
def test_approval_engine_does_not_read_approval_status(module):
    path = _ASP_PROJECT_ROOT / module
    assert path.exists(), f'审批引擎模块不存在: {module}'

    offenders = [
        token.start[0] for token in _asp_code_names(path)
        if token.type == tokenize.NAME and token.string == _ASP_FORBIDDEN_NAME
    ]
    assert not offenders, (
        f'{module} 在可执行代码中读取了 {_ASP_FORBIDDEN_NAME}（行 {offenders}）；'
        '审批判定必须走 tasks / approval_policies，不得依赖单据侧投影列'
    )


# ===========================================================================
# ③ 审批策略配置服务（来源：test_approval_policy_admin.py）
# ===========================================================================

_POLICY_ADMIN_SCHEMA = """
CREATE TABLE purchase_orders (
    id INTEGER PRIMARY KEY, order_no TEXT, org_id INTEGER, document_type_id INTEGER,
    status TEXT, approval_status TEXT, gross_amount REAL, net_amount REAL
);
CREATE TABLE approval_policies (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT,
    scope_bo TEXT, trigger_action TEXT, task_type TEXT, priority INTEGER, status TEXT,
    description TEXT, effective_from TEXT, effective_to TEXT,
    version INTEGER, created_by TEXT, updated_by TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE approval_policy_conditions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, policy_id INTEGER, group_no INTEGER,
    logic TEXT, field_id TEXT, operator TEXT, value_number REAL,
    value_text TEXT, value_json TEXT, created_by TEXT, updated_by TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE approval_policy_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT, policy_id INTEGER, step_no INTEGER,
    stage_no INTEGER, approver_type TEXT, approver_ref TEXT,
    min_amount REAL, max_amount REAL,
    approve_mode TEXT, action_type TEXT, routing_json TEXT,
    sla_hours INTEGER, created_by TEXT, updated_by TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, domain TEXT,
    value_type TEXT, target_bo TEXT, default_value TEXT, description TEXT,
    status TEXT
);
CREATE TABLE control_parameter_values (
    id INTEGER PRIMARY KEY, control_parameter_id INTEGER, org_id INTEGER,
    document_type_id INTEGER, line_type_id INTEGER, item_group_id INTEGER,
    specificity_rank INTEGER, value TEXT, status TEXT, description TEXT
);
INSERT INTO control_parameter_defs
    (id, code, name, domain, value_type, target_bo, default_value, status)
VALUES (1, 'approval_enabled', '启用审批', 'procurement', 'bool',
        'purchase_order', 'true', 'active');
INSERT INTO purchase_orders (id, order_no, org_id, document_type_id, status,
                             gross_amount, net_amount)
VALUES (1, 'PO-001', 1, 1, 'draft', 12000.0, 12000.0);
"""


class _PolicyAdminMemDS:
    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or []))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, list(params or []))

    def begin_transaction(self):
        pass

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()


@pytest.fixture
def apa_ds():
    conn = sqlite3.connect(':memory:')
    conn.executescript(_POLICY_ADMIN_SCHEMA)
    yield _PolicyAdminMemDS(conn)
    conn.close()


def _apa_payload(**overrides):
    data = {
        'code': 'po_amount_approval',
        'name': '采购订单金额审批',
        'scope_bo': 'purchase_order',
        'trigger_action': 'submit',
        'priority': 100,
        'status': 'active',
        'conditions': [{'field_id': 'gross_amount', 'operator': 'ge', 'value': 5000}],
        'steps': [{'step_no': 1, 'approver_type': 'role',
                   'approver_ref': 'purchasing_manager', 'approve_mode': 'any'}],
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------------------
# CRUD / 版本
# ---------------------------------------------------------------------------
def test_create_policy_sets_version_one_and_children(apa_ds):
    saved = policy_admin_service.save_policy(apa_ds, _apa_payload(), actor='tester')

    assert saved['version'] == 1
    assert saved['code'] == 'po_amount_approval'
    assert len(saved['conditions']) == 1
    assert saved['conditions'][0]['field_id'] == 'gross_amount'
    assert saved['conditions'][0]['value_number'] == 5000.0
    assert len(saved['steps']) == 1
    assert saved['created_by'] == 'tester'


def test_update_policy_increments_version_and_replaces_children(apa_ds):
    created = policy_admin_service.save_policy(apa_ds, _apa_payload())

    updated = policy_admin_service.save_policy(
        apa_ds,
        {'priority': 200,
         'conditions': [{'field_id': 'net_amount', 'operator': 'gt', 'value': 8000}],
         'steps': [
             {'step_no': 1, 'approver_ref': 'purchasing_manager'},
             {'step_no': 2, 'approver_ref': 'finance_director'},
         ]},
        policy_id=created['id'], actor='tester')

    assert updated['version'] == 2
    assert updated['priority'] == 200
    assert [row['field_id'] for row in updated['conditions']] == ['net_amount']
    assert [row['step_no'] for row in updated['steps']] == [1, 2]


def test_duplicate_code_rejected(apa_ds):
    policy_admin_service.save_policy(apa_ds, _apa_payload())
    with pytest.raises(ValueError):
        policy_admin_service.save_policy(apa_ds, _apa_payload(name='另一条'))


def test_update_keeps_own_code(apa_ds):
    created = policy_admin_service.save_policy(apa_ds, _apa_payload())
    saved = policy_admin_service.save_policy(apa_ds, {'name': '改名'},
                                            policy_id=created['id'])
    assert saved['version'] == 2
    assert saved['code'] == 'po_amount_approval'


def test_list_policies_returns_summary(apa_ds):
    policy_admin_service.save_policy(apa_ds, _apa_payload())
    page = policy_admin_service.list_policies(apa_ds)
    assert page['total'] == 1
    item = page['items'][0]
    assert item['condition_count'] == 1
    assert item['step_count'] == 1
    assert 'gross_amount' in item['condition_summary']


# ---------------------------------------------------------------------------
# 校验（fail-closed）
# ---------------------------------------------------------------------------
def test_non_approvable_scope_rejected(apa_ds):
    with pytest.raises(ValueError):
        policy_admin_service.save_policy(apa_ds, _apa_payload(scope_bo='sales_order'))


def test_invalid_operator_rejected(apa_ds):
    with pytest.raises(ValueError):
        policy_admin_service.save_policy(apa_ds, _apa_payload(
            conditions=[{'field_id': 'gross_amount', 'operator': 'no_such_op'}]))


def test_or_logic_rejected(apa_ds):
    with pytest.raises(ValueError):
        policy_admin_service.save_policy(apa_ds, _apa_payload(
            conditions=[{'field_id': 'gross_amount', 'operator': 'eq',
                         'value': 1, 'logic': 'or'}]))


def test_duplicate_step_no_rejected(apa_ds):
    with pytest.raises(ValueError):
        policy_admin_service.save_policy(apa_ds, _apa_payload(steps=[
            {'step_no': 1, 'approver_ref': 'a'},
            {'step_no': 1, 'approver_ref': 'b'},
        ]))


def test_step_requires_approver_ref(apa_ds):
    with pytest.raises(ValueError):
        policy_admin_service.save_policy(apa_ds, _apa_payload(steps=[{'step_no': 1}]))


def test_missing_policy_raises_lookup(apa_ds):
    with pytest.raises(LookupError):
        policy_admin_service.save_policy(apa_ds, _apa_payload(), policy_id=999)


# ---------------------------------------------------------------------------
# 试算（薄适配 resolver）
# ---------------------------------------------------------------------------
def test_preview_matches_resolver(apa_ds):
    policy_admin_service.save_policy(apa_ds, _apa_payload())

    preview = policy_admin_service.preview(apa_ds, 'purchase_order', 1)
    expected = DocumentApprovalResolver(apa_ds).resolve('purchase_order', 1)

    assert preview['required'] is True
    assert preview['policy_code'] == expected['policy_code']
    assert preview['amount'] == expected['amount'] == 12000.0
    assert (preview['snapshot']['conditions_explain']
            == expected['snapshot']['conditions_explain'])
    assert ([s['step_no'] for s in preview['steps']]
            == [s['step_no'] for s in expected['steps']])
    assert preview['snapshot']['policy_version'] == 1


def test_preview_no_policy_returns_not_required(apa_ds):
    result = policy_admin_service.preview(apa_ds, 'purchase_order', 1)
    assert result['required'] is False
    assert result['reason'] == 'no_policy'


def test_preview_unknown_object_rejected(apa_ds):
    with pytest.raises(ValueError):
        policy_admin_service.preview(apa_ds, 'sales_order', 1)


# ---------------------------------------------------------------------------
# 路由 fail-closed（未登录不触库）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize('method,path', [
    ('get', '/api/v1/approval-policies'),
    ('get', '/api/v1/approval-policies/options'),
    ('get', '/api/v1/approval-policies/preview?object_type=purchase_order&record_id=1'),
    ('get', '/api/v1/approval-policies/1'),
    ('post', '/api/v1/approval-policies'),
    ('put', '/api/v1/approval-policies/1'),
])
def test_routes_require_login(method, path):
    app = Flask(__name__)
    app.register_blueprint(approval_policy_bp)
    response = getattr(app.test_client(), method)(path)
    assert response.status_code == 401