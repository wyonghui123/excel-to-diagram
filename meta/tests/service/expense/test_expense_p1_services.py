# -*- coding: utf-8 -*-
"""财务费控 P1 服务层测试（T9-T15：申请/预支/卡/预算/票据查验/AI 审核/自动化/团队视图）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §4.4-4.15 / §5.3-5.6 / §6.4 / §6.7 / §6.11-6.13
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services import expense_advance_service as adv
from meta.services import expense_ai_review_service as ai
from meta.services import expense_budget_service as budget
from meta.services import expense_card_service as card
from meta.services import expense_compliance_service as comp
from meta.services import expense_document_service as doc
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
def actors(tmp_path):
    adapter, _db_path = build_env(tmp_path)
    seed_employee(adapter, employee_id=22, name='经理', user_id=2, party_id=102)
    seed_employee(adapter, employee_id=23, name='审计员', user_id=3, party_id=103)
    yield adapter
    adapter.disconnect()


def _policy(ds, *, code='P_STD', rules=None, audit_required=False):
    policy = pol.create_policy(ds, {
        'code': code, 'name': '标准费用政策', 'scope_type': 'global',
        'effective_from': '2026-01-01', 'effective_to': '2030-12-31',
        'is_audit_required': audit_required,
    }, actor=ACTOR_EMP, rules=rules or [])
    ds.commit()
    active = pol.activate_policy(ds, policy['id'], actor=ACTOR_EMP)
    ds.commit()
    return active


def _claim(ds, amount=300, category_code='PER_DIEM', **header):
    cat = category(ds, category_code)
    data = {'requester_employee_id': 21, 'org_id': 9, 'currency_id': 1,
            'title': '报销测试'}
    data.update(header)
    claim = svc.create_claim(ds, data, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '差旅', 'original_amount': amount,
        'funding_source': 'employee_personal',
    }], actor=ACTOR_EMP)
    ds.commit()
    return claim


def _set_param(ds, code, value):
    ds.execute('UPDATE control_parameter_defs SET default_value = ? WHERE code = ?',
               (str(value), code))
    ds.commit()


# ── T9 事前申请 / 现金预支 / 预支核销 ──────────────────────────────────────
def test_request_lifecycle_and_claim_request_gate(actors):
    ds = actors
    _policy(ds, rules=[{
        'rule_code': 'R_REQ', 'rule_type': 'require_request', 'severity': 'block'}])
    # 无申请提交报销 → 阻断
    claim = _claim(ds, amount=200)
    with pytest.raises(ExpenseError) as exc:
        svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    assert exc.value.code == 'expense_policy_blocked'

    # 创建并提交事前申请（员工 21 无经理 → 直接批准）
    request = adv.create_request(ds, {
        'requester_employee_id': 21, 'org_id': 9, 'title': '北京出差',
        'destination': '北京', 'start_date': '2026-12-01',
        'end_date': '2026-12-20', 'estimated_amount': 500,
        'currency_id': 1,
    }, actor=ACTOR_EMP)
    ds.commit()
    assert request['status'] == 'draft'
    assert request['request_no'].startswith('REQ-')
    submitted = adv.submit_request(ds, request['id'], actor=ACTOR_EMP)
    ds.commit()
    assert submitted['status'] == 'approved'
    assert submitted['approved_at']

    # 关联已批准申请 → 通过
    svc.update_claim(ds, claim['id'], {'request_id': request['id']}, actor=ACTOR_EMP)
    ds.commit()
    done = svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    assert done['status'] in ('approved', 'ready_for_payment')
    findings = fetch_all(
        ds, 'SELECT * FROM expense_compliance_findings WHERE claim_id = ?',
        (claim['id'],), 'expense_compliance_findings')
    assert not any(f['finding_code'] == 'require_request' for f in findings)

    # 日期超出申请行程 → time_conflict 发现（audit 级不阻断）
    claim2 = _claim(ds, amount=120,
                    request_id=request['id'])
    ds.execute("UPDATE expense_claim_lines SET expense_date = '2026-11-25' "
               'WHERE claim_id = ?', (claim2['id'],))
    ds.commit()
    svc.submit_claim(ds, claim2['id'], actor=ACTOR_EMP)
    ds.commit()
    findings2 = fetch_all(
        ds, 'SELECT * FROM expense_compliance_findings WHERE claim_id = ?',
        (claim2['id'],), 'expense_compliance_findings')
    assert any(f['finding_type'] == 'time_conflict' for f in findings2)


def test_request_manager_approval_and_status_guards(actors):
    ds = actors
    set_manager(ds, 21, 22)
    request = adv.create_request(ds, {
        'requester_employee_id': 21, 'org_id': 9, 'title': '上海出差',
        'start_date': '2026-12-05', 'end_date': '2026-12-08',
        'estimated_amount': 800, 'currency_id': 1,
    }, actor=ACTOR_EMP)
    ds.commit()
    submitted = adv.submit_request(ds, request['id'], actor=ACTOR_EMP)
    ds.commit()
    assert submitted['status'] == 'pending_approval'
    approved = adv.approve_request(ds, request['id'], comment='同意', actor=ACTOR_MGR)
    ds.commit()
    assert approved['status'] == 'approved'
    closed = adv.close_request(ds, request['id'], actor=ACTOR_MGR)
    ds.commit()
    assert closed['status'] == 'closed'
    with pytest.raises(ExpenseError) as exc:
        adv.update_request(ds, request['id'], {'title': '改名'}, actor=ACTOR_EMP)
    assert exc.value.code == 'expense_invalid_status_transition'


def test_advance_lifecycle_apply_netting_and_payment_resync(actors):
    ds = actors
    claim = _claim(ds, amount=300)
    submitted = svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    assert submitted['status'] == 'ready_for_payment'
    employee_payment = next(p for p in submitted['payments']
                            if p['payee_type'] == 'employee')
    assert employee_payment['payment_amount'] == 300.0

    advance = adv.create_advance(ds, {
        'employee_id': 21, 'org_id': 9, 'amount': 200, 'currency_id': 1,
        'purpose': '差旅预支',
    }, actor=ACTOR_EMP)
    ds.commit()
    assert advance['advance_no'].startswith('ADV-')
    assert advance['outstanding_amount'] == 200.0
    submitted_adv = adv.submit_advance(ds, advance['id'], actor=ACTOR_EMP)
    ds.commit()
    assert submitted_adv['status'] == 'approved'
    paid = adv.pay_advance(ds, advance['id'], payment_reference='BANK-1',
                           actor=ACTOR_MGR)
    ds.commit()
    assert paid['status'] == 'paid'
    assert paid['outstanding_amount'] == 200.0

    applied = adv.apply_to_claim(ds, advance['id'], claim['id'], 100,
                                 note='核销差旅预支', actor=ACTOR_EMP)
    ds.commit()
    assert applied['advance']['settled_amount'] == 100.0
    assert applied['advance']['outstanding_amount'] == 100.0
    assert applied['advance']['status'] == 'partially_settled'
    assert applied['claim']['advance_applied_amount'] == 100.0
    assert applied['claim']['net_payable_amount'] == 200.0
    payments = pay.list_payments(ds, claim_id=claim['id'], payee_type='employee')
    active = [p for p in payments if p['status'] in ('pending', 'exported', 'paid')]
    assert active and active[0]['payment_amount'] == 200.0
    assert active[0]['advance_applied_amount'] == 100.0

    # 超额核销（> 预支未核销余额）→ insufficient；> 净应付 → over_applied
    with pytest.raises(ExpenseError) as exc:
        adv.apply_to_claim(ds, advance['id'], claim['id'], 250, actor=ACTOR_EMP)
    assert exc.value.code == 'expense_advance_insufficient'
    # 再建一张预支用于验证净应付上限
    advance2 = adv.create_advance(ds, {
        'employee_id': 21, 'org_id': 9, 'amount': 500, 'currency_id': 1,
    }, actor=ACTOR_EMP)
    ds.commit()
    adv.submit_advance(ds, advance2['id'], actor=ACTOR_EMP)
    ds.commit()
    adv.pay_advance(ds, advance2['id'], actor=ACTOR_MGR)
    ds.commit()
    with pytest.raises(ExpenseError) as exc:
        adv.apply_to_claim(ds, advance2['id'], claim['id'], 300, actor=ACTOR_EMP)
    assert exc.value.code == 'expense_advance_over_applied'

    # 冲销核销记录 → 余额与应付恢复
    reversed_result = adv.reverse_application(
        ds, applied['application']['id'], reason='冲销', actor=ACTOR_MGR)
    ds.commit()
    assert reversed_result['advance']['outstanding_amount'] == 200.0
    assert reversed_result['advance']['status'] == 'paid'
    assert reversed_result['claim']['advance_applied_amount'] == 0.0
    assert reversed_result['claim']['net_payable_amount'] == 300.0
    payments = pay.list_payments(ds, claim_id=claim['id'], payee_type='employee')
    active = [p for p in payments if p['status'] in ('pending', 'exported', 'paid')]
    assert active and abs(active[0]['payment_amount'] - 300.0) < 0.01


def test_advance_currency_mismatch_and_outstanding_settled(actors):
    ds = actors
    claim = _claim(ds, amount=300)
    svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    advance = adv.create_advance(ds, {
        'employee_id': 21, 'org_id': 9, 'amount': 100, 'currency_id': 2,
    }, actor=ACTOR_EMP)
    ds.commit()
    adv.submit_advance(ds, advance['id'], actor=ACTOR_EMP)
    ds.commit()
    adv.pay_advance(ds, advance['id'], actor=ACTOR_MGR)
    ds.commit()
    with pytest.raises(ExpenseError) as exc:
        adv.apply_to_claim(ds, advance['id'], claim['id'], 50, actor=ACTOR_EMP)
    assert exc.value.code == 'expense_advance_currency_mismatch'

    advance_cny = adv.create_advance(ds, {
        'employee_id': 21, 'org_id': 9, 'amount': 100, 'currency_id': 1,
    }, actor=ACTOR_EMP)
    ds.commit()
    adv.submit_advance(ds, advance_cny['id'], actor=ACTOR_EMP)
    ds.commit()
    adv.pay_advance(ds, advance_cny['id'], actor=ACTOR_MGR)
    ds.commit()
    settled_result = adv.apply_to_claim(ds, advance_cny['id'], claim['id'], 100,
                                        actor=ACTOR_EMP)
    ds.commit()
    assert settled_result['advance']['outstanding_amount'] == 0.0
    assert settled_result['advance']['status'] == 'settled'


# ── T10 公司卡 / 卡流水 ───────────────────────────────────────────────────
def test_card_transaction_import_idempotent_and_claim_uniqueness(actors):
    ds = actors
    card_row = card.create_card(ds, {
        'card_ref': 'CARD-TOKEN-001', 'card_last4': '1234',
        'cardholder_employee_id': 21, 'provider': 'visa', 'currency_id': 1,
    }, actor=ACTOR_MGR)
    ds.commit()
    assert card_row['status'] == 'active'

    payload = {'items': [
        {'card_id': card_row['id'], 'provider': 'visa', 'transaction_ref': 'TX-001',
         'transaction_date': '2026-12-10', 'merchant_name': '北京酒店',
         'original_amount': 150, 'original_currency_id': 1},
        {'card_id': card_row['id'], 'provider': 'visa', 'transaction_ref': 'TX-002',
         'transaction_date': '2026-12-11', 'merchant_name': '高铁',
         'original_amount': 80, 'original_currency_id': 1},
        # 批内重复
        {'provider': 'visa', 'transaction_ref': 'TX-001',
         'transaction_date': '2026-12-10', 'original_amount': 150,
         'original_currency_id': 1},
    ]}
    first = card.import_transactions(ds, payload, actor=ACTOR_MGR)
    ds.commit()
    assert first['imported'] == 2
    assert first['existing'] == 1
    second = card.import_transactions(ds, payload, actor=ACTOR_MGR)
    ds.commit()
    assert second['imported'] == 0
    assert second['existing'] == 3
    txns = card.list_transactions(ds)
    assert len(txns) == 2
    txn1 = next(t for t in txns if t['transaction_ref'] == 'TX-001')
    txn2 = next(t for t in txns if t['transaction_ref'] == 'TX-002')

    # 匹配/认领唯一：一张流水只能被一条明细认领
    cat = category(ds, 'OFFICE')
    claim = svc.create_claim(ds, {
        'requester_employee_id': 21, 'org_id': 9, 'currency_id': 1,
        'title': '卡消费报销',
    }, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '酒店', 'merchant_name': '北京酒店',
        'original_amount': 150, 'funding_source': 'corporate_card',
        'receipt_attachment_id': 1,
    }], actor=ACTOR_EMP)
    ds.commit()
    line_id = claim['lines'][0]['id']
    claimed = card.match_transaction(
        ds, txn1['id'], action='claim', claim_id=claim['id'], line_id=line_id,
        actor=ACTOR_EMP)
    ds.commit()
    assert claimed['transaction']['status'] == 'claimed'
    assert claimed['transaction']['matched_line_id'] == line_id
    line = fetch_one(ds, 'SELECT * FROM expense_claim_lines WHERE id = ?',
                     (line_id,), 'expense_claim_lines')
    assert line['source_type'] == 'card'
    assert line['funding_source'] == 'corporate_card'
    refreshed = svc.get_claim(ds, claim['id'])
    assert refreshed['card_issuer_payable_amount'] == 150.0
    assert refreshed['employee_payable_amount'] == 0.0

    # 另一张报销单再认领同一流水 → 拒绝
    claim2 = _claim(ds, amount=90, category_code='OFFICE')
    with pytest.raises(ExpenseError) as exc:
        card.match_transaction(
            ds, txn1['id'], action='claim', claim_id=claim2['id'],
            line_id=claim2['lines'][0]['id'], actor=ACTOR_EMP)
    assert exc.value.code == 'expense_card_transaction_matched'

    # 状态跃迁：dispute / reverse
    disputed = card.match_transaction(ds, txn2['id'], action='dispute',
                                      reason='商户异常', actor=ACTOR_MGR)
    ds.commit()
    assert disputed['status'] == 'disputed'
    reversed_txn = card.match_transaction(ds, txn2['id'], action='reverse',
                                          reason='银行冲正', actor=ACTOR_MGR)
    ds.commit()
    assert reversed_txn['status'] == 'reversed'
    with pytest.raises(ExpenseError) as exc:
        card.match_transaction(ds, txn2['id'], action='claim',
                               claim_id=claim['id'], line_id=line_id,
                               actor=ACTOR_EMP)
    assert exc.value.code == 'expense_invalid_status_transition'


def test_card_mismatch_finding_on_compliance_evaluation(actors):
    ds = actors
    card_row = card.create_card(ds, {
        'card_ref': 'CARD-TOKEN-002', 'provider': 'mastercard', 'currency_id': 1,
    }, actor=ACTOR_MGR)
    ds.commit()
    imported = card.import_transactions(ds, {'items': [{
        'card_id': card_row['id'], 'provider': 'mastercard',
        'transaction_ref': 'TX-MISMATCH', 'transaction_date': '2026-12-10',
        'merchant_name': '商城A', 'original_amount': 500,
        'original_currency_id': 1,
    }]}, actor=ACTOR_MGR)
    ds.commit()
    txn_id = imported['items'][0]['id']
    cat = category(ds, 'OFFICE')
    claim = svc.create_claim(ds, {
        'requester_employee_id': 21, 'org_id': 9, 'currency_id': 1,
        'title': '金额不一致',
    }, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '商城消费', 'merchant_name': '商城A',
        'original_amount': 300, 'funding_source': 'corporate_card',
        'receipt_attachment_id': 1,
        'corporate_card_transaction_id': txn_id,
    }], actor=ACTOR_EMP)
    ds.commit()
    result = comp.evaluate_claim_compliance(ds, claim, persist=True, actor=ACTOR_MGR)
    ds.commit()
    codes = {f['finding_code'] for f in result['findings']}
    assert 'card_amount_mismatch' in codes


# ── T14 预算动态用量 / 前置校验 ────────────────────────────────────────────
def test_budget_dynamic_usage_and_blocking(actors):
    ds = actors
    _policy(ds, rules=[{
        'rule_code': 'R_BUDGET', 'rule_type': 'budget_check', 'severity': 'block'}])
    created = budget.create_budget(ds, {
        'budget_code': 'B2026-12', 'name': '2026年12月预算', 'budget_type': 'global',
        'period_start': '2026-12-01', 'period_end': '2026-12-31',
        'currency_id': 1, 'budget_amount': 500, 'warning_threshold_pct': 80,
        'status': 'active',
    }, actor=ACTOR_MGR)
    ds.commit()
    assert created['status'] == 'active'
    columns = {row[1] for row in ds.execute('PRAGMA table_info(expense_budgets)')}
    assert not ({'used_amount', 'reserved_amount', 'available_amount'} & columns)

    # 已批准事前申请占用预算 100（EXP_REQ_TRAVEL_AUTH 计入占用）
    request = adv.create_request(ds, {
        'requester_employee_id': 21, 'org_id': 9, 'title': '出差',
        'start_date': '2026-12-05', 'end_date': '2026-12-08',
        'estimated_amount': 100, 'currency_id': 1,
    }, actor=ACTOR_EMP)
    ds.commit()
    adv.submit_request(ds, request['id'], actor=ACTOR_EMP)
    ds.commit()
    usage = budget.compute_usage(ds, budget.get_budget(ds, created['id']))
    assert usage['reserved_amount'] == 100.0
    assert usage['used_amount'] == 0.0
    assert usage['available_amount'] == 400.0

    # 报销 200 → 通过，已用 200
    claim1 = _claim(ds, amount=200)
    svc.submit_claim(ds, claim1['id'], actor=ACTOR_EMP)
    ds.commit()
    usage = budget.compute_usage(ds, budget.get_budget(ds, created['id']))
    assert usage['used_amount'] == 200.0
    assert usage['reserved_amount'] == 100.0
    assert usage['available_amount'] == 200.0

    # 报销 250 → 200 + 100 + 250 > 500 触发 block → expense_budget_exceeded
    claim2 = _claim(ds, amount=250)
    with pytest.raises(ExpenseError) as exc:
        svc.submit_claim(ds, claim2['id'], actor=ACTOR_EMP)
    assert exc.value.code == 'expense_budget_exceeded'
    # 失败回滚：预算用量不变
    usage = budget.compute_usage(ds, budget.get_budget(ds, created['id']))
    assert usage['used_amount'] == 200.0
    assert budget.get_budget(ds, created['id'])['status'] == 'active'
    closed = budget.close_budget(ds, created['id'], actor=ACTOR_MGR)
    ds.commit()
    assert closed['status'] == 'closed'
    with pytest.raises(ExpenseError) as exc:
        budget.create_budget(ds, {
            'budget_code': 'B2026-12', 'name': '重复', 'budget_type': 'global',
            'period_start': '2026-12-01', 'period_end': '2026-12-31',
            'currency_id': 1, 'budget_amount': 100,
        })
    assert exc.value.code == 'expense_validation_error'


def test_budget_warning_without_rule_uses_default_audit(actors):
    ds = actors
    budget.create_budget(ds, {
        'budget_code': 'B-WARN', 'name': '预警预算', 'budget_type': 'global',
        'period_start': '2026-12-01', 'period_end': '2026-12-31',
        'currency_id': 1, 'budget_amount': 100, 'warning_threshold_pct': 80,
        'status': 'active',
    }, actor=ACTOR_MGR)
    ds.commit()
    check = budget.check_request(ds, {
        'id': 0, 'requester_employee_id': 21, 'org_id': 9, 'currency_id': 1,
        'estimated_amount': 85, 'start_date': '2026-12-10', 'end_date': '2026-12-12',
        'document_type_id': None,
    })
    assert check['findings']
    assert check['findings'][0]['severity'] == 'warn'
    assert check['blocked'] is False


# ── T15 票据查验 / 重复 / OCR 建议 ────────────────────────────────────────
def test_document_verification_idempotent_and_findings(actors):
    ds = actors
    claim = _claim(ds, amount=300)
    line_id = claim['lines'][0]['id']
    failed = doc.upsert_verification(ds, {
        'attachment_id': 101, 'claim_id': claim['id'], 'line_id': line_id,
        'verification_type': 'authenticity', 'provider': 'tax_platform_x',
        'result': 'failed', 'invoice_code': '110001', 'invoice_no': '0001',
        'document_type': 'vat_invoice', 'amount': 300,
    }, actor=ACTOR_MGR)
    ds.commit()
    verification_id = failed['verification']['id']
    assert failed['created'] is True
    assert failed['findings'] and failed['findings'][0]['finding_type'] == \
        'invoice_verification_failed'
    fingerprint = failed['verification']['document_fingerprint']
    assert fingerprint

    # 同幂等键再次写入 passed → 更新同一记录并关闭失败发现
    passed = doc.upsert_verification(ds, {
        'attachment_id': 101, 'claim_id': claim['id'], 'line_id': line_id,
        'verification_type': 'authenticity', 'provider': 'tax_platform_x',
        'result': 'passed', 'invoice_code': '110001', 'invoice_no': '0001',
        'document_type': 'vat_invoice', 'amount': 300,
    }, actor=ACTOR_MGR)
    ds.commit()
    assert passed['created'] is False
    assert passed['verification']['id'] == verification_id
    assert passed['verification']['result'] == 'passed'
    rows = doc.list_verifications(ds, attachment_id=101)
    assert len(rows) == 1
    old_finding = fetch_one(ds, 'SELECT * FROM expense_compliance_findings WHERE id = ?',
                            (failed['findings'][0]['id'],), 'expense_compliance_findings')
    assert old_finding['status'] == 'resolved'
    comp.reproject_claim_projections(ds, claim['id'])
    line = fetch_one(ds, 'SELECT * FROM expense_claim_lines WHERE id = ?',
                     (line_id,), 'expense_claim_lines')
    assert line['receipt_status'] == 'verified'

    # 另一张报销单相同指纹验真通过 → 生成 invoice_duplicate_fingerprint
    claim2 = _claim(ds, amount=300)
    line2 = claim2['lines'][0]['id']
    duplicate = doc.upsert_verification(ds, {
        'attachment_id': 202, 'claim_id': claim2['id'], 'line_id': line2,
        'verification_type': 'authenticity', 'provider': 'tax_platform_x',
        'result': 'passed', 'invoice_code': '110001', 'invoice_no': '0001',
        'document_type': 'vat_invoice', 'amount': 300,
    }, actor=ACTOR_MGR)
    ds.commit()
    assert any(f['finding_type'] == 'invoice_duplicate'
               for f in duplicate['findings'])


def test_ocr_suggestions_from_attachment_extraction(actors):
    ds = actors
    ds.execute(
        'CREATE TABLE IF NOT EXISTS attachment_extractions ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, attachment_id INTEGER, '
        'attachment_sha256 TEXT, doc_type TEXT, engine TEXT, status TEXT, '
        'confidence_avg REAL, tenant_id INTEGER DEFAULT 1)')
    ds.execute(
        'CREATE TABLE IF NOT EXISTS attachment_extraction_fields ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, extraction_id INTEGER, '
        'field_key TEXT, line_no INTEGER, field_value TEXT, value_type TEXT, '
        'confidence REAL, tenant_id INTEGER DEFAULT 1)')
    cursor = ds.execute(
        'INSERT INTO attachment_extractions (attachment_id, attachment_sha256, '
        "doc_type, engine, status, confidence_avg) VALUES (301, 'sha', "
        "'vendor_invoice', 'ocr_test', 'succeeded', 0.92)")
    extraction_id = cursor.lastrowid
    for key, value in (('total_amount', '198.50'),
                       ('invoice_date', '2026-12-09'),
                       ('seller_name', '上海餐厅'),
                       ('invoice_no', 'INV-9090')):
        ds.execute(
            'INSERT INTO attachment_extraction_fields (extraction_id, field_key, '
            'line_no, field_value, value_type, confidence) VALUES (?, ?, 1, ?, '
            "'string', 0.9)", (extraction_id, key, value))
    ds.commit()
    result = doc.extract_attachment_suggestions(ds, 301)
    assert result['extraction_id'] == extraction_id
    assert result['suggestions']['original_amount'] == 198.5
    assert result['suggestions']['expense_date'] == '2026-12-09'
    assert result['suggestions']['merchant_name'] == '上海餐厅'
    assert result['suggestions']['invoice_no'] == 'INV-9090'
    assert result['confirmation_required'] is True
    # 无数据附件不报错
    empty = doc.extract_attachment_suggestions(ds, 999)
    assert empty['suggestions'] == {}


# ── T13 AI 审核 / automation_mode / 抽检 / 政策草稿 ────────────────────────
def test_ai_review_suggestions_and_automation_half_auto(actors):
    ds = actors
    cat = category(ds, 'TRAVEL_TRANSPORT')
    claim = svc.create_claim(ds, {
        'requester_employee_id': 21, 'org_id': 9, 'currency_id': 1,
        'title': 'AI 建议',
    }, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '', 'merchant_name': '', 'original_amount': 1500,
        'funding_source': 'employee_personal',
    }], actor=ACTOR_EMP)
    ds.commit()
    reviewed = svc.ai_review_claim(ds, claim['id'], actor=ACTOR_MGR)
    ds.commit()
    assert reviewed['ai_suggestions']
    item = reviewed['ai_suggestions'][0]
    assert item['source'] == 'ai'
    assert item['confidence'] == 0.7

    # 默认 suggest 模式：不自动推进
    preview = ai.evaluate_automation(ds, svc.get_claim(ds, claim['id']))
    assert preview['mode'] == 'suggest'
    assert preview['eligible'] is False

    # half_auto：无发现时自动通过（无审计要求 → 生成付款并 ready_for_payment）
    _policy(ds, audit_required=False)
    _set_param(ds, 'expense_automation_mode', 'half_auto')
    clean = _claim(ds, amount=260)
    done = svc.submit_claim(ds, clean['id'], actor=ACTOR_EMP)
    ds.commit()
    assert done['status'] in ('ready_for_payment', 'paid')
    logs = [row for row in fetch_all(
        ds, 'SELECT * FROM audit_logs WHERE object_type = ? AND object_id = ?',
        ('expense_claim', clean['id']), 'audit_logs')]
    assert any(row['action'] == 'automation_auto_approve' for row in logs)
    decision = next(row for row in logs
                    if row['action'] == 'automation_auto_approve')
    assert 'sampled' in (decision['new_value'] or '')

    # 政策要求审计 → 自动分支进入 audit_pending
    _set_param(ds, 'expense_automation_mode', 'half_auto')
    _policy(ds, code='P_AUDIT', audit_required=True)
    audited_claim = _claim(ds, amount=270)
    # 停用上面无审计政策并只保留审计政策，避免双份规则干扰
    for policy in pol.list_policies(ds, status='active'):
        if policy['code'] == 'P_STD':
            pol.retire_policy(ds, policy['id'], actor=ACTOR_EMP)
    ds.commit()
    audited_done = svc.submit_claim(ds, audited_claim['id'], actor=ACTOR_EMP)
    ds.commit()
    assert audited_done['status'] == 'audit_pending'


def test_automation_full_auto_limit_and_sampling(actors):
    ds = actors
    _policy(ds, rules=[
        {'rule_code': 'R_AUTO', 'rule_type': 'auto_approve', 'limit_amount': 400,
         'severity': 'warn'},
    ], audit_required=False)
    _set_param(ds, 'expense_automation_mode', 'full_auto')
    # 超 auto_approve 限额 → 不自动通过（无经理且无审计 → 仍走正常分支自动批准；
    # 以 audit_logs 是否出现 automation_auto_approve 区分）
    over = _claim(ds, amount=450)
    svc.submit_claim(ds, over['id'], actor=ACTOR_EMP)
    ds.commit()
    logs = fetch_all(
        ds, 'SELECT * FROM audit_logs WHERE object_type = ? AND object_id = ?',
        ('expense_claim', over['id']), 'audit_logs')
    assert not any(row['action'] == 'automation_auto_approve' for row in logs)
    preview = ai.evaluate_automation(ds, svc.get_claim(ds, over['id']))
    assert preview['eligible'] is False
    assert preview['reason'] == 'auto_approve_limit_exceeded'
    preview_ok = ai.evaluate_automation(
        ds, {**svc.get_claim(ds, over['id']),
             'total_claimed_amount': 300, 'policy_snapshot': svc.get_claim(
                 ds, over['id'])['policy_snapshot']})
    assert preview_ok['eligible'] is True
    assert preview_ok['decision'] == 'auto_approve'


def test_automation_sampling_routes_to_audit(actors):
    ds = actors
    _policy(ds, rules=[{
        'rule_code': 'R_SAMPLE', 'rule_type': 'audit_sampling_rate',
        'severity': 'audit', 'params': {'rate': 1.0},
    }], audit_required=False)
    _set_param(ds, 'expense_automation_mode', 'full_auto')
    claim = _claim(ds, amount=280)
    done = svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    assert done['status'] == 'audit_pending'
    logs = fetch_all(
        ds, 'SELECT * FROM audit_logs WHERE object_type = ? AND object_id = ?',
        ('expense_claim', claim['id']), 'audit_logs')
    decision = next(row for row in logs
                    if row['action'] == 'automation_auto_approve')
    assert '"sampled": true' in (decision['new_value'] or '')


def test_policy_natural_language_draft_stays_draft(actors):
    ds = actors
    result = ai.generate_policy_draft(
        ds, '差旅餐费标准\n每餐限额 80 元，超出自付', actor=ACTOR_MGR)
    ds.commit()
    assert result['draft'] is True
    policy = result['policy']
    assert policy['status'] == 'draft'
    assert policy['code'].startswith('POL-AI-')
    assert policy['rules']
    assert policy['rules'][0]['rule_type'] == 'limit_per_item'
    assert policy['rules'][0]['limit_amount'] == 80.0


# ── T12 团队视图 / 报表 ───────────────────────────────────────────────────
def test_team_summary_scope_and_aggregation(actors):
    ds = actors
    set_manager(ds, 21, 22)
    seed_employee(ds, employee_id=24, name='下属乙', manager_employee_id=22,
                  user_id=4, party_id=104)
    ds.commit()
    # 员工 21 报销 200（有经理 → pending_approval）
    claim_a = _claim(ds, amount=200)
    svc.submit_claim(ds, claim_a['id'], actor=ACTOR_EMP)
    ds.commit()
    # 其他团队员工 25（不向经理 22 汇报）
    seed_employee(ds, employee_id=25, name='其他员工', manager_employee_id=99,
                  user_id=5, party_id=105)
    ds.commit()
    cat = category(ds, 'PER_DIEM')
    claim_b = svc.create_claim(ds, {
        'requester_employee_id': 24, 'org_id': 9, 'currency_id': 1,
        'title': '下属报销',
    }, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '差旅补贴', 'original_amount': 100,
        'funding_source': 'employee_personal', 'receipt_attachment_id': 1,
    }], actor=ACTOR_EMP)
    ds.commit()
    svc.submit_claim(ds, claim_b['id'], actor=ACTOR_EMP)
    ds.commit()

    summary = svc.team_summary(ds, manager_employee_id=22)
    assert summary['totals']['claim_count'] == 2
    assert summary['totals']['claimed_amount'] == 300.0
    visible = set(summary['data_scope']['visible_employee_ids'])
    assert 21 in visible and 24 in visible and 25 not in visible
    employee_ids = {row['requester_employee_id'] for row in summary['by_employee']}
    assert employee_ids == {21, 24}
    categories = {row['category_id']: row for row in summary['by_category']}
    assert sum(row['claimed_amount'] for row in categories.values()) == 300.0

    # 仅本组织过滤：无匹配组织返回 0
    other_org = svc.team_summary(ds, manager_employee_id=22, org_id=999)
    assert other_org['totals']['claim_count'] == 0


# ── 助手只读边界（服务层） ────────────────────────────────────────────────
def test_ai_review_does_not_change_claim_status(actors):
    ds = actors
    set_manager(ds, 21, 22)
    _policy(ds)
    claim = _claim(ds, amount=1500)
    svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    before = svc.get_claim(ds, claim['id'])
    reviewed = svc.ai_review_claim(ds, claim['id'], actor=ACTOR_MGR)
    ds.commit()
    assert reviewed['status'] == before['status']
    assert reviewed['version'] == before['version']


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
