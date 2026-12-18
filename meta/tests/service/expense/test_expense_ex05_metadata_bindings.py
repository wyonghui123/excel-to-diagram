# -*- coding: utf-8 -*-
"""EX-05 权限/菜单/路由单源：声明绑定、生成物一致、无手写映射。"""
import json
import os
from pathlib import Path

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[4]


def test_every_expense_route_has_declared_permission_binding_or_waiver():
    from meta.tools.check_expense_route_bindings import check_bindings
    result = check_bindings()
    assert result['endpoints'] > 0
    assert result['issues'] == [], result['issues']


def test_generated_artifacts_match_yaml_and_route_components_exist():
    from meta.tools import gen_expense_ui_config as gen
    assert gen.main(['--check']) == 0

    menus = json.loads((ROOT / 'meta/generated/expense_menus.json').read_text(
        encoding='utf-8'))
    yaml_menus = []
    for path in sorted((ROOT / 'meta/schemas').glob('expense_*.yaml')):
        doc = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        for item in (doc.get('seeds') or {}).get('menus') or []:
            yaml_menus.append(item['menu_code'])
    assert sorted(m['menu_code'] for m in menus['menus']) == sorted(yaml_menus)

    routes_js = (ROOT / 'src/generated/expenseRoutes.js').read_text(encoding='utf-8')
    assert 'AUTO-GENERATED' in routes_js
    for menu in menus['menus']:
        assert menu['menu_path'] in routes_js
        assert menu['menu_code'] != ''


def test_business_and_self_service_routes_import_generated_routes():
    business = (ROOT / 'src/router/modules/business.js').read_text(encoding='utf-8')
    self_service = (ROOT / 'src/router/modules/selfService.js').read_text(
        encoding='utf-8')
    assert "from '@/generated/expenseRoutes.js'" in business
    assert "from '@/generated/expenseRoutes.js'" in self_service
    assert 'expenseRoutes' in business and 'expenseRoutes' in self_service


def test_budgets_view_has_no_manual_action_permission_tables():
    text = (ROOT / 'src/views/expense/ExpenseBudgetsView.vue').read_text(
        encoding='utf-8')
    assert 'function actionPermissionKey' not in text
    assert 'const testIds = {' not in text
    assert ':data-permission="ACTION_PERMS[' not in text


def test_approval_metadata_and_route_declarations_present():
    for name in ('expense_claim', 'expense_request', 'expense_advance'):
        doc = yaml.safe_load((ROOT / ('meta/schemas/%s.yaml' % name)).read_text(
            encoding='utf-8'))
        approval = doc.get('approval') or {}
        assert approval.get('decision_actions'), name
        assert approval.get('approve_permission') in (
            (doc.get('authorization') or {}).get('permissions') or {}).values(), name
    for name in ('expense_claim', 'expense_policy', 'expense_payment',
                 'expense_budget'):
        doc = yaml.safe_load((ROOT / ('meta/schemas/%s.yaml' % name)).read_text(
            encoding='utf-8'))
        route = (doc.get('ui_view_config') or {}).get('route') or {}
        assert route.get('component'), name
        assert (doc.get('seeds') or {}).get('menus'), name
        relative = route['component']
        if relative.startswith('@/'):
            relative = 'src/' + relative[2:]
        component_path = ROOT / relative
        assert component_path.exists(), component_path


def test_route_waivers_have_no_permission_values():
    from meta.tools.check_expense_route_bindings import (
        ALLOWED_WAIVER_KEYS, load_waivers)
    for waiver in load_waivers():
        assert set(waiver) <= ALLOWED_WAIVER_KEYS
