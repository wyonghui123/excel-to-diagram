# -*- coding: utf-8 -*-
"""财务费控 P0 服务层测试（政策 / 报销 / 合规 / 付款）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §5 / §6 / §12
覆盖 AC: 5 金额归一/冲突、6 汇总派生、7 政策快照冻结、8 重复报销、
        9 发现严重度与审计短路、10 状态机与零应付、11 AI 只读建议、
        14 分摊默认生成、15 多币种汇率与缺汇率策略、16/17 付款拆分与回执。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services import expense_compliance_service as comp
from meta.services import expense_payment_service as pay
from meta.services import expense_policy_service as pol
from meta.services import expense_service as svc
from meta.services.expense_common import ExpenseError, fetch_all, fetch_one
from meta.tests.shared.expense_test_env import (
    build_env,
    category,
    seed_employee,
    set_manager,
)

ACTOR_EMP = {'user_id': 1, 'employee_id': 21}
ACTOR_MGR = {'user_id': 2, 'employee_id': 22}
ACTOR_AUDIT = {'user_id': 3, 'employee_id': 23}


@pytest.fixture()
def env(tmp_path):
    adapter, db_path = build_env(tmp_path)
    yield adapter
    adapter.disconnect()


@pytest.fixture()
def actors(env):
    seed_employee(env, employee_id=22, name='经理', user_id=2, party_id=102)
    seed_employee(env, employee_id=23, name='审计员', user_id=3, party_id=103)
    return env


def _standard_policy(ds, *, audit_required=False, threshold=None, rules=None):
    policy = pol.create_policy(ds, {
        'code': 'P_STD', 'name': '标准费用政策', 'scope_type': 'global',
        'effective_from': '2026-01-01', 'effective_to': '2030-12-31',
        'is_audit_required': audit_required,
        'receipt_threshold_amount': threshold,
    }, actor=ACTOR_EMP, rules=rules)
    ds.commit()
    return pol.activate_policy(ds, policy['id'], actor=ACTOR_EMP)


def _create_simple_claim(ds, lines=None, **header):
    data = {
        'requester_employee_id': 21, 'org_id': 9, 'currency_id': 1,
        'title': '报销测试',
    }
    data.update(header)
    if lines is None:
        per_diem = category(ds, 'PER_DIEM')
        lines = [{
            'expense_category_id': per_diem['id'], 'expense_date': '2026-12-10',
            'description': '差旅补贴', 'original_amount': 300,
            'funding_source': 'employee_personal',
        }]
    claim = svc.create_claim(ds, data, lines=lines, actor=ACTOR_EMP)
    ds.commit()
    return claim


# ── T3 费用政策 ───────────────────────────────────────────────────────────
def test_category_crud_cycle_and_in_use_guard(env):
    created = pol.create_category(env, {
        'code': 'TRAVEL_RAIL', 'name': '火车票', 'category_group': 'transport',
        'is_receipt_required': True,
    }, actor=ACTOR_EMP)
    env.commit()
    assert created['code'] == 'TRAVEL_RAIL'
    assert created['receipt_required'] == 1

    updated = pol.update_category(env, created['id'], {'name': '铁路客票'},
                                  actor=ACTOR_EMP)
    env.commit()
    assert updated['name'] == '铁路客票'

    child = pol.create_category(env, {
        'code': 'TRAVEL_RAIL_SUB', 'name': '高铁', 'category_group': 'transport',
        'parent_id': created['id'],
    }, actor=ACTOR_EMP)
    env.commit()
    with pytest.raises(ExpenseError) as exc:
        pol.update_category(env, created['id'], {'parent_id': child['id']})
    assert exc.value.code == 'expense_validation_error'

    # 被政策规则引用时禁止删除（逻辑停用）
    _standard_policy(env, rules=[{
        'rule_code': 'R_CAT', 'rule_type': 'receipt_required',
        'expense_category_id': created['id'], 'severity': 'block',
    }])
    with pytest.raises(ExpenseError) as exc:
        pol.delete_category(env, created['id'], actor=ACTOR_EMP)
    assert exc.value.code == 'expense_category_in_use'

    # 删除子级后可停用
    pol.create_category(env, {'code': 'TEMP_CAT', 'name': '临时类别'}, actor=ACTOR_EMP)
    env.commit()
    temp = pol.list_categories(env, keyword='TEMP_CAT')[0]
    result = pol.delete_category(env, temp['id'], actor=ACTOR_EMP)
    env.commit()
    assert result['status'] == 'inactive'


def test_policy_lifecycle_and_scope_matching(env):
    global_policy = _standard_policy(env)
    assert global_policy['status'] == 'active'

    org_policy = pol.create_policy(env, {
        'code': 'P_ORG', 'name': '组织政策', 'scope_type': 'org', 'scope_id': 9,
        'effective_from': '2026-01-01',
    }, actor=ACTOR_EMP)
    env.commit()
    pol.activate_policy(env, org_policy['id'], actor=ACTOR_EMP)
    env.commit()

    retired = pol.retire_policy(env, org_policy['id'], actor=ACTOR_EMP)
    env.commit()
    assert retired['status'] == 'retired'

    # 生效中不可随意改范围；已停用不可修改
    with pytest.raises(ExpenseError) as exc:
        pol.update_policy(env, global_policy['id'], {'scope_type': 'org', 'scope_id': 9})
    assert exc.value.code == 'expense_policy_invalid_state'
    with pytest.raises(ExpenseError) as exc:
        pol.update_policy(env, retired['id'], {'name': '改名'})
    assert exc.value.code == 'expense_policy_invalid_state'

    # 草稿政策带规则不可删除；删规则后可停用
    draft = pol.create_policy(env, {
        'code': 'P_DRAFT', 'name': '草稿政策', 'effective_from': '2026-01-01',
    }, actor=ACTOR_EMP)
    env.commit()
    rule = pol.create_rule(env, draft['id'], {
        'rule_code': 'R1', 'rule_type': 'limit_per_item', 'limit_amount': 100,
        'severity': 'warn',
    }, actor=ACTOR_EMP)
    env.commit()
    with pytest.raises(ExpenseError) as exc:
        pol.delete_policy(env, draft['id'], actor=ACTOR_EMP)
    assert exc.value.code == 'expense_policy_in_use'
    pol.delete_rule(env, rule['id'], actor=ACTOR_EMP)
    env.commit()
    deleted = pol.delete_policy(env, draft['id'], actor=ACTOR_EMP)
    assert deleted['status'] == 'retired'

    # 生效期过滤：未来生效政策不命中
    future = pol.create_policy(env, {
        'code': 'P_FUTURE', 'name': '未来政策', 'effective_from': '2099-01-01',
    }, actor=ACTOR_EMP)
    env.commit()
    pol.activate_policy(env, future['id'], actor=ACTOR_EMP)
    env.commit()
    matched = pol.match_policies(env, employee_id=21, org_id=9, as_of='2026-12-18')
    codes = [item['code'] for item in matched]
    assert 'P_STD' in codes
    assert 'P_FUTURE' not in codes


def test_policy_snapshot_freezes_rules_after_submit(env):
    cat = category(env, 'TRAVEL_TRANSPORT')
    policy = _standard_policy(env, rules=[{
        'rule_code': 'R_LIMIT', 'rule_type': 'limit_per_item',
        'expense_category_id': cat['id'], 'limit_amount': 1000, 'severity': 'warn',
    }])
    env.execute("INSERT INTO attachments (id, file_name) VALUES (2, 'r.pdf')")
    env.commit()
    claim = _create_simple_claim(env)
    line = claim['lines'][0]
    svc.bind_receipt(env, claim['id'], line['id'], 1, actor=ACTOR_EMP)
    env.commit()
    submitted = svc.submit_claim(env, claim['id'], actor=ACTOR_EMP)
    env.commit()
    snapshot = submitted['policy_snapshot']
    assert snapshot and 'R_LIMIT' in snapshot
    frozen_limit = next(r for r in svc.parse_json(snapshot)['rules']
                        if r['rule_code'] == 'R_LIMIT')['limit_amount']
    assert float(frozen_limit) == 1000.0

    # 改政策规则：历史单据快照不变
    rule_id = next(r['id'] for r in pol.list_rules(env, policy['id'])
                   if r['rule_code'] == 'R_LIMIT')
    pol.update_rule(env, rule_id, {'limit_amount': 50, 'severity': 'block'}, actor=ACTOR_EMP)
    env.commit()
    claim_after = svc.get_claim(env, claim['id'])
    assert claim_after['policy_snapshot'] == submitted['policy_snapshot']
    # 重检仍按冻结快照（不因政策改 block 而阻断）
    rechecked = svc.recheck_claim(env, claim['id'], actor=ACTOR_EMP)
    env.commit()
    assert rechecked['compliance']['blocked'] is False

    # 新单据命中新规则（block）
    claim2 = _create_simple_claim(env, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-11',
        'description': '超限机票', 'original_amount': 500,
        'funding_source': 'employee_personal',
        'receipt_attachment_id': 1,
    }])
    # 需要生效链接，否则票据缺失也会 block；这里改用 PER_DIEM 以外路径前先绑票据
    svc.bind_receipt(env, claim2['id'], claim2['lines'][0]['id'], 1, actor=ACTOR_EMP)
    env.commit()
    with pytest.raises(ExpenseError) as exc:
        svc.submit_claim(env, claim2['id'], actor=ACTOR_EMP)
    assert exc.value.code == 'expense_policy_blocked'


# ── T4 报销单与金额 ───────────────────────────────────────────────────────
def test_claim_amount_normalization_and_conflict(env):
    cat = category(env, 'MILEAGE')
    claim = svc.create_claim(env, {
        'requester_employee_id': 21, 'org_id': 9, 'currency_id': 1, 'title': '里程',
    }, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '自驾', 'quantity': 120, 'unit_rate': 2.5,
        'funding_source': 'employee_personal',
    }], actor=ACTOR_EMP)
    env.commit()
    line = claim['lines'][0]
    assert line['original_amount'] == 300.0
    assert line['claim_amount'] == 300.0
    assert line['approved_amount'] == 300.0
    assert claim['total_claimed_amount'] == 300.0

    # 金额与数量单价冲突 → 拒绝
    with pytest.raises(ExpenseError) as exc:
        svc.add_claim_line(env, claim['id'], {
            'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
            'original_amount': 999, 'quantity': 100, 'unit_rate': 2.5,
            'funding_source': 'employee_personal',
        }, actor=ACTOR_EMP)
    assert exc.value.code == 'expense_line_amount_conflict'

    # funding_source 必填
    with pytest.raises(ExpenseError) as exc:
        svc.add_claim_line(env, claim['id'], {
            'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
            'original_amount': 100,
        }, actor=ACTOR_EMP)
    assert exc.value.code == 'expense_funding_source_required'

    # 粮金性质拆分与个人消费不计报销
    claim = svc.add_claim_line(env, claim['id'], {
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '公司卡', 'original_amount': 150,
        'funding_source': 'corporate_card',
    }, actor=ACTOR_EMP)
    claim = svc.add_claim_line(env, claim['id'], {
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '企业直付', 'original_amount': 70,
        'funding_source': 'corporate_paid',
    }, actor=ACTOR_EMP)
    claim = svc.add_claim_line(env, claim['id'], {
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '个人消费', 'original_amount': 500,
        'funding_source': 'employee_personal', 'is_personal_expense': True,
    }, actor=ACTOR_EMP)
    assert claim['total_claimed_amount'] == 520.0
    assert claim['employee_payable_amount'] == 300.0
    assert claim['card_issuer_payable_amount'] == 150.0
    assert claim['corporate_paid_amount'] == 70.0
    assert claim['net_payable_amount'] == 300.0


def test_default_allocation_and_sum_invariant(env):
    cat = category(env, 'OFFICE')
    claim = svc.create_claim(env, {
        'requester_employee_id': 21, 'org_id': 9, 'currency_id': 1, 'title': '分摊',
    }, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '办公用品', 'original_amount': 200,
        'funding_source': 'employee_personal', 'project_id': 10,
    }], actor=ACTOR_EMP)
    env.commit()
    assert len(claim['allocations']) == 1
    allocation = claim['allocations'][0]
    assert allocation['allocation_type'] == 'project'
    assert allocation['project_id'] == 10
    assert allocation['allocated_amount'] == 200.0
    line_id = claim['lines'][0]['id']

    # 分摊合计不等于行可付金额 → 拒绝
    with pytest.raises(ExpenseError) as exc:
        svc.save_line_allocations(env, claim['id'], line_id, [
            {'allocation_type': 'project', 'project_id': 10, 'allocated_amount': 120},
            {'allocation_type': 'org', 'org_id': 9, 'allocated_amount': 50},
        ], actor=ACTOR_EMP)
    assert exc.value.code == 'expense_allocation_sum_mismatch'

    result = svc.save_line_allocations(env, claim['id'], line_id, [
        {'allocation_type': 'project', 'project_id': 10, 'allocated_amount': 120},
        {'allocation_type': 'org', 'org_id': 9, 'allocated_amount': 80},
    ], actor=ACTOR_EMP)
    assert len(result['allocations']) == 2
    assert sum(a['allocated_amount'] for a in result['allocations']) == 200.0


def test_approval_audit_return_reject_and_sod(actors):
    ds = actors
    cat = category(ds, 'PER_DIEM')
    _standard_policy(ds, audit_required=True)
    set_manager(ds, 21, 22)

    claim = _create_simple_claim(ds)
    submitted = svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    assert submitted['status'] == 'pending_approval'
    assert submitted['approval_status'] == 'pending'

    # 报销人自审 → SoD 拒绝
    with pytest.raises(ExpenseError) as exc:
        svc.approve_claim(ds, claim['id'], actor=ACTOR_EMP)
    assert exc.value.code == 'expense_sod_violation'

    # 经理审批通过 → 需审计进入 audit_pending
    approved = svc.approve_claim(ds, claim['id'], actor=ACTOR_MGR)
    ds.commit()
    assert approved['status'] == 'audit_pending'
    assert approved['approval_status'] == 'approved'

    # 退回 → returned 可编辑 → 重新提交
    returned = svc.return_claim(ds, claim['id'], reason='补充说明', actor=ACTOR_AUDIT)
    ds.commit()
    assert returned['status'] == 'returned'
    updated = svc.update_claim(ds, claim['id'], {'business_purpose': '补充出差事由'},
                               actor=ACTOR_EMP)
    ds.commit()
    assert updated['business_purpose'] == '补充出差事由'
    resubmitted = svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    assert resubmitted['status'] == 'pending_approval'
    svc.approve_claim(ds, claim['id'], actor=ACTOR_MGR)
    ds.commit()
    svc.audit_actions(ds, claim['id'], 'approve', actor=ACTOR_AUDIT)
    ds.commit()
    final = svc.get_claim(ds, claim['id'])
    assert final['status'] == 'ready_for_payment'
    assert final['audit_status'] == 'completed'

    # 另一单：拒绝路径
    claim2 = _create_simple_claim(ds)
    svc.submit_claim(ds, claim2['id'], actor=ACTOR_EMP)
    ds.commit()
    rejected = svc.reject_claim(ds, claim2['id'], reason='不符合政策', actor=ACTOR_MGR)
    ds.commit()
    assert rejected['status'] == 'rejected'
    assert rejected['approval_status'] == 'rejected'


def test_withdraw_and_zero_payable_auto_paid(env):
    cat = category(env, 'PER_DIEM')
    _standard_policy(env)
    seed_employee(env, employee_id=22, name='经理', user_id=2, party_id=102)
    set_manager(env, 21, 22)
    claim = _create_simple_claim(env)
    submitted = svc.submit_claim(env, claim['id'], actor=ACTOR_EMP)
    env.commit()
    assert submitted['status'] == 'pending_approval'
    withdrawn = svc.withdraw_claim(env, claim['id'], reason='不需要了', actor=ACTOR_EMP)
    env.commit()
    assert withdrawn['status'] == 'withdrawn'
    assert withdrawn['approval_status'] == 'withdrawn'

    # 仅企业直付：无应付 → 无审批人时提交即 paid，且无付款指令
    env.execute('UPDATE employees SET manager_employee_id = NULL WHERE id = 21')
    env.commit()
    claim3 = _create_simple_claim(env, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-12',
        'description': '企业直付', 'original_amount': 120,
        'funding_source': 'corporate_paid',
    }])
    paid = svc.submit_claim(env, claim3['id'], actor=ACTOR_EMP)
    env.commit()
    assert paid['status'] == 'paid'
    assert paid['net_payable_amount'] == 0.0
    assert paid['card_issuer_payable_amount'] == 0.0
    assert paid['payments'] == []
    # 关闭
    closed = svc.close_claim(env, claim3['id'], actor=ACTOR_EMP)
    env.commit()
    assert closed['status'] == 'closed'


# ── T5 合规与发现 ─────────────────────────────────────────────────────────
def test_receipt_required_blocks_submit_and_projects_from_links(env):
    cat = category(env, 'TRAVEL_TRANSPORT')
    _standard_policy(env)
    claim = _create_simple_claim(env, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '机票', 'original_amount': 800,
        'funding_source': 'employee_personal',
    }])
    # 仅写指针但没有 attachment_links → 仍视为缺票据
    env.execute('UPDATE expense_claim_lines SET receipt_attachment_id = 1 WHERE claim_id = ?',
                (claim['id'],))
    env.commit()
    with pytest.raises(ExpenseError) as exc:
        svc.submit_claim(env, claim['id'], actor=ACTOR_EMP)
    assert exc.value.code == 'expense_policy_blocked'
    blocking = exc.value.data['findings']
    assert blocking and blocking[0]['finding_type'] == 'receipt_missing'
    assert blocking[0]['severity'] == 'block'
    # 事务回滚：仍为草稿，且未留下开放发现
    after_fail = svc.get_claim(env, claim['id'])
    assert after_fail['status'] == 'draft'
    assert fetch_all(env, 'SELECT * FROM expense_compliance_findings WHERE claim_id = ?',
                     (claim['id'],)) == []

    # 绑定票据（写 attachment_links）后提交成功并投影 attached
    bound = svc.bind_receipt(env, claim['id'], claim['lines'][0]['id'], 1, actor=ACTOR_EMP)
    env.commit()
    assert bound['lines'][0]['receipt_status'] == 'attached'
    submitted = svc.submit_claim(env, claim['id'], actor=ACTOR_EMP)
    env.commit()
    assert submitted['status'] in ('ready_for_payment', 'pending_approval', 'paid',
                                   'audit_pending')
    line = svc.get_claim(env, claim['id'])['lines'][0]
    assert line['receipt_status'] == 'attached'
    assert line['policy_status'] == 'compliant'


def test_policy_limit_warn_allows_submit_and_marks_line(env):
    cat = category(env, 'OFFICE')
    _standard_policy(env, rules=[{
        'rule_code': 'R_LIMIT', 'rule_type': 'limit_per_item',
        'expense_category_id': cat['id'], 'limit_amount': 500, 'severity': 'warn',
    }])
    claim = _create_simple_claim(env, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '办公桌', 'original_amount': 800,
        'funding_source': 'employee_personal',
        'receipt_attachment_id': 1,
    }])
    svc.bind_receipt(env, claim['id'], claim['lines'][0]['id'], 1, actor=ACTOR_EMP)
    env.commit()
    submitted = svc.submit_claim(env, claim['id'], actor=ACTOR_EMP)
    env.commit()
    assert submitted['status'] == 'ready_for_payment'
    findings = [f for f in submitted['findings'] if f['finding_type'] == 'policy_limit']
    assert len(findings) == 1
    assert findings[0]['severity'] == 'warn'
    assert findings[0]['status'] == 'open'
    assert findings[0]['suggested_amount'] == 300.0
    line = svc.get_claim(env, claim['id'])['lines'][0]
    assert line['policy_status'] == 'warning'

    # 人工豁免 warn 级发现
    resolved = comp.resolve_finding(env, findings[0]['id'], 'waive', reason='特批',
                                    actor=ACTOR_MGR)
    env.commit()
    assert resolved['status'] == 'waived'
    line = svc.get_claim(env, claim['id'])['lines'][0]
    assert line['policy_status'] == 'waived'

    # 重检：不再命中则自动 resolved（豁免保留）
    svc.recheck_claim(env, claim['id'], actor=ACTOR_AUDIT)
    env.commit()
    still = comp.get_finding(env, findings[0]['id'])
    assert still['status'] == 'waived'


def test_duplicate_claim_detection(actors):
    ds = actors
    cat = category(ds, 'PER_DIEM')
    _standard_policy(ds)
    first = _create_simple_claim(ds, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-11-11',
        'description': '同一餐费', 'merchant_name': '某餐厅',
        'original_amount': 260, 'funding_source': 'employee_personal',
    }])
    svc.submit_claim(ds, first['id'], actor=ACTOR_EMP)
    ds.commit()

    second = _create_simple_claim(ds, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-11-11',
        'description': '同一餐费重复', 'merchant_name': '某餐厅',
        'original_amount': 260, 'funding_source': 'employee_personal',
    }])
    submitted = svc.submit_claim(ds, second['id'], actor=ACTOR_EMP)
    ds.commit()
    dup = [f for f in submitted['findings']
           if f['finding_type'] == 'duplicate_suspected']
    assert len(dup) == 1
    assert dup[0]['severity'] == 'audit'
    assert dup[0]['source'] == 'rule'


def test_fx_conversion_and_missing_rate_block(actors):
    ds = actors
    cat = category(ds, 'PER_DIEM')
    _standard_policy(ds)
    claim = _create_simple_claim(ds, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '海外餐补', 'original_amount': 100,
        'original_currency_id': 2, 'funding_source': 'employee_personal',
    }])
    line = claim['lines'][0]
    assert line['exchange_rate'] == 0.0
    assert line['claim_amount'] == 0.0

    with pytest.raises(ExpenseError) as exc:
        svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    assert exc.value.code == 'expense_policy_blocked'
    assert any(f['finding_type'] == 'fx_missing'
               for f in exc.value.data['findings'])

    # 播种有效汇率后提交成功并折算
    ds.execute("INSERT INTO currency_rates (currency_id, to_currency_id, rate, "
               "valid_from, rate_type) VALUES (2, 1, 7.2, '2026-12-01', 'spot')")
    ds.commit()
    submitted = svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    assert submitted['status'] == 'ready_for_payment'
    line = svc.get_claim(ds, claim['id'])['lines'][0]
    assert line['exchange_rate'] == 7.2
    assert line['claim_amount'] == 720.0
    assert submitted['total_claimed_amount'] == 720.0


def test_ai_review_read_only_and_block_waive_rejected(actors):
    ds = actors
    cat = category(ds, 'TRAVEL_TRANSPORT')
    _standard_policy(ds, audit_required=True)
    set_manager(ds, 21, 22)
    claim = _create_simple_claim(ds, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '', 'merchant_name': '', 'original_amount': 1500,
        'funding_source': 'employee_personal',
    }])
    svc.bind_receipt(ds, claim['id'], claim['lines'][0]['id'], 1, actor=ACTOR_EMP)
    ds.commit()
    submitted = svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    assert submitted['status'] == 'pending_approval'

    reviewed = svc.ai_review_claim(ds, claim['id'], actor=ACTOR_MGR)
    ds.commit()
    assert reviewed['status'] == 'pending_approval'  # AI 不改状态
    suggestions = reviewed['ai_suggestions']
    assert suggestions and suggestions[0]['source'] == 'ai'
    assert suggestions[0]['confidence'] == 0.7

    # AI 来源发现不可由 AI 自动处理；warn 可由人工处理
    with pytest.raises(ExpenseError) as exc:
        comp.resolve_finding(ds, suggestions[0]['id'], 'resolve', reason='忽略',
                             actor='ai')
    assert exc.value.code == 'expense_finding_invalid_action'

    # block 级发现不可豁免
    cursor = ds.execute(
        'INSERT INTO expense_compliance_findings (claim_id, line_id, policy_rule_id, '
        'finding_type, finding_code, severity, message, source, status, '
        'suggested_action, tenant_id) VALUES (?, 0, 0, ?, ?, ?, ?, ?, ?, ?, 1)',
        (claim['id'], 'receipt_missing', 'manual_block', 'block', '手工阻断', 'human',
         'open', 'waive_receipt'))
    ds.commit()
    block_id = cursor.lastrowid
    with pytest.raises(ExpenseError) as exc:
        comp.resolve_finding(ds, block_id, 'waive', reason='想绕过', actor=ACTOR_MGR)
    assert exc.value.code == 'expense_finding_block_cannot_waive'


def test_audit_short_pay_adjust_and_rebalance_allocations(actors):
    ds = actors
    cat = category(ds, 'OFFICE')
    _standard_policy(ds, audit_required=True)
    claim = _create_simple_claim(ds, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '设备', 'original_amount': 1000,
        'funding_source': 'employee_personal',
    }])
    svc.bind_receipt(ds, claim['id'], claim['lines'][0]['id'], 1, actor=ACTOR_EMP)
    ds.commit()
    submitted = svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    assert submitted['status'] == 'audit_pending'
    line_id = submitted['lines'][0]['id']

    # 只允许待审计执行审计动作
    other = _create_simple_claim(ds)
    with pytest.raises(ExpenseError) as exc:
        svc.audit_actions(ds, other['id'], 'short_pay', line_id=other['lines'][0]['id'],
                          amount=10, reason='x', actor=ACTOR_AUDIT)
    assert exc.value.code == 'expense_invalid_status_transition'

    # 超出可付金额上限不合法
    with pytest.raises(ExpenseError) as exc:
        svc.audit_actions(ds, claim['id'], 'adjust_amount', line_id=line_id,
                          amount=1200, reason='调高', actor=ACTOR_AUDIT)
    assert exc.value.code == 'expense_line_invalid_approved_amount'

    # 少付 200 → approved 800，分摊重衡，汇总重算
    after = svc.audit_actions(ds, claim['id'], 'short_pay', line_id=line_id,
                              amount=200, reason='超标少付', actor=ACTOR_AUDIT)
    ds.commit()
    line = after['lines'][0]
    assert line['approved_amount'] == 800.0
    assert line['short_paid_amount'] == 200.0
    assert line['line_status'] == 'short_paid'
    assert after['total_short_paid_amount'] == 200.0
    assert after['employee_payable_amount'] == 800.0
    assert sum(a['allocated_amount'] for a in after['allocations']) == 800.0
    assert after['net_payable_amount'] == 800.0

    # 审计批准 → 按可付金额 800 生成付款
    done = svc.audit_actions(ds, claim['id'], 'approve', reason='审核通过',
                             actor=ACTOR_AUDIT)
    ds.commit()
    assert done['status'] == 'ready_for_payment'
    assert len(done['payments']) == 1
    assert done['payments'][0]['payment_amount'] == 800.0


# ── T6 付款 ───────────────────────────────────────────────────────────────
def test_payment_split_export_receipt_and_close(actors):
    ds = actors
    per_diem = category(ds, 'PER_DIEM')
    office = category(ds, 'OFFICE')
    _standard_policy(ds)
    # P1 预支表存在时：核销 50 → 员工净付 = 300 - 50
    if True:
        try:
            fetch_all_adv = ds.execute(
                'SELECT id FROM expense_advance_applications LIMIT 1').fetchall()
        except Exception:  # noqa: BLE001
            ds.execute(
                'CREATE TABLE expense_advance_applications ('
                'id INTEGER PRIMARY KEY AUTOINCREMENT, claim_id INTEGER, '
                'advance_id INTEGER, applied_amount REAL, status TEXT DEFAULT "active", '
                'tenant_id INTEGER DEFAULT 1)')
            ds.commit()
    claim = _create_simple_claim(ds, lines=[
        {'expense_category_id': per_diem['id'], 'expense_date': '2026-12-10',
         'description': '补贴', 'original_amount': 300,
         'funding_source': 'employee_personal'},
        {'expense_category_id': office['id'], 'expense_date': '2026-12-10',
         'description': '卡消费', 'original_amount': 150,
         'funding_source': 'corporate_card', 'receipt_attachment_id': 1},
    ])
    # 为 office 行绑定票据
    office_line = next(l for l in claim['lines'] if l['description'] == '卡消费')
    svc.bind_receipt(ds, claim['id'], office_line['id'], 1, actor=ACTOR_EMP)
    ds.execute(
        'INSERT INTO expense_advance_applications (claim_id, advance_id, applied_amount, '
        "currency_id, status) VALUES (?, 1, 50, 1, 'applied')", (claim['id'],))
    ds.commit()

    submitted = svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    assert submitted['status'] == 'ready_for_payment'
    assert submitted['advance_applied_amount'] == 50.0
    assert submitted['net_payable_amount'] == 250.0
    assert len(submitted['payments']) == 2
    by_payee = {p['payee_type']: p for p in submitted['payments']}
    assert by_payee['employee']['payment_amount'] == 250.0
    assert by_payee['employee']['advance_applied_amount'] == 50.0
    assert by_payee['card_issuer']['payment_amount'] == 150.0

    # 重复生成付款 → 拒绝
    with pytest.raises(ExpenseError) as exc:
        pay.generate_claim_payments(ds, claim['id'], actor=ACTOR_MGR)
    assert exc.value.code == 'expense_payment_already_exists'

    # 导出批次：stable 排序（id asc）
    exported = pay.export_payments(ds, [p['id'] for p in submitted['payments']],
                                   actor=ACTOR_MGR)
    ds.commit()
    assert exported['count'] == 2
    assert exported['batch_no'].startswith('PAYEXP-')
    assert all(p['status'] == 'exported' for p in exported['payments'])
    assert exported['total_amount'] == 400.0
    # 再次导出无待导出
    again = pay.export_payments(ds, actor=ACTOR_MGR)
    assert again['count'] == 0

    # 登记员工付款回执（幂等重复提交）
    emp_payment = by_payee['employee']
    rec = pay.record_payment_receipt(ds, emp_payment['id'],
                                     payment_reference='BANK-001',
                                     actor=ACTOR_MGR)
    ds.commit()
    assert rec['status'] == 'paid'
    assert rec['claim']['status'] == 'ready_for_payment'  # 卡应付未付
    again_rec = pay.record_payment_receipt(ds, emp_payment['id'],
                                           payment_reference='BANK-001',
                                           actor=ACTOR_MGR)
    assert again_rec['status'] == 'paid'

    # 卡应付回执（失败 → 再成功）
    card_payment = by_payee['card_issuer']
    failed = pay.record_payment_receipt(ds, card_payment['id'], status='failed',
                                        failure_reason='账户信息错误', actor=ACTOR_MGR)
    ds.commit()
    assert failed['status'] == 'failed'
    assert failed['claim']['status'] == 'ready_for_payment'
    # failed 后不可直接回执 paid（仅 exported 可）
    with pytest.raises(ExpenseError) as exc:
        pay.record_payment_receipt(ds, card_payment['id'], payment_reference='CARD-OK',
                                   actor=ACTOR_MGR)
    assert exc.value.code == 'expense_payment_invalid_state'

    # 另一单验证卡付款回执后整单 paid + close
    claim2 = _create_simple_claim(ds, lines=[{
        'expense_category_id': office['id'], 'expense_date': '2026-12-12',
        'description': '卡消费2', 'original_amount': 90,
        'funding_source': 'corporate_card',
    }])
    svc.bind_receipt(ds, claim2['id'], claim2['lines'][0]['id'], 1, actor=ACTOR_EMP)
    ds.commit()
    done2 = svc.submit_claim(ds, claim2['id'], actor=ACTOR_EMP)
    ds.commit()
    card2 = done2['payments'][0]
    pay.export_payments(ds, [card2['id']], actor=ACTOR_MGR)
    ds.commit()
    rec2 = pay.record_payment_receipt(ds, card2['id'], payment_reference='CARD-002',
                                      actor=ACTOR_MGR)
    ds.commit()
    assert rec2['claim']['status'] == 'paid'
    assert rec2['claim']['total_paid_amount'] == 90.0
    closed = svc.close_claim(ds, claim2['id'], actor=ACTOR_MGR)
    ds.commit()
    assert closed['status'] == 'closed'

    # 取消待付款
    claim3 = _create_simple_claim(ds)
    done3 = svc.submit_claim(ds, claim3['id'], actor=ACTOR_EMP)
    ds.commit()
    p3 = done3['payments'][0]
    cancelled = pay.cancel_payment(ds, p3['id'], reason='重复付款', actor=ACTOR_MGR)
    ds.commit()
    assert cancelled['status'] == 'cancelled'
    empty_export = pay.export_payments(ds, [p3['id']], actor=ACTOR_MGR)
    assert empty_export['count'] == 0


def test_reject_and_return_clear_approval_flow(actors):
    ds = actors
    _standard_policy(ds)
    set_manager(ds, 21, 22)
    claim = _create_simple_claim(ds)
    svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    returned = svc.audit_actions  # noqa: F841 - 仅确认审批回调入口存在
    res = svc.approval_decision(ds, claim['id'], decision='return',
                                comment='请补充明细', actor=ACTOR_MGR)
    ds.commit()
    assert res['status'] == 'returned'
    resubmit = svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    assert resubmit['status'] == 'pending_approval'
    rej = svc.approval_decision(ds, claim['id'], decision='reject',
                                comment='无依据', actor=ACTOR_MGR)
    ds.commit()
    assert rej['status'] == 'rejected'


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
