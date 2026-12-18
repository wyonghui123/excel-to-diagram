# -*- coding: utf-8 -*-
"""费控单一事实（SSOT）契约测试（§18）。"""
import glob
import os
import re
from pathlib import Path

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[4]
SERVICES = ROOT / 'meta' / 'services'
SCHEMAS = ROOT / 'meta' / 'schemas'


def _read(path):
    return Path(path).read_text(encoding='utf-8')


def test_expense_schemas_have_no_state_transition_rules():
    import yaml
    for path in sorted(SCHEMAS.glob('expense_*.yaml')):
        doc = yaml.safe_load(_read(path)) or {}
        rules = [r for r in (doc.get('rules') or []) if isinstance(r, dict)
                 and str(r.get('type') or r.get('rule_type')) == 'state_transition']
        assert not rules, '%s 仍存在 rules[state_transition] 双声明' % path.name


def test_no_service_local_state_whitelists():
    for path in sorted(SERVICES.glob('expense_*.py')):
        text = _read(path)
        assert 'EDITABLE_STATUSES' not in text, '%s 仍含本地可编辑状态表' % path.name
        assert 'allowed_from' not in text, '%s 仍使用 allowed_from 白名单' % path.name


def test_projection_functions_only_implemented_in_projection_service():
    pattern = re.compile(r'^def (recalculate_claim_totals|recompute_claim_totals|'
                         r'reproject_claim_projections)\b', re.M)
    owners = []
    for path in sorted(SERVICES.glob('expense_*.py')):
        if pattern.search(_read(path)):
            owners.append(path.name)
    assert owners == ['expense_projection_service.py'], owners


def test_no_direct_audit_logs_writes_or_audit_service_instantiation():
    forbidden = re.compile(
        r'(INSERT\s+INTO\s+audit_logs|UPDATE\s+audit_logs|DELETE\s+FROM\s+audit_logs|'
        r'AuditService\s*\()', re.I)
    targets = list(SERVICES.glob('expense_*.py')) + [
        SERVICES / 'verification_adapter.py',
        SERVICES / 'automation_governance_service.py',
    ]
    offenders = []
    for path in targets:
        if not path.exists():
            continue
        if forbidden.search(_read(path)):
            offenders.append(path.name)
    assert not offenders, '禁止直写审计: %s' % offenders


def test_derived_columns_not_written_outside_projection_service():
    derived = ('total_claimed_amount', 'total_approved_amount', 'net_payable_amount',
               'approval_status', 'audit_status', 'receipt_status', 'policy_status')
    pattern = re.compile(
        r'update_row\([^\n]*(%s)' % '|'.join(derived))
    offenders = []
    for path in sorted(SERVICES.glob('expense_*.py')):
        if path.name == 'expense_projection_service.py':
            continue
        for match in pattern.finditer(_read(path)):
            offenders.append('%s:%s' % (path.name, match.group(1)))
    assert not offenders, '派生列只允许投影服务写入: %s' % offenders


def test_expense_route_bindings_and_generated_artifacts_are_consistent():
    from meta.tools.check_expense_route_bindings import check_bindings
    result = check_bindings()
    assert result['issues'] == [], result['issues']

    from meta.tools import gen_expense_ui_config as gen
    assert gen.main(['--check']) == 0


def test_expense_permission_authority_covers_seeds_and_action_runtime():
    from meta.tools.check_expense_route_bindings import load_schema_index
    index = load_schema_index()
    assert index['seed_permissions'] <= index['permissions']


def test_ai_tool_policy_references_are_valid():
    from meta.core.ai_tool_registry import load_tool_policy
    policy = load_tool_policy()
    assert policy['default_deny'] is True
    for tool_id, tool in policy['tools'].items():
        if tool['type'] in ('write', 'execute'):
            assert tool['ai_allowed'] is False, tool_id


def test_all_expense_state_graphs_build_from_transitions():
    import yaml
    from meta.core.transition_engine import build_state_graph
    for path in sorted(SCHEMAS.glob('expense_*.yaml')):
        doc = yaml.safe_load(_read(path)) or {}
        if not doc.get('transitions'):
            continue
        graph = build_state_graph(doc['id'], use_cache=False)
        assert graph is not None
        assert graph.source == 'transitions'
        assert set(graph.editable_states) <= set(graph.states)
