# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: pf13 夹具 DDL 保留 SQLite 建表语法，兼容连接在 PG 模式自动翻译
"""平台化 P1（PF-08 ~ PF-13 / PF-17）服务与元数据测试。"""
import json
import os
import sys
from pathlib import Path

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
import yaml

pytestmark = pytest.mark.unit

from meta.core.action_runtime_loader import declared_action_permission
from meta.services import approval_workflow_service  # noqa: F401
from meta.services import expense_ai_review_service as ai_review
from meta.services import expense_budget_service as budget_svc
from meta.services import expense_compliance_service as compliance
from meta.services import expense_document_service as document_svc
from meta.services import expense_policy_service as policy_svc
from meta.services import expense_service as svc
from meta.services.automation_governance_service import AutomationGovernanceService
from meta.services.data_scope_resolver import (
    manager_chain,
    resolve_actor_employee_id,
    visible_employee_ids,
)
from meta.services.expense_common import ExpenseError, fetch_one
from meta.services.expense_policy_service import expense_policy_engine
from meta.services.policy_engine_service import (
    PolicyEngineService,
    RuleResult,
    clear_evaluators,
    get_evaluator,
    register_evaluator,
    registered_rule_types,
)
from meta.services.review_finding_service import (
    FindingSpec,
    ReviewFindingService,
    clear_projections,
    register_projection,
)
from meta.services.verification_adapter import (
    VerificationResult,
    VerificationService,
    clear_providers,
    register_provider,
    verify_and_store,
)
from meta.tests.shared.expense_test_env import (
    build_env,
    category,
    seed_employee,
    set_manager,
)

ACTOR_EMP = {'user_id': 1, 'employee_id': 21}
ROOT = Path(__file__).resolve().parents[4]


@pytest.fixture()
def env(tmp_path):
    adapter, _db_path = build_env(tmp_path)
    yield adapter
    adapter.disconnect()
    clear_evaluators()
    clear_providers()
    clear_projections('demo_finding')


@pytest.fixture(autouse=True)
def _p2_relax_tenant_guard(monkeypatch):
    # 夹具表未必含 tenant_id，PG 模式放开严格租户守卫并注入默认租户上下文
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


def _claim(ds):
    cat = category(ds, 'PER_DIEM')
    return svc.create_claim(ds, {
        'requester_employee_id': 21, 'org_id': 9, 'currency_id': 1,
        'title': '平台化 P1 测试',
    }, lines=[{
        'expense_category_id': cat['id'], 'expense_date': '2026-12-10',
        'description': '差旅补贴', 'original_amount': 100,
        'funding_source': 'employee_personal',
    }], actor=ACTOR_EMP)


# ── PF-08 政策规则引擎 + 快照 ──────────────────────────────────────────────
class _ThresholdEvaluator:
    rule_type = 'custom_threshold'

    def evaluate(self, ds, policy, rule, context):
        limit = float(rule.get('limit_amount') or 0)
        amount = float(context.get('amount') or 0)
        hit = amount > limit
        return RuleResult(
            rule_type=self.rule_type,
            rule_code=str(rule.get('rule_code') or ''),
            decision='hit' if hit else 'pass',
            severity='warn' if hit else '',
            data={'amount': amount, 'limit': limit},
        )


def test_pf08_rule_evaluator_registry_has_no_builtin_expense_types():
    clear_evaluators()
    assert get_evaluator('limit_per_item') is None
    assert registered_rule_types() == []
    register_evaluator(_ThresholdEvaluator())
    assert 'custom_threshold' in registered_rule_types()
    engine = PolicyEngineService(None, policy_table='policies', rule_table='rules')
    result = engine.evaluate_rule(
        {'id': 1}, {'rule_type': 'custom_threshold', 'rule_code': 'R1',
                    'limit_amount': 100}, {'amount': 120})
    assert result.decision == 'hit'
    assert result.as_dict()['data']['limit'] == 100.0
    skip = engine.evaluate_rule(
        {'id': 1}, {'rule_type': 'limit_per_item'}, {})
    assert skip.decision == 'skip'
    clear_evaluators()


def test_pf08_expense_snapshot_uses_platform_engine(env):
    ds = env
    policy = policy_svc.create_policy(ds, {
        'code': 'P-FX', 'name': '差旅政策', 'scope_type': 'global',
        'effective_from': '2026-01-01',
    }, actor=ACTOR_EMP)
    policy_svc.activate_policy(ds, int(policy['id']), actor=ACTOR_EMP)
    rule = policy_svc.create_rule(ds, int(policy['id']), {
        'rule_code': 'R_PER_DAY', 'rule_type': 'limit_per_day',
        'limit_amount': 200, 'limit_unit': 'day', 'severity': 'warn',
    }, actor=ACTOR_EMP)
    assert rule.get('id')
    claim = _claim(ds)
    engine = expense_policy_engine(ds)
    primary, snapshot = engine.build_snapshot({
        'employee_id': 21, 'org_id': 9, 'as_of': '2026-12-10'})
    assert primary == int(policy['id'])
    assert snapshot['rule_version'].startswith('expense-policy-snapshot/')
    assert any(item['rule_type'] == 'limit_per_day'
               for item in snapshot['rules'])
    # 费控公开入口与平台引擎产出一致
    primary2, snapshot2 = policy_svc.build_policy_snapshot(ds, claim)
    assert primary2 == primary
    assert snapshot2['rule_version'] == snapshot['rule_version']


# ── PF-09 合规发现 / 审核动作框架 ──────────────────────────────────────────
def test_pf09_review_finding_actions_guards_and_projection(env):
    ds = env
    claim = _claim(ds)
    line_id = int(claim['lines'][0]['id'])
    service = compliance._finding_service(ds)
    ai_finding = service.upsert({
        'claim_id': int(claim['id']), 'line_id': line_id, 'policy_id': None,
        'policy_rule_id': 0, 'finding_type': 'other', 'finding_code': 'ai_risk',
        'severity': 'warn', 'message': 'AI 建议', 'source': 'ai',
        'suggested_action': 'warn', 'evidence': '{}', 'rule_version': 't',
    }, actor='system')
    # AI 来源必须人工处理
    with pytest.raises(ExpenseError) as exc:
        compliance.resolve_finding(ds, int(ai_finding['id']), 'waive',
                                   reason='ok', actor='ai')
    assert exc.value.code == 'expense_finding_invalid_action'
    # 缺少原因
    with pytest.raises(ExpenseError) as exc2:
        compliance.resolve_finding(ds, int(ai_finding['id']), 'waive',
                                   reason='', actor='human')
    assert exc2.value.code == 'expense_finding_reason_required'
    waived = compliance.resolve_finding(
        ds, int(ai_finding['id']), 'waive', reason='人工确认', actor='human')
    assert waived['status'] == 'waived'
    # 重复同动作幂等
    again = compliance.resolve_finding(
        ds, int(ai_finding['id']), 'waive', reason='人工确认', actor='human')
    assert again['status'] == 'waived'
    # 不同动作在非 open 状态失败
    with pytest.raises(ExpenseError) as exc3:
        compliance.resolve_finding(ds, int(ai_finding['id']), 'reject',
                                   reason='改判', actor='human')
    assert exc3.value.code == 'expense_finding_invalid_action'
    # block 级不可豁免 / 消解
    block = service.upsert({
        'claim_id': int(claim['id']), 'line_id': line_id, 'policy_id': None,
        'policy_rule_id': 0, 'finding_type': 'policy_limit',
        'finding_code': 'block_limit', 'severity': 'block',
        'message': '超限', 'source': 'rule', 'suggested_action': 'return',
        'evidence': '{}', 'rule_version': 't',
    }, actor='system')
    with pytest.raises(ExpenseError) as exc4:
        compliance.resolve_finding(ds, int(block['id']), 'waive',
                                   reason='ok', actor='human')
    assert exc4.value.code == 'expense_finding_block_cannot_waive'

    # 平台通用服务：权限校验 + 模块级投影回调
    ds.execute(
        'CREATE TABLE IF NOT EXISTS demo_findings (id INTEGER PRIMARY KEY '
        'AUTOINCREMENT, tenant_id INTEGER DEFAULT 1, code TEXT, status TEXT, '
        'severity TEXT, reason TEXT, created_at TEXT, updated_at TEXT)')
    ds.commit()
    seen = []
    register_projection('demo_finding', lambda _ds, finding: seen.append(finding['status']))
    demo_service = ReviewFindingService(
        ds, FindingSpec(table='demo_findings', object_type='demo_finding',
                        key_fields=('code',), idempotency_field=None,
                        code_field='code', severity_field='severity',
                        resolved_by_field='reason'),
        permission_map={'waive': 'demo:waive'})
    row = demo_service.upsert({'code': 'D1', 'severity': 'warn'})
    with pytest.raises(Exception) as perm_exc:
        demo_service.resolve(int(row['id']), 'waive', reason='no perm',
                             permissions={'other'})
    assert getattr(perm_exc.value, 'code', '') == 'finding_permission_denied'
    resolved = demo_service.resolve(int(row['id']), 'waive', reason='ok',
                                    permissions={'demo:waive'})
    assert resolved['status'] == 'waived'
    assert seen == ['waived']


# ── PF-10 AI 辅助审核与自动化治理 ─────────────────────────────────────────
def test_pf10_automation_governance_ledger_and_sampling(env):
    ds = env
    ds.execute("UPDATE control_parameter_defs SET default_value = 'full_auto' "
               "WHERE code = 'expense_automation_mode'")
    ds.execute("UPDATE control_parameter_defs SET default_value = '0.8' "
               "WHERE code = 'expense_ai_confidence_threshold'")
    ds.commit()
    gov = AutomationGovernanceService(ds)
    assert gov.get_mode() == 'full_auto'
    assert gov.get_confidence_threshold() == 0.8
    rules = [
        {'rule_code': 'AUTO1', 'rule_type': 'auto_approve', 'limit_amount': 500,
         'params': {}},
        {'rule_code': 'SAMPLE', 'rule_type': 'audit_sampling_rate',
         'params': {'rate': 0.1}},
    ]
    claim = {
        'id': 1, 'status': 'submitted', 'total_claimed_amount': 100,
        'policy_snapshot': json.dumps({'rules': rules}),
    }
    automation = ai_review.evaluate_automation(ds, claim, findings=[],
                                               random_value=0.05)
    assert automation['decision'] == 'auto_approve_with_audit'
    assert automation['sampled'] is True
    assert any(hit['rule_type'] == 'audit_sampling_rate'
               for hit in automation['rule_hits'])
    # 不使用 random_value，而注入可复现随机源
    automation2 = ai_review.evaluate_automation(
        ds, claim, findings=[], random_source=lambda: 0.5)
    assert automation2['sampled'] is False
    assert automation2['decision'] == 'auto_approve'

    payload = gov.record_decision(
        object_id=1, result=automation, sampled=True,
        input_snapshot=automation['input_snapshot'],
        rule_hits=automation['rule_hits'], actor='automation')
    assert payload['sampled'] is True
    decisions = gov.list_decisions(1)
    assert len(decisions) == 1
    assert decisions[0]['input_snapshot']['finding_codes'] == []
    assert decisions[0]['rule_hits']
    view = gov.rebuild_decision_view(1)
    assert view['decision'] == 'auto_approve_with_audit'
    assert view['sampled'] is True
    assert view['decisions'] == 1
    audit_row = fetch_one(
        ds, "SELECT new_value FROM audit_logs WHERE action = 'automation_auto_approve' "
            "ORDER BY id DESC LIMIT 1")
    assert audit_row and '"sampled": true' in audit_row['new_value']


def test_pf10_ai_suggestions_do_not_mutate_business_state(env):
    ds = env
    claim = _claim(ds)
    before = fetch_one(ds, 'SELECT * FROM expense_claims WHERE id = ?',
                       (int(claim['id']),))
    ai_review.suggest_claim_review(ds, int(claim['id']), actor=ACTOR_EMP)
    after = fetch_one(ds, 'SELECT * FROM expense_claims WHERE id = ?',
                      (int(claim['id']),))
    assert after['status'] == before['status']
    assert after['total_claimed_amount'] == before['total_claimed_amount']


# ── PF-11 外部票据 / OCR / 验真适配 ───────────────────────────────────────
class _FakeProvider:
    provider_id = 'fake_ocr'

    def __init__(self):
        self.calls = []

    def verify(self, attachment_id, verification_type, options=None):
        self.calls.append((attachment_id, verification_type, dict(options or {})))
        return VerificationResult(
            result='passed',
            fields={'invoice_code': 'INV-001', 'invoice_no': '0001',
                    'provider': self.provider_id},
            raw_result={'ok': True}, provider=self.provider_id)


def test_pf11_verification_adapter_idempotent_and_generic_bo(env):
    ds = env
    provider = _FakeProvider()
    register_provider(provider)
    ds.execute(
        'CREATE TABLE IF NOT EXISTS demo_verifications (id INTEGER PRIMARY KEY '
        'AUTOINCREMENT, tenant_id INTEGER DEFAULT 1, attachment_id INTEGER, '
        'verification_type TEXT, provider TEXT, result TEXT, result_json TEXT, '
        'document_fingerprint TEXT, created_at TEXT, updated_at TEXT)')
    ds.commit()
    first = verify_and_store(ds, 'fake_ocr', table='demo_verifications',
                             attachment_id=1, verification_type='authenticity')
    assert first['created'] is True
    assert first['record']['result'] == 'passed'
    assert first['record']['document_fingerprint']
    second = verify_and_store(ds, 'fake_ocr', table='demo_verifications',
                              attachment_id=1, verification_type='authenticity')
    assert second['created'] is False
    assert int(second['record']['id']) == int(first['record']['id'])
    assert len(provider.calls) == 2
    generic = VerificationService(ds, table='demo_verifications')
    duplicates = generic.find_duplicate_passed(
        first['record']['document_fingerprint'],
        exclude_id=first['record']['id'])
    assert duplicates == []

    # 费控验真：provider_id 透传、结果幂等、不复制抽取原文
    claim = _claim(ds)
    line_id = int(claim['lines'][0]['id'])
    result = document_svc.upsert_verification(ds, {
        'attachment_id': 1, 'claim_id': int(claim['id']), 'line_id': line_id,
        'verification_type': 'authenticity', 'document_type': 'receipt',
        'provider_id': 'fake_ocr',
    }, actor=ACTOR_EMP)
    assert result['created'] is True
    assert result['verification']['result'] == 'passed'
    assert result['verification']['invoice_code'] == 'INV-001'
    again = document_svc.upsert_verification(ds, {
        'attachment_id': 1, 'claim_id': int(claim['id']), 'line_id': line_id,
        'verification_type': 'authenticity', 'document_type': 'receipt',
        'provider_id': 'fake_ocr',
    }, actor=ACTOR_EMP)
    assert again['created'] is False
    assert int(again['verification']['id']) == int(result['verification']['id'])


# ── PF-12 数据范围解析 ─────────────────────────────────────────────────────
def test_pf12_data_scope_resolver_manager_org_and_team_summary(env):
    ds = env
    seed_employee(ds, employee_id=22, name='经理', user_id=2, party_id=102)
    seed_employee(ds, employee_id=23, name='下属', user_id=3, party_id=103,
                  manager_employee_id=22)
    seed_employee(ds, employee_id=24, name='总监', user_id=4, party_id=104,
                  manager_employee_id=None)
    set_manager(ds, employee_id=22, manager_employee_id=24)
    set_manager(ds, employee_id=21, manager_employee_id=22)
    assert resolve_actor_employee_id(ds, {'user_id': 1}) == 21
    assert resolve_actor_employee_id(ds, {'employee_id': 22}) == 22
    assert manager_chain(ds, 21) == [22, 24]
    assert visible_employee_ids(ds, manager_employee_id=22) == {21, 22, 23}
    summary = svc.team_summary(ds, manager_employee_id=22)
    assert summary['totals']['claim_count'] == 0
    assert isinstance(summary['by_employee'], list)


# ── PF-13 迁移元数据种子 helper ────────────────────────────────────────────
def test_pf13_seed_helper_migrate_verify_rollback_idempotent(tmp_path):
    from meta.migrations import _seed_helper as seed

    from meta.tests import test_db_support as _tds

    conn = _tds.new_compat_conn('seed_demo.db', tmp_path=tmp_path)
    conn.executescript("""
        CREATE TABLE enum_types (id TEXT PRIMARY KEY, name TEXT, category TEXT,
            mutability TEXT, dimension_schema TEXT, description TEXT, created_at TEXT);
        CREATE TABLE enum_values (id INTEGER PRIMARY KEY AUTOINCREMENT,
            enum_type_id TEXT, code TEXT, name TEXT, name_en TEXT,
            sort_order INTEGER, is_active INTEGER, is_system INTEGER, created_at TEXT);
        CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE, name TEXT);
        CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_by TEXT, updated_by TEXT, code TEXT, name TEXT, domain TEXT,
            value_type TEXT, enum_type_id TEXT, target_bo TEXT, default_value TEXT,
            description TEXT, status TEXT, created_at TEXT, updated_at TEXT,
            tolerance_direction TEXT, tolerance_basis TEXT, tenant_id INTEGER, uid TEXT);
        CREATE TABLE menus (id INTEGER PRIMARY KEY AUTOINCREMENT,
            menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT, page_type TEXT,
            object_types TEXT, primary_object_type TEXT, required_permissions TEXT,
            parent_menu TEXT, icon TEXT, description TEXT, sort_order INTEGER,
            is_active INTEGER, show_in_sidebar INTEGER, auto_generated INTEGER);
        CREATE TABLE menu_permissions (id INTEGER PRIMARY KEY AUTOINCREMENT,
            menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT,
            required_permissions TEXT, parent_menu TEXT, icon TEXT,
            sort_order INTEGER, is_active INTEGER);
    """)
    enums = [('demo_status', '演示状态', [('draft', '草稿', 'Draft'),
                                          ('active', '生效', 'Active')])]
    permissions = [('demo_bo:create', '演示-新建'), ('demo_bo:read', '演示-查看')]
    params = [('demo_switch', '演示开关', 'string', 'on', '演示')]
    menus = [{
        'menu_code': 'demo-menus', 'menu_name': '演示菜单',
        'menu_path': '/demo/menus', 'page_type': 'custom_page',
        'object_types': '[]', 'primary_object_type': None,
        'required_permissions': '["demo_bo:read"]',
    }]

    def _apply():
        seed.ensure_enum_types(conn, enums)
        seed.ensure_permissions(conn, permissions)
        seed.ensure_control_params(conn, params, tenant_id=1)
        seed.ensure_menu(conn, menus, group_code='demo-group')
        assert seed.verify_enum_types(conn, enums) == []
        assert seed.verify_permissions(conn, [c for c, _n in permissions]) == []
        assert seed.verify_control_params(conn, params, tenant_id=1) == []
        assert seed.verify_menu(conn, menus, group_code='demo-group') == []

    _apply()
    _apply()  # 幂等
    assert conn.execute('SELECT COUNT(*) FROM enum_values').fetchone()[0] == 2
    assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] == 2
    seed.delete_menu(conn, menus)
    seed.delete_permissions(conn, [c for c, _n in permissions])
    seed.delete_control_params(conn, params, tenant_id=1)
    seed.delete_enum_types(conn, enums)
    assert seed.verify_enum_types(conn, enums)
    assert seed.verify_permissions(conn, [c for c, _n in permissions])
    assert seed.verify_control_params(conn, params, tenant_id=1)
    assert seed.verify_menu(conn, menus, group_code='demo-group')
    _apply()  # rollback 后可重新迁移
    conn.commit()
    conn.close()


def test_pf13_yaml_control_parameters_are_covered_by_migration_seed():
    from meta.migrations import v603__finance_expense_control_metadata as v603
    from meta.migrations import v604__finance_expense_p1_metadata as v604

    from meta.migrations import v608__finance_expense_seed_sync as v608
    migration_codes = {item[0] for item in
                       tuple(v603.CONTROL_PARAMETERS) + tuple(v604.CONTROL_PARAMETERS)
                       + tuple(v608.CONTROL_PARAMETERS)}
    yaml_codes = set()
    for path in sorted((ROOT / 'meta' / 'schemas').glob('expense_*.yaml')):
        doc = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        for item in ((doc.get('seeds') or {}).get('control_parameters') or []):
            if item.get('code'):
                yaml_codes.add(item['code'])
    assert yaml_codes, 'expense YAML 未声明任何控制参数'
    assert yaml_codes <= migration_codes, (
        'YAML 控制参数未进入迁移种子: %s' % sorted(yaml_codes - migration_codes))


# ── PF-17 元数据声明覆盖 / 动作鉴权 / 生成产物 ─────────────────────────────
def test_pf17_budget_action_runtime_and_action_registry_auth():
    raw = yaml.safe_load(
        (ROOT / 'meta' / 'schemas' / 'expense_budget.yaml').read_text(encoding='utf-8'))
    refs = {item['action_ref']: item for item in raw.get('action_runtime') or []}
    for ref in ('expense_budget.create', 'expense_budget.update',
                'expense_budget.delete', 'expense_budget.activate',
                'expense_budget.close'):
        assert ref in refs, '预算 YAML 缺少 action_runtime: %s' % ref
        assert refs[ref]['handler'].startswith('meta.services.expense_budget_service:')
    assert declared_action_permission('expense_budget.close') == 'expense_budget:update'
    assert declared_action_permission('expense_claim.approve') == 'expense_claim:approve'
    api_source = (ROOT / 'meta' / 'api' / 'expense_api.py').read_text(encoding='utf-8')
    assert "@require_action_permission('expense_budget.close')" in api_source
    assert "@require_action_permission('expense_budget.activate')" in api_source
    assert "require_permission('expense_budget:update')\n@_handle\ndef post_budget_close" \
        not in api_source
    # handler 可从 action_runtime 执行
    assert callable(budget_svc.close_budget_handler)
    assert callable(budget_svc.activate_budget_handler)


def test_pf17_generated_expense_ui_metadata_matches_yaml():
    import importlib.util

    generator_path = ROOT / 'meta' / 'tools' / 'gen_expense_ui_config.py'
    spec = importlib.util.spec_from_file_location('gen_expense_ui_config', generator_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules['gen_expense_ui_config'] = module
    spec.loader.exec_module(module)
    expected = module.build_metadata()
    artifact = json.loads(
        (ROOT / 'src' / 'generated' / 'expenseViewMetadata.json')
        .read_text(encoding='utf-8'))
    assert artifact == expected
    budget = artifact.get('expense_budget') or {}
    assert budget['field_labels']['budget_code'] == '预算编码'
    assert budget['enum_options']['status']['active'] == '生效中'
    action_ids = [item['id'] for item in
                  budget['ui_view_config']['list']['actions']]
    assert {'create', 'edit', 'activate', 'close', 'delete'} <= set(action_ids)
    assert budget['action_permissions']['expense_budget.close'] == 'expense_budget:update'
    # 路由静态声明与 v604 菜单路径保持一致（单一来源校验）
    router_source = (ROOT / 'src' / 'router' / 'modules' / 'business.js').read_text(
        encoding='utf-8')
    generated_routes = (ROOT / 'src' / 'generated' / 'expenseRoutes.js').read_text(
        encoding='utf-8')
    assert '/finance/expense-budgets' in generated_routes
    assert "from '@/generated/expenseRoutes.js'" in router_source
