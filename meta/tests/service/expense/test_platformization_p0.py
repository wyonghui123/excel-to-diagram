# -*- coding: utf-8 -*-
"""平台化 P0（PF-01 ~ PF-07）服务测试。

覆盖：
  · PF-01 YAML 状态流转 / 乐观锁 / 顶层 transitions 与 rules 一致；
  · PF-02 审批人路由与任务门面；
  · PF-03 平台取号 / 兜底编号；
  · PF-04 action handler 公共封装；
  · PF-05 领域公共数据访问辅助；
  · PF-06 错误码单源映射；
  · PF-07 SoD 通用职责分离。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.action_handler import resolve_int_param, run_handler
from meta.core.declaration_loader import load_declaration
from meta.core.domain_error import DomainError
from meta.core.domain_repo import get_param, round_money, table_exists
from meta.core.error_mapping import http_status_for, register_error_codes
from meta.services import approval_workflow_service as approval_flow
from meta.services import document_number_service as number_service
from meta.services import expense_advance_service as adv
from meta.services import expense_service as svc
from meta.services import expense_state, sod_service
from meta.services.expense_common import (
    TABLE_CLAIM,
    ExpenseError,
    fetch_one,
)
from meta.tests.shared.expense_test_env import (
    build_env,
    category,
    seed_employee,
    set_manager,
)

ACTOR_EMP = {'user_id': 1, 'employee_id': 21}


@pytest.fixture()
def env(tmp_path):
    adapter, _db_path = build_env(tmp_path)
    yield adapter
    adapter.disconnect()


def _claim(ds):
    cat = category(ds, 'PER_DIEM')
    return svc.create_claim(ds, {
        'requester_employee_id': 21, 'org_id': 9, 'currency_id': 1,
        'title': '平台化测试',
    }, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '差旅补贴', 'original_amount': 100,
        'funding_source': 'employee_personal',
    }], actor=ACTOR_EMP)


# ── PF-01 状态流转 ────────────────────────────────────────────────────────
def test_pf01_state_transition_uses_yaml_and_optimistic_lock(env):
    ds = env
    claim = _claim(ds)
    assert claim['status'] == 'draft'

    updated = expense_state.transition(
        ds, 'expense_claim', TABLE_CLAIM, claim, 'submitted')
    assert updated['status'] == 'submitted'
    assert int(updated['version']) == int(claim['version']) + 1

    # YAML 未声明的迁移边 → fail-closed，映射费控历史错误码
    with pytest.raises(ExpenseError) as exc:
        expense_state.transition(
            ds, 'expense_claim', TABLE_CLAIM, updated, 'closed')
    assert exc.value.code == 'expense_invalid_status_transition'
    assert exc.value.http_status == 409

    # 旧版本号 → 乐观锁冲突
    with pytest.raises(ExpenseError) as exc2:
        expense_state.transition(
            ds, 'expense_claim', TABLE_CLAIM, claim, 'pending_approval')
    assert exc2.value.code == 'expense_concurrent_modification'
    assert exc2.value.http_status == 409


def test_pf01_top_level_transitions_are_subset_of_rules():
    objects = [
        'expense_claim', 'expense_request', 'expense_advance',
        'expense_advance_application', 'expense_corporate_card',
        'expense_card_transaction', 'expense_budget',
        'expense_document_verification', 'expense_policy', 'expense_payment',
    ]
    checked = 0
    for object_type in objects:
        raw = load_declaration(object_type) or {}
        top = raw.get('transitions') or []
        rule_pairs = set()
        for rule in raw.get('rules') or []:
            if str(rule.get('type') or rule.get('rule_type') or '').lower() \
                    != 'state_transition':
                continue
            to_state = str(rule.get('to_state') or '')
            for from_state in rule.get('from_states') or []:
                rule_pairs.add((str(from_state), to_state))
        # [EX-01 2026-12-18] 费控对象 transitions 为唯一迁移声明，不再双写 rules
        if object_type.startswith('expense_') and top:
            assert not rule_pairs, (
                '%s 已声明 transitions 仍保留 rules[type=state_transition]' % object_type)
            checked += 1
            continue
        for item in top:
            if not isinstance(item, dict):
                continue
            target = item.get('to')
            froms = item.get('from') or []
            if isinstance(froms, str):
                froms = [froms]
            for source in froms:
                pair = (str(source), str(target))
                assert pair in rule_pairs, (
                    '%s 顶层 transitions 的 %s 未在 rules[type=state_transition] 声明'
                    % (object_type, pair))
                checked += 1
    assert checked > 0


# ── PF-02 审批路由 / 任务门面 ──────────────────────────────────────────────
def test_pf02_approval_routing_uses_platform_service(env):
    ds = env
    seed_employee(ds, employee_id=22, name='经理', user_id=2, party_id=102)
    set_manager(ds, employee_id=21, manager_employee_id=22)
    assert approval_flow.resolve_employee_manager(ds, 21) == '22'
    assert approval_flow.resolve_approver(ds, 21) == '22'
    assert approval_flow.resolve_approver(
        ds, 21, routing_type='specified', explicit_approver=99) == '99'
    assert approval_flow.resolve_approver(ds, None) is None
    assert approval_flow.resolve_employee_manager(ds, 22) is None


# ── PF-03 取号统一 ────────────────────────────────────────────────────────
def test_pf03_numbering_uses_platform_service(env):
    ds = env
    fallback = number_service.fallback_number(ds, 'expense_claims', 'EXP')
    assert fallback.startswith('EXP-')
    claim = _claim(ds)
    assert claim['claim_no'].startswith('EXP-')
    request = adv.create_request(ds, {
        'requester_employee_id': 21, 'org_id': 9, 'title': '出差申请',
        'destination': '北京', 'start_date': '2026-12-01',
        'end_date': '2026-12-03', 'estimated_amount': 500,
    }, actor=ACTOR_EMP)
    assert request['request_no'].startswith('REQ-')


# ── PF-04 action handler 公共封装 ─────────────────────────────────────────
def test_pf04_action_handler_contract(monkeypatch):
    import contextlib

    class FakeDS:
        in_transaction = False

        @contextlib.contextmanager
        def transaction(self):
            yield

    monkeypatch.setattr('meta.core.action_handler.resolve_action_ds',
                        lambda: FakeDS())
    ok = run_handler(lambda ds, p, c: {'echo': p['x']}, {'x': 1}, {})
    assert ok['success'] is True and ok['data'] == {'echo': 1}

    def _boom(ds, p, c):
        raise ExpenseError('expense_claim_not_found', '不存在', 404)

    failed = run_handler(_boom, {}, {})
    assert failed['success'] is False
    assert failed['error']['code'] == 'expense_claim_not_found'

    assert resolve_int_param({'id': '7'}, None, ('id',), 'id') == 7
    with pytest.raises(DomainError) as exc:
        resolve_int_param({}, None, ('id',), 'id')
    assert exc.value.code == 'INVALID_ARGUMENT'


# ── PF-05 领域基础封装 ────────────────────────────────────────────────────
def test_pf05_domain_repo_helpers(env):
    ds = env
    assert round_money(2.345, 2) == 2.35
    assert table_exists(ds, 'expense_claims') is True
    claim = _claim(ds)
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_CLAIM,
                    (claim['id'],), TABLE_CLAIM)
    assert row and row['id'] == claim['id']
    assert get_param(ds, 'expense_duplicate_window_days', None) is not None


# ── PF-06 错误码单源映射 ──────────────────────────────────────────────────
def test_pf06_error_mapping_single_source():
    assert http_status_for('expense_claim_not_found', default=422) == 404
    assert http_status_for('expense_sod_violation', default=422) == 403
    assert ExpenseError('expense_claim_not_found', 'x').http_status == 404
    assert ExpenseError('unregistered_expense_code', 'x').http_status == 422
    assert DomainError('unregistered_platform_code', 'x').http_status == 500
    register_error_codes({'platform_test_418': 418})
    assert DomainError('platform_test_418', 'x').http_status == 418


# ── PF-07 SoD 通用检查 ────────────────────────────────────────────────────
def test_pf07_sod_service(env):
    ds = env
    with pytest.raises(ExpenseError) as exc:
        sod_service.assert_separated(
            ds, subject_employee_id=21,
            actor={'user_id': 1, 'employee_id': 21},
            error_cls=ExpenseError)
    assert exc.value.code == 'expense_sod_violation'
    assert exc.value.http_status == 403

    sod_service.assert_separated(
        ds, subject_employee_id=21,
        actor={'user_id': 2, 'employee_id': 22},
        error_cls=ExpenseError)

    ds.execute(
        "UPDATE control_parameter_defs SET default_value = '0' "
        "WHERE code = 'expense_sod_enforce'")
    ds.commit()
    try:
        sod_service.assert_separated(
            ds, subject_employee_id=21,
            actor={'user_id': 1, 'employee_id': 21},
            enforce_param='expense_sod_enforce',
            error_cls=ExpenseError)
    finally:
        ds.execute(
            "UPDATE control_parameter_defs SET default_value = '1' "
            "WHERE code = 'expense_sod_enforce'")
        ds.commit()


# --- P2 PG 兼容（批 59）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
