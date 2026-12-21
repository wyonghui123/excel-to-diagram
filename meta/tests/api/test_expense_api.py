# -*- coding: utf-8 -*-
"""财务费控 P0 HTTP 契约测试（/api/v1/expenses/* 与 /api/v1/self/expenses/*）。

覆盖: 权限拒绝 403、自助身份与归属隔离 404、选项/草稿/助手只读、
      报销全链路（明细/分摊/提交/票据阻断/审批/审计少付/付款导出回执）、
      管理端政策与规则、报表汇总、错误码映射。
"""
# ALLOW_RAW_SQL: 本测试使用隔离临时库与 v603 迁移夹具。

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.api import expense_api
from meta.api.expense_api import expense_bp, init_expense_api, self_expense_bp
from meta.services import auth_middleware as auth_mw
from meta.tests.shared.expense_test_env import (
    build_env,
    category,
    seed_employee,
    set_manager,
)

ADMIN_PERMS = ['*']


class _FakeTokenService:
    user = {}

    @classmethod
    def verify_token(cls, token):
        return dict(cls.user)


class _FakeBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


@pytest.fixture(autouse=True)
def _patch_auth(monkeypatch):
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist)
    monkeypatch.setattr(auth_mw, '_extract_token', lambda: 'test-token')
    monkeypatch.setenv('APP_ENV', 'test')


def _login(user_id=1, username='zhangsan', party_id=101, permissions=None):
    _FakeTokenService.user = {
        'user_id': user_id, 'username': username, 'party_id': party_id,
        'permissions': list(ADMIN_PERMS if permissions is None else permissions),
    }


@pytest.fixture()
def world(tmp_path):
    adapter, db_path = build_env(tmp_path)
    seed_employee(adapter, employee_id=22, name='经理', user_id=2, party_id=102)
    seed_employee(adapter, employee_id=23, name='审计员', user_id=3, party_id=103)
    _login(1)
    app = Flask(__name__)
    app.config['TESTING'] = True
    init_expense_api(adapter)
    app.register_blueprint(expense_bp)
    app.register_blueprint(self_expense_bp)
    yield {'client': app.test_client(), 'ds': adapter, 'path': db_path}
    adapter.disconnect()


def _json(resp):
    return resp.get_json()


def _claim_payload(ds, *lines, **extra):
    payload = {'title': 'API 报销', 'currency_id': 1}
    payload.update(extra)
    if not lines:
        per_diem = category(ds, 'PER_DIEM')
        lines = [{
            'expense_category_id': per_diem['id'], 'expense_date': '2026-12-10',
            'description': '差旅补贴', 'original_amount': 300,
            'funding_source': 'employee_personal',
        }]
    payload['lines'] = list(lines)
    return payload


# ── 权限与身份 ────────────────────────────────────────────────────────────
def test_permission_denied_and_auth_envelope(world):
    client = world['client']
    _login(1, permissions=[])
    resp = client.get('/api/v1/self/expenses')
    assert resp.status_code == 403
    body = _json(resp)
    assert body.get('success') is False
    assert body['code'] == 'forbidden'

    resp = client.get('/api/v1/expenses/claims')
    assert resp.status_code == 403
    assert _json(resp)['code'] == 'forbidden'

    # options 仅需登录，无需额外权限
    resp = client.get('/api/v1/self/expenses/options')
    assert resp.status_code == 200
    data = _json(resp)['data']
    assert data['employee']['employee_id'] == 21
    assert data['base_currency_id'] == 1
    assert len(data['categories']) >= 6
    assert 'expense_funding_source' in data['enums']
    assert data['currencies'] and data['projects']


def test_self_options_policies_and_identity_forced(world):
    client, ds = world['client'], world['ds']
    _login(1)
    # 创建政策并激活，自助政策接口应命中
    created = client.post('/api/v1/expenses/policies', json={
        'code': 'P_SELF', 'name': '自助可读政策', 'scope_type': 'global',
        'effective_from': '2026-01-01', 'is_audit_required': False,
    })
    assert created.status_code == 200
    policy_id = _json(created)['data']['id']
    act = client.post('/api/v1/expenses/policies/%s/activate' % policy_id)
    assert act.status_code == 200
    assert _json(act)['data']['status'] == 'active'

    resp = client.get('/api/v1/self/expenses/policies')
    assert resp.status_code == 200
    codes = [p['code'] for p in _json(resp)['data']['items']]
    assert 'P_SELF' in codes

    # 自助创建强制 requester=当前员工、source=self，忽略外部 requester
    payload = _claim_payload(ds, requester_employee_id=22, source='admin',
                             org_id=None)
    resp = client.post('/api/v1/self/expenses', json=payload)
    assert resp.status_code == 200
    claim = _json(resp)['data']
    assert claim['requester_employee_id'] == 21
    assert claim['source'] == 'self'
    assert claim['org_id'] == 9


# ── 自助报销全链路与隔离 ──────────────────────────────────────────────────
def test_self_claim_crud_allocation_submit_and_isolation(world):
    client, ds = world['client'], world['ds']
    _login(1)
    created = client.post('/api/v1/self/expenses',
                          json=_claim_payload(ds))
    assert created.status_code == 200
    claim = _json(created)['data']
    claim_id = claim['id']
    line_id = claim['lines'][0]['id']

    # 修改头与行
    patch = client.patch('/api/v1/self/expenses/%s' % claim_id,
                         json={'business_purpose': '客户拜访'})
    assert patch.status_code == 200
    assert _json(patch)['data']['business_purpose'] == '客户拜访'
    add = client.post('/api/v1/self/expenses/%s/lines' % claim_id, json={
        'expense_category_id': category(ds, 'OFFICE')['id'],
        'expense_date': '2026-12-11', 'description': '办公用品',
        'original_amount': 100, 'funding_source': 'employee_personal',
    })
    assert add.status_code == 200
    added_line = next(l for l in _json(add)['data']['lines']
                      if l['description'] == '办公用品')
    upd_line = client.patch(
        '/api/v1/self/expenses/%s/lines/%s' % (claim_id, added_line['id']),
        json={'original_amount': 120, 'description': '办公用品-改'})
    assert upd_line.status_code == 200
    assert any(l['original_amount'] == 120.0
               for l in _json(upd_line)['data']['lines'])
    # 办公用品默认需票据：绑定后端到端可提交
    bind_resp = client.post('/api/v1/self/expenses/%s/receipts' % claim_id,
                            json={'line_id': added_line['id'], 'attachment_id': 1})
    assert bind_resp.status_code == 200

    # 分摊合计不一致 → 422 错误码映射
    bad_alloc = client.put(
        '/api/v1/self/expenses/%s/lines/%s/allocation' % (claim_id, added_line['id']),
        json={'allocations': [
            {'allocation_type': 'org', 'org_id': 9, 'allocated_amount': 50}]})
    assert bad_alloc.status_code == 422
    assert _json(bad_alloc)['code'] == 'expense_allocation_sum_mismatch'
    good_alloc = client.put(
        '/api/v1/self/expenses/%s/lines/%s/allocation' % (claim_id, added_line['id']),
        json={'allocations': [
            {'allocation_type': 'org', 'org_id': 9, 'allocated_amount': 70},
            {'allocation_type': 'project', 'project_id': 10, 'org_id': 9,
             'allocated_amount': 50}]})
    assert good_alloc.status_code == 200
    allocs = [a for a in _json(good_alloc)['data']['allocations']
              if a['line_id'] == added_line['id']]
    assert sum(a['allocated_amount'] for a in allocs) == 120.0

    # 提交：无审批人无审计 → 直接待付款并生成付款
    submitted = client.post('/api/v1/self/expenses/%s/submit' % claim_id)
    assert submitted.status_code == 200, _json(submitted)
    done = _json(submitted)['data']
    assert done['status'] == 'ready_for_payment'
    assert done['net_payable_amount'] == 420.0
    assert len(done['payments']) == 1

    # 列表过滤
    listed = client.get('/api/v1/self/expenses?status=ready_for_payment')
    assert listed.status_code == 200
    assert any(item['id'] == claim_id for item in _json(listed)['data']['items'])

    # 助手只读：不改变单据状态与数量
    before = _json(client.get('/api/v1/self/expenses/%s' % claim_id))['data']
    ask = client.post('/api/v1/self/expenses/assistant/query',
                      json={'question': '我有几张报销单'})
    assert ask.status_code == 200
    ans = _json(ask)['data']
    assert ans['read_only'] is True
    assert ans['claims_summary'].get('ready_for_payment') == 1
    after = _json(client.get('/api/v1/self/expenses/%s' % claim_id))['data']
    assert after['status'] == before['status'] == 'ready_for_payment'

    # 助手草稿：仅 draft，禁止伪造非草稿状态
    draft = client.post('/api/v1/self/expenses/drafts',
                        json=_claim_payload(ds))
    assert draft.status_code == 200
    assert _json(draft)['data']['status'] == 'draft'
    assert _json(draft)['data']['source'] == 'agent'
    forbidden = client.post('/api/v1/self/expenses/drafts',
                            json={**_claim_payload(ds), 'status': 'submitted'})
    assert forbidden.status_code == 403
    assert _json(forbidden)['code'] == 'expense_assistant_write_forbidden'

    # 他人（员工 22）不可见/不可改员工 21 的单据
    _login(2, username='lisi', party_id=102)
    stealth = client.get('/api/v1/self/expenses/%s' % claim_id)
    assert stealth.status_code == 404
    assert _json(stealth)['code'] == 'expense_claim_not_found'
    stealth_patch = client.patch('/api/v1/self/expenses/%s' % claim_id,
                                 json={'title': '越权'})
    assert stealth_patch.status_code == 404
    other_list = client.get('/api/v1/self/expenses')
    assert _json(other_list)['data']['total'] == 0

    # 删除草稿（自己的）
    _login(1)
    del_resp = client.delete('/api/v1/self/expenses/%s'
                             % _json(draft)['data']['id'])
    assert del_resp.status_code == 200
    assert _json(del_resp)['data']['status'] == 'cancelled'


def test_self_receipt_block_and_bind_then_submit(world):
    client, ds = world['client'], world['ds']
    _login(1)
    transport = category(ds, 'TRAVEL_TRANSPORT')
    resp = client.post('/api/v1/self/expenses', json=_claim_payload(ds, {
        'expense_category_id': transport['id'], 'expense_date': '2026-12-10',
        'description': '机票', 'original_amount': 800,
        'funding_source': 'employee_personal',
    }))
    assert resp.status_code == 200
    claim = _json(resp)['data']
    claim_id = claim['id']
    line_id = claim['lines'][0]['id']

    blocked = client.post('/api/v1/self/expenses/%s/submit' % claim_id)
    assert blocked.status_code == 422
    assert _json(blocked)['code'] == 'expense_policy_blocked'

    # 失败回滚：仍为草稿且无开放发现
    still = _json(client.get('/api/v1/self/expenses/%s' % claim_id))['data']
    assert still['status'] == 'draft'
    assert still['findings'] == []

    bound = client.post('/api/v1/self/expenses/%s/receipts' % claim_id,
                        json={'line_id': line_id, 'attachment_id': 1})
    assert bound.status_code == 200
    line = _json(bound)['data']['lines'][0]
    assert line['receipt_status'] == 'attached'

    submitted = client.post('/api/v1/self/expenses/%s/submit' % claim_id)
    assert submitted.status_code == 200
    assert _json(submitted)['data']['status'] == 'ready_for_payment'


# ── 管理端：政策/审批/审计/付款/报表 ─────────────────────────────────────
def test_management_policy_approval_audit_payment_and_reports(world):
    client, ds = world['client'], world['ds']
    _login(1)

    # 类别 CRUD API
    cat_create = client.post('/api/v1/expenses/categories', json={
        'code': 'API_CAT', 'name': '接口类别', 'category_group': 'other'})
    assert cat_create.status_code == 200
    cat_id = _json(cat_create)['data']['id']
    cat_patch = client.patch('/api/v1/expenses/categories/%s' % cat_id,
                             json={'name': '接口类别2'})
    assert cat_patch.status_code == 200
    cat_del = client.delete('/api/v1/expenses/categories/%s' % cat_id)
    assert cat_del.status_code == 200
    assert _json(cat_del)['data']['status'] == 'inactive'

    # 政策 + 规则（审计必审 + 办公类别单笔 500 warn）
    office = category(ds, 'OFFICE')
    policy_resp = client.post('/api/v1/expenses/policies', json={
        'code': 'P_API', 'name': '接口政策', 'scope_type': 'global',
        'effective_from': '2026-01-01', 'is_audit_required': True,
        'rules': [{
            'rule_code': 'R_LIMIT', 'rule_type': 'limit_per_item',
            'expense_category_id': office['id'], 'limit_amount': 500,
            'severity': 'warn',
        }],
    })
    assert policy_resp.status_code == 200
    policy = _json(policy_resp)['data']
    assert len(policy['rules']) == 1
    act = client.post('/api/v1/expenses/policies/%s/activate' % policy['id'])
    assert act.status_code == 200
    assert _json(act)['data']['status'] == 'active'
    rule_id = policy['rules'][0]['id']
    rule_patch = client.patch(
        '/api/v1/expenses/policies/%s/rules/%s' % (policy['id'], rule_id),
        json={'limit_amount': 400})
    assert rule_patch.status_code == 200
    assert _json(rule_patch)['data']['limit_amount'] == 400.0
    listed = client.get('/api/v1/expenses/policies?with_rules=1')
    assert listed.status_code == 200
    assert any(p['code'] == 'P_API' for p in _json(listed)['data']['items'])

    # 员工 21 提交需审批单（经理 22）
    set_manager(ds, 21, 22)
    created = client.post('/api/v1/self/expenses', json=_claim_payload(ds, {
        'expense_category_id': office['id'], 'expense_date': '2026-12-10',
        'description': '办公桌', 'original_amount': 1100,
        'funding_source': 'employee_personal',
    }))
    assert created.status_code == 200
    claim = _json(created)['data']
    claim_id = claim['id']
    bind = client.post('/api/v1/self/expenses/%s/receipts' % claim_id,
                       json={'line_id': claim['lines'][0]['id'],
                             'attachment_id': 1})
    assert bind.status_code == 200
    # 办公桌 800 > 400 触发 warn（不阻断）
    submitted = client.post('/api/v1/self/expenses/%s/submit' % claim_id)
    assert submitted.status_code == 200, _json(submitted)
    pending = _json(submitted)['data']
    assert pending['status'] == 'pending_approval'
    warn_findings = [f for f in pending['findings']
                     if f['finding_type'] == 'policy_limit']
    assert warn_findings and warn_findings[0]['severity'] == 'warn'

    # 审批：自助人自审被 SoD 拒绝
    sod = client.post('/api/v1/expenses/claims/%s/approve' % claim_id, json={})
    assert sod.status_code == 403
    assert _json(sod)['code'] == 'expense_sod_violation'

    _login(2, username='lisi', party_id=102)
    approved = client.post('/api/v1/expenses/claims/%s/approve' % claim_id,
                           json={'comment': '同意'})
    assert approved.status_code == 200
    assert _json(approved)['data']['status'] == 'audit_pending'

    # 审计：先短付 100，再批准 → 生成付款 700
    _login(3, username='auditor', party_id=103)
    short = client.post('/api/v1/expenses/claims/%s/audit-actions' % claim_id,
                        json={'action': 'short_pay',
                              'line_id': pending['lines'][0]['id'],
                              'amount': 100, 'reason': '超标少付'})
    assert short.status_code == 200
    assert _json(short)['data']['total_short_paid_amount'] == 100.0
    audit_done = client.post(
        '/api/v1/expenses/claims/%s/audit-actions' % claim_id,
        json={'action': 'approve', 'reason': '审核通过'})
    assert audit_done.status_code == 200
    ready = _json(audit_done)['data']
    assert ready['status'] == 'ready_for_payment'
    payment = ready['payments'][0]
    assert payment['payment_amount'] == 1000.0

    # 管理端查询
    claims_resp = client.get('/api/v1/expenses/claims?status=ready_for_payment')
    assert claims_resp.status_code == 200
    assert any(c['id'] == claim_id
               for c in _json(claims_resp)['data']['items'])
    detail = client.get('/api/v1/expenses/claims/%s' % claim_id)
    assert detail.status_code == 200
    snapshot = client.get('/api/v1/expenses/claims/%s/policy-snapshot' % claim_id)
    assert snapshot.status_code == 200
    assert _json(snapshot)['data']['policy_snapshot']
    findings_resp = client.get(
        '/api/v1/expenses/findings?claim_id=%s' % claim_id)
    assert findings_resp.status_code == 200
    assert _json(findings_resp)['data']['total'] >= 1

    # AI 复核只读
    ai_resp = client.post('/api/v1/expenses/claims/%s/ai-review' % claim_id)
    assert ai_resp.status_code == 200
    ai = _json(ai_resp)['data']
    assert ai['status'] == 'ready_for_payment'
    assert ai['ai_suggestions']

    # 警告发现可人工豁免（由审计员操作）
    resolve = client.post(
        '/api/v1/expenses/findings/%s/resolve' % warn_findings[0]['id'],
        json={'action': 'waive', 'reason': '特批'})
    assert resolve.status_code == 200
    assert _json(resolve)['data']['status'] == 'waived'

    # 付款导出 + 回执 → claim paid
    payments = client.get('/api/v1/expenses/payments?claim_id=%s' % claim_id)
    assert payments.status_code == 200
    assert _json(payments)['data']['total'] == 1
    export = client.post('/api/v1/expenses/payments/%s/export' % payment['id'])
    assert export.status_code == 200
    assert _json(export)['data']['count'] == 1
    receipt = client.post('/api/v1/expenses/payments/%s/receipt' % payment['id'],
                          json={'payment_reference': 'BANK-9001'})
    assert receipt.status_code == 200
    rec = _json(receipt)['data']
    assert rec['status'] == 'paid'
    assert rec['claim']['status'] == 'paid'
    assert rec['claim']['total_paid_amount'] == 1000.0

    # 报表汇总
    summary = client.get('/api/v1/expenses/reports/summary')
    assert summary.status_code == 200
    data = _json(summary)['data']
    assert any(row['status'] == 'paid' for row in data['by_status'])
    assert data['by_category']


def test_error_mapping_for_blocked_and_not_found(world):
    client, ds = world['client'], world['ds']
    _login(1)
    # 不存在的单据
    missing = client.get('/api/v1/self/expenses/99999')
    assert missing.status_code == 404
    assert _json(missing)['code'] == 'expense_claim_not_found'
    # 金额冲突 → 422
    cat = category(ds, 'MILEAGE')
    resp = client.post('/api/v1/self/expenses', json=_claim_payload(ds, {
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '里程', 'original_amount': 999,
        'quantity': 10, 'unit_rate': 2,
        'funding_source': 'employee_personal',
    }))
    assert resp.status_code == 422
    assert _json(resp)['code'] == 'expense_line_amount_conflict'
    # 缺少 funding_source → 422
    resp2 = client.post('/api/v1/self/expenses', json=_claim_payload(ds, {
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '无资金来源', 'original_amount': 100,
    }))
    assert resp2.status_code == 422
    assert _json(resp2)['code'] == 'expense_funding_source_required'


# ── P1：申请/预支/预算/公司卡/票据查验/自动化/团队报表 ─────────────────────
def test_p1_requests_advances_budgets_cards_and_verifications_api(world):
    client, ds = world['client'], world['ds']
    _login(1)

    # 事前申请（自助创建+提交，无经理→approved）
    resp = client.post('/api/v1/self/expense-requests', json={
        'title': 'API 出差申请', 'destination': '北京', 'org_id': 9,
        'start_date': '2026-12-05', 'end_date': '2026-12-10',
        'estimated_amount': 500, 'currency_id': 1,
    })
    assert resp.status_code == 200, resp.get_data(as_text=True)
    request_id = _json(resp)['data']['id']
    sub = client.post('/api/v1/self/expense-requests/%s/submit' % request_id)
    assert sub.status_code == 200
    assert _json(sub)['data']['status'] == 'approved'
    listed = client.get('/api/v1/self/expense-requests')
    assert listed.status_code == 200
    assert _json(listed)['data']['total'] >= 1

    # 现金预支（自助创建+提交→管理员支付）
    adv_resp = client.post('/api/v1/self/expense-advances', json={
        'amount': 200, 'currency_id': 1, 'org_id': 9, 'purpose': '差旅预支',
    })
    assert adv_resp.status_code == 200, adv_resp.get_data(as_text=True)
    advance_id = _json(adv_resp)['data']['id']
    adv_sub = client.post('/api/v1/self/expense-advances/%s/submit' % advance_id)
    assert adv_sub.status_code == 200
    assert _json(adv_sub)['data']['status'] == 'approved'
    paid = client.post('/api/v1/expenses/advances/%s/pay' % advance_id,
                       json={'payment_reference': 'API-BANK-1'})
    assert paid.status_code == 200
    assert _json(paid)['data']['status'] == 'paid'
    detail = client.get('/api/v1/expenses/advances/%s' % advance_id)
    assert detail.status_code == 200
    assert _json(detail)['data']['outstanding_amount'] == 200.0

    # 费用预算：创建 + 动态用量（无 used_amount 列）
    bud = client.post('/api/v1/expenses/budgets', json={
        'budget_code': 'API-B-01', 'name': 'API 预算', 'budget_type': 'global',
        'period_start': '2026-12-01', 'period_end': '2026-12-31',
        'currency_id': 1, 'budget_amount': 1000, 'status': 'active',
    })
    assert bud.status_code == 200, bud.get_data(as_text=True)
    budget_id = _json(bud)['data']['id']
    usage = client.get('/api/v1/expenses/budgets/%s/usage' % budget_id)
    assert usage.status_code == 200
    usage_data = _json(usage)['data']
    assert set(('used_amount', 'reserved_amount', 'available_amount')) <= set(usage_data)
    # 已批准申请占用 500
    assert usage_data['reserved_amount'] == 500.0
    self_budgets = client.get('/api/v1/self/expenses/budgets/summary')
    assert self_budgets.status_code == 200
    assert _json(self_budgets)['data']['budget_column_persisted'] is False

    # 公司卡 + 卡流水幂等导入
    card_resp = client.post('/api/v1/expenses/cards', json={
        'card_ref': 'API-CARD-001', 'card_last4': '8888',
        'cardholder_employee_id': 21, 'provider': 'visa', 'currency_id': 1,
    })
    assert card_resp.status_code == 200, card_resp.get_data(as_text=True)
    card_id = _json(card_resp)['data']['id']
    imp = client.post('/api/v1/expenses/card-transactions/import', json={'items': [{
        'card_id': card_id, 'provider': 'visa', 'transaction_ref': 'API-TX-1',
        'transaction_date': '2026-12-10', 'merchant_name': '酒店',
        'original_amount': 320, 'original_currency_id': 1,
    }]})
    assert imp.status_code == 200
    assert _json(imp)['data']['imported'] == 1
    imp2 = client.post('/api/v1/expenses/card-transactions/import', json={'items': [{
        'card_id': card_id, 'provider': 'visa', 'transaction_ref': 'API-TX-1',
        'transaction_date': '2026-12-10', 'original_amount': 320,
        'original_currency_id': 1,
    }]})
    assert imp2.status_code == 200
    assert _json(imp2)['data']['imported'] == 0
    txns = client.get('/api/v1/expenses/card-transactions')
    assert txns.status_code == 200
    assert _json(txns)['data']['total'] == 1

    # 票据查验幂等落库
    ver = client.post('/api/v1/expenses/document-verifications', json={
        'attachment_id': 501, 'verification_type': 'authenticity',
        'provider': 'api_provider', 'result': 'passed',
        'invoice_code': '1100', 'invoice_no': '9001',
    })
    assert ver.status_code == 200, ver.get_data(as_text=True)
    ver2 = client.post('/api/v1/expenses/document-verifications', json={
        'attachment_id': 501, 'verification_type': 'authenticity',
        'provider': 'api_provider', 'result': 'passed',
        'invoice_code': '1100', 'invoice_no': '9001',
    })
    assert ver2.status_code == 200
    assert _json(ver2)['data']['created'] is False
    vers = client.get('/api/v1/expenses/document-verifications?attachment_id=501')
    assert vers.status_code == 200
    assert _json(vers)['data']['total'] == 1

    # 自动化预览 + 团队报表 + OCR 建议（只读）
    claim_resp = client.post('/api/v1/self/expenses',
                             json=_claim_payload(ds))
    assert claim_resp.status_code == 200
    claim_id = _json(claim_resp)['data']['id']
    preview = client.post('/api/v1/expenses/claims/%s/automation/preview' % claim_id)
    assert preview.status_code == 200
    assert _json(preview)['data']['mode'] == 'suggest'
    team = client.get('/api/v1/expenses/reports/team?manager_employee_id=22')
    assert team.status_code == 200
    assert 'totals' in _json(team)['data']
    ocr = client.get('/api/v1/self/expenses/attachments/999/ocr-suggestions')
    assert ocr.status_code == 200
    assert _json(ocr)['data']['suggestions'] == {}

# --- P2 PG 兼容（批 60）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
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
