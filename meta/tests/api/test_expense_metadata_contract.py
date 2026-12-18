# -*- coding: utf-8 -*-
"""[财务费控 P0] 元数据契约测试（§4.17.6 门禁）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §4.17 / §12
覆盖 8 个 P0 对象 YAML 的必备键、states↔enum_values、relations、规范权限、
action_runtime、ui_view_config、索引限制，以及与生成 SQL/迁移种子的一致性。
"""
import os
import re
from pathlib import Path

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
SCHEMA_DIR = ROOT / 'meta' / 'schemas'

P0_OBJECTS = {
    'expense_category': 'expense_category.yaml',
    'expense_policy': 'expense_policy.yaml',
    'expense_policy_rule': 'expense_policy_rule.yaml',
    'expense_claim': 'expense_claim.yaml',
    'expense_claim_line': 'expense_claim_line.yaml',
    'expense_claim_allocation': 'expense_claim_allocation.yaml',
    'expense_compliance_finding': 'expense_compliance_finding.yaml',
    'expense_payment': 'expense_payment.yaml',
}

P1_OBJECTS = {
    'expense_request': 'expense_request.yaml',
    'expense_advance': 'expense_advance.yaml',
    'expense_advance_application': 'expense_advance_application.yaml',
    'expense_corporate_card': 'expense_corporate_card.yaml',
    'expense_card_transaction': 'expense_card_transaction.yaml',
    'expense_budget': 'expense_budget.yaml',
    'expense_document_verification': 'expense_document_verification.yaml',
}

ALL_OBJECTS = {**P0_OBJECTS, **P1_OBJECTS}

REQUIRED_TOP_KEYS = (
    'id', 'name', 'table_name', 'display_name_field', 'aspects', 'tenancy',
    'semantics', 'fields', 'relations', 'seeds', 'ui_view_config', 'indexes',
    'audit', 'deletion_policy',
)

STATE_OBJECTS = {
    'expense_policy': ('draft', 'active', 'retired'),
    'expense_claim': ('draft', 'submitted', 'pending_approval', 'audit_pending',
                      'approved', 'ready_for_payment', 'paid', 'closed',
                      'returned', 'rejected', 'withdrawn', 'cancelled'),
    'expense_payment': ('pending', 'exported', 'paid', 'failed', 'cancelled'),
    'expense_request': ('draft', 'submitted', 'pending_approval', 'approved',
                        'rejected', 'withdrawn', 'closed', 'cancelled'),
    'expense_advance': ('draft', 'submitted', 'pending_approval', 'approved',
                        'rejected', 'paid', 'partially_settled', 'settled',
                        'cancelled'),
    'expense_budget': ('draft', 'active', 'closed'),
    'expense_card_transaction': ('imported', 'matched', 'claimed', 'ignored',
                                 'disputed', 'reversed'),
}

EXPECTED_CUSTOM_ACTIONS = {
    'expense_policy': ('expense_policy:activate', 'expense_policy:retire'),
    'expense_claim': (
        'expense_claim:submit', 'expense_claim:withdraw', 'expense_claim:approve',
        'expense_claim:return', 'expense_claim:reject', 'expense_claim:audit',
        'expense_claim:recheck', 'expense_claim:ai_review',
    ),
    'expense_payment': ('expense_payment:export', 'expense_payment:receipt'),
    'expense_request': (
        'expense_request:submit', 'expense_request:withdraw',
        'expense_request:approve', 'expense_request:reject'),
    'expense_advance': (
        'expense_advance:submit', 'expense_advance:approve',
        'expense_advance:reject', 'expense_advance:pay'),
    'expense_card_transaction': (
        'expense_card_transaction:create', 'expense_card_transaction:update'),
    'expense_document_verification': ('expense_document_verification:create',),
}

REQUIRED_CRUD_ACTIONS = {
    'expense_advance_application': ('create', 'read', 'delete'),
}

_REQUIRED_FIELD_KEYS = ('id', 'db_column', 'type', 'description')
_PERM_RE = re.compile(r'^[A-Za-z0-9_]+:[A-Za-z0-9_]+$')


def _load(name):
    return yaml.safe_load((SCHEMA_DIR / ALL_OBJECTS[name]).read_text(encoding='utf-8'))


def _objects():
    return {name: _load(name) for name in ALL_OBJECTS}


def test_yaml_required_keys_and_tenancy():
    for name, doc in _objects().items():
        for key in REQUIRED_TOP_KEYS:
            assert key in doc, '%s 缺少顶级键 %s' % (name, key)
        assert doc['tenancy'] == 'tenant', '%s tenancy 必须为 tenant' % name
        assert doc['aspects'], '%s 缺少 aspects' % name
        assert doc['seeds'].get('permissions'), '%s 缺少 seeds.permissions' % name
        assert doc['ui_view_config'].get('list'), '%s 缺少 ui_view_config.list' % name
        assert doc['ui_view_config'].get('form'), '%s 缺少 ui_view_config.form' % name
        assert doc['ui_view_config'].get('detail'), '%s 缺少 ui_view_config.detail' % name
        for field in doc['fields']:
            for key in _REQUIRED_FIELD_KEYS:
                assert field.get(key) not in (None, ''), (
                    '%s 字段 %s 缺少 %s' % (name, field.get('id'), key))
            if field.get('enum_values'):
                source = ((field.get('value_help') or {}).get('source') or {})
                assert source.get('type') == 'enum', (
                    '%s.%s 枚举字段缺少 value_help.source.type=enum' % (name, field['id']))
                assert source.get('enum_type_id'), (
                    '%s.%s 枚举字段缺少 enum_type_id' % (name, field['id']))


def test_states_match_status_enum_values():
    for name, expected in STATE_OBJECTS.items():
        doc = _load(name)
        states = doc.get('states') or []
        assert states, '%s 缺少 states 声明' % name
        state_codes = tuple(item['code'] for item in states)
        assert state_codes == expected, '%s states 与规格不一致: %r' % (name, state_codes)
        status = next(f for f in doc['fields'] if f['id'] == 'status')
        enum_codes = tuple(v['value'] for v in status.get('enum_values') or [])
        assert enum_codes == state_codes, (
            '%s status.enum_values 与 states 不一致: %r != %r'
            % (name, enum_codes, state_codes))
        # [EX-01 2026-12-18] transitions 为唯一迁移声明（兼容历史 rules-only）
        transitions = doc.get('transitions') or []
        if transitions:
            edge_states = set()
            for item in transitions:
                edge_states.add(item.get('to'))
                froms = item.get('from') or []
                if isinstance(froms, str):
                    froms = [froms]
                edge_states.update(froms)
            for code in state_codes:
                assert code in edge_states, (
                    '%s 状态 %s 未出现在 transitions 跃迁中' % (name, code))
        else:
            for code in state_codes:
                assert doc.get('rules'), '%s 缺少状态跃迁声明' % name
                assert any(
                    code in (r.get('to_state'),) or code in (r.get('from_states') or [])
                    for r in (doc.get('rules') or [])), (
                    '%s 状态 %s 未出现在 rules 跃迁中' % (name, code))


def test_no_claim_type_or_request_type_duplicate_axis():
    for name, doc in _objects().items():
        ids = {f['id'] for f in doc['fields']}
        assert 'claim_type' not in ids, '%s 不应再声明 claim_type' % name
        assert 'request_type' not in ids, '%s 不应再声明 request_type' % name


def test_claim_document_type_and_claim_children_declared():
    doc = _load('expense_claim')
    assert 'document_type_aspect' in doc['aspects']
    assert 'audit_aspect' in doc['aspects']
    assert doc['document']['number_field'] == 'claim_no'
    assert doc['document']['numbering']['id'] == 'EXP_STD'
    assert doc['document']['numbering']['type_table'] == 'type_definitions'
    assert doc['document']['line_object'] == 'expense_claim_line'
    typical_codes = {t['code'] for t in doc['seeds']['types']}
    assert typical_codes == {
        'EXP_STD', 'EXP_TRAVEL', 'EXP_PER_DIEM', 'EXP_PREPAID', 'EXP_ADVANCE_CLEARING'}
    assert doc['seeds']['numbering']['code'] == 'EXP_STD'
    assert doc['document']['numbering']['id'] in doc['seeds']['numbering']['code']
    assert doc.get('approval', {}).get('table') == 'expense_claims'
    assert doc.get('approval', {}).get('id') == 'approve'
    assert doc.get('org_scope', {}).get('mode') == 'direct'
    assert doc.get('org_scope', {}).get('field') == 'org_id'
    assert doc.get('concurrency', {}).get('strategy') == 'optimistic'

    detail = doc['ui_view_config']['detail']
    children = [c['child_object'] for c in detail.get('child_sections') or []]
    assert children == [
        'expense_claim_line', 'expense_claim_allocation',
        'expense_compliance_finding', 'expense_payment']
    assert detail.get('approval_progress', {}).get('enabled') is True

    policy_fields = {f['id'] for f in doc['fields']}
    for required in (
            'total_claimed_amount', 'total_approved_amount', 'total_short_paid_amount',
            'employee_payable_amount', 'card_issuer_payable_amount',
            'corporate_paid_amount', 'advance_applied_amount',
            'net_payable_amount', 'total_paid_amount', 'policy_snapshot',
            'approval_status'):
        assert required in policy_fields, 'expense_claim 缺字段 %s' % required
        field = next(f for f in doc['fields'] if f['id'] == required)
        assert field.get('semantics', {}).get('readonly_always') is True, (
            'expense_claim.%s 必须 readonly_always' % required)


def test_derived_fields_are_readonly_in_all_objects():
    doc = _load('expense_claim')
    readonly_map = {
        'expense_claim': [
            'status', 'approval_status', 'audit_status', 'total_claimed_amount',
            'total_approved_amount', 'total_short_paid_amount', 'employee_payable_amount',
            'card_issuer_payable_amount', 'corporate_paid_amount', 'advance_applied_amount',
            'net_payable_amount', 'total_paid_amount', 'claim_no', 'policy_snapshot'],
        'expense_claim_line': [
            'claim_amount', 'short_paid_amount', 'exchange_rate', 'receipt_status',
            'policy_status', 'is_receipt_required', 'is_receipt_waived'],
        'expense_payment': ['status'],
    }
    for obj_name, field_ids in readonly_map.items():
        obj = doc if obj_name == 'expense_claim' else _load(obj_name)
        fields = {f['id']: f for f in obj['fields']}
        for fid in field_ids:
            assert fields[fid].get('semantics', {}).get('readonly_always') is True, (
                '%s.%s 必须 readonly_always' % (obj_name, fid))


def test_relations_targets_exist_and_are_well_formed():
    existing = {p.stem for p in SCHEMA_DIR.glob('*.yaml')}
    for name, doc in _objects().items():
        seen_ids = set()
        for rel in doc['relations']:
            assert rel['type'] == 'reference', '%s 关系 %s type 必须 reference' % (name, rel['id'])
            assert rel['target'] in existing, (
                '%s 关系目标不存在: %s' % (name, rel['target']))
            assert rel.get('source_field') and rel.get('target_field')
            assert rel.get('cardinality')
            assert rel['id'] not in seen_ids
            seen_ids.add(rel['id'])
            field_ids = {f['id'] for f in doc['fields']}
            assert rel['source_field'] in field_ids, (
                '%s 关系 %s source_field %s 未在字段中声明'
                % (name, rel['id'], rel['source_field']))


def test_canonical_permissions_and_action_runtime():
    from meta.migrations import v603__finance_expense_control_metadata as v603
    from meta.migrations import v604__finance_expense_p1_metadata as v604

    seeded_p0 = set(v603.PERMISSION_CODES)
    seeded_p1 = set(v604.PERMISSION_CODES)
    seeded = seeded_p0 | seeded_p1
    declared = set()
    for name, doc in _objects().items():
        custom = set()
        for action, code in (doc.get('authorization') or {}).get('permissions', {}).items():
            assert _PERM_RE.match(code), '%s 权限码非 canonical: %s' % (name, code)
            assert code.startswith(name + ':'), (
                '%s 权限码必须以 %s: 为前缀: %s' % (name, name, code))
            declared.add(code)
        for code in doc['seeds']['permissions']:
            assert _PERM_RE.match(code), '%s seeds 权限码非 canonical: %s' % (name, code)
            custom.add(code)
        declared |= custom
        # UI 动作权限
        for action in (doc['ui_view_config']['list'].get('actions') or []):
            if action.get('permission'):
                assert action['permission'] in declared | seeded, (
                    '%s UI 动作权限未声明: %s' % (name, action['permission']))
        # action_runtime
        runtime_actions = {a['action_ref'] for a in (doc.get('action_runtime') or [])}
        runtime_perms = set()
        for action in (doc.get('action_runtime') or []):
            perm = action.get('permission')
            assert perm and _PERM_RE.match(perm), (
                '%s action_runtime %s permission 非法' % (name, action['action_ref']))
            assert perm in declared | seeded, (
                '%s action_runtime 权限未声明: %s' % (name, perm))
            runtime_perms.add(perm)
            assert action.get('handler'), (
                '%s action_runtime %s 缺 handler' % (name, action['action_ref']))
        expected_actions = EXPECTED_CUSTOM_ACTIONS.get(name, ())
        if expected_actions:
            assert runtime_actions, '%s 缺少 action_runtime 声明' % name
        for expected in expected_actions:
            assert expected in runtime_perms, (
                '%s action_runtime 未覆盖权限动作: %s' % (name, expected))
    assert declared == seeded, (
        'YAML 权限声明与迁移 PERMISSION_SEED 不一致: yaml-migration=%r migration-yaml=%r'
        % (sorted(declared - seeded), sorted(seeded - declared)))
    # P0 权限全部在 v603，P1 权限全部在 v604（无交叉漂移）
    for name, doc in _objects().items():
        codes = {c for c in doc['seeds']['permissions']}
        if name in P0_OBJECTS:
            assert codes <= seeded_p0, '%s 权限应全部在 v603: %r' % (
                name, sorted(codes - seeded_p0))
        else:
            assert codes <= seeded_p1, '%s 权限应全部在 v604: %r' % (
                name, sorted(codes - seeded_p1))

    claim = _load('expense_claim')
    approve = next(a for a in claim['action_runtime'] if a['action_ref'] == 'expense_claim.approve')
    assert approve['handler'] == 'meta.services.expense_service:approval_decision_handler'
    assert approve['permission'] == 'expense_claim:approve'

    # 所有 YAML action_runtime handler 模块前缀必须为 expense_*（D14/L1）
    for name, doc in _objects().items():
        for action in doc.get('action_runtime') or []:
            mod = action['handler'].split(':', 1)[0]
            assert mod.startswith('meta.services.expense_'), (
                '%s handler 模块不在 D14 域: %s' % (name, mod))


def test_migration_seed_permissions_cover_standard_crud_and_custom():
    from meta.migrations import v603__finance_expense_control_metadata as v603
    from meta.migrations import v604__finance_expense_p1_metadata as v604

    seeded_p0 = set(v603.PERMISSION_CODES)
    seeded_p1 = set(v604.PERMISSION_CODES)
    for name in P0_OBJECTS:
        for action in REQUIRED_CRUD_ACTIONS.get(name, ('create', 'read', 'update', 'delete')):
            assert '%s:%s' % (name, action) in seeded_p0, (
                'v603 缺少标准 CRUD 权限: %s:%s' % (name, action))
    for name in P1_OBJECTS:
        for action in REQUIRED_CRUD_ACTIONS.get(name, ('create', 'read', 'update', 'delete')):
            assert '%s:%s' % (name, action) in seeded_p1, (
                'v604 缺少标准 CRUD 权限: %s:%s' % (name, action))


def test_indexes_are_standard_only():
    from meta.migrations import v603__finance_expense_control_metadata as v603
    from meta.migrations import v604__finance_expense_p1_metadata as v604

    for statement in tuple(v603.INDEX_SQLS) + tuple(v604.INDEX_SQLS):
        upper = statement.upper()
        assert ' WHERE ' not in upper, '不允许部分索引: %s' % statement
        # 索引列必须是简单列清单（不得含表达式括号嵌套）
        cols_part = statement.split(' ON ', 1)[1]
        cols = cols_part[cols_part.index('(') + 1:cols_part.rindex(')')]
        assert '(' not in cols and ')' not in cols, '不允许表达式索引: %s' % statement
    for name, doc in _objects().items():
        for idx in doc.get('indexes') or []:
            assert '+' not in str(idx.get('fields')), '%s 表达式索引不允许' % name


def test_enum_type_ids_referenced_exist_in_migration():
    from meta.migrations import v603__finance_expense_control_metadata as v603
    from meta.migrations import v604__finance_expense_p1_metadata as v604

    enum_map = {}
    for enum_type_id, _name, values in list(v603.NEW_ENUMS) + list(v604.NEW_ENUMS):
        enum_map[enum_type_id] = {c for c, _n, _e in values}
    for name, doc in _objects().items():
        for field in doc['fields']:
            source = ((field.get('value_help') or {}).get('source') or {})
            if source.get('type') == 'enum':
                enum_id = source.get('enum_type_id')
                assert enum_id in enum_map, (
                    '%s.%s 引用未注册枚举: %s' % (name, field['id'], enum_id))
                db_values = enum_map[enum_id]
                yaml_values = {v['value'] for v in field.get('enum_values') or []}
                assert yaml_values == db_values, (
                    '%s.%s 枚举值与迁移不一致: %r != %r'
                    % (name, field['id'], sorted(yaml_values), sorted(db_values)))


def _normalize_ddl(sql):
    return re.sub(r'\s+', ' ', sql.strip()).replace('INTEGER PRIMARY KEY AUTOINCREMENT',
                                                    'INTEGER PRIMARY KEY')


def test_migration_ddl_matches_generated_schema():
    from meta.migrations import v603__finance_expense_control_metadata as v603
    from meta.migrations import v604__finance_expense_p1_metadata as v604

    generated = (SCHEMA_DIR / 'generated_schema.sql').read_text(encoding='utf-8')
    for migration in (v603, v604):
        for table in migration.TABLE_NAMES:
            match = re.search(
                r'CREATE TABLE IF NOT EXISTS %s \(.*?\n\)' % table, generated, re.S)
            assert match, 'generated_schema.sql 缺少表 %s' % table
            expected = _normalize_ddl(
                match.group(0).replace('INTEGER PRIMARY KEY AUTOINCREMENT',
                                       'INTEGER PRIMARY KEY'))
            actual = _normalize_ddl(migration.TABLE_DDL[table])
            assert actual == expected, '迁移 DDL 与生成 SQL 漂移: %s' % table
    for idx in (
            'uq_expense_category_code', 'uq_expense_policy_code',
            'uq_expense_policy_rule_code', 'uq_expense_claim_no',
            'uq_expense_claim_line_no', 'uq_expense_claim_allocation_seq',
            'uq_expense_finding_idem', 'uq_expense_payment_no',
            'uq_expense_request_no', 'uq_expense_advance_no',
            'uq_expense_advance_application', 'uq_expense_corporate_card_ref',
            'uq_expense_card_txn_ref', 'uq_expense_budget_code',
            'uq_expense_doc_verification_idem'):
        assert idx in generated, 'generated_schema.sql 缺索引 %s' % idx


def test_generated_tenant_and_uid_artifacts_include_expense_tables():
    tenant_src = (ROOT / 'meta' / 'core' / 'tenant_tables_generated.py').read_text(encoding='utf-8')
    for table in (
            'expense_categories', 'expense_policies', 'expense_policy_rules',
            'expense_claims', 'expense_claim_lines', 'expense_claim_allocations',
            'expense_compliance_findings', 'expense_payments',
            'expense_requests', 'expense_advances', 'expense_advance_applications',
            'expense_corporate_cards', 'expense_card_transactions',
            'expense_budgets', 'expense_document_verifications'):
        assert table in tenant_src, 'tenant_tables_generated.py 缺表 %s' % table
    uid_src = (ROOT / 'meta' / 'uid_type_codes.yaml').read_text(encoding='utf-8')
    assert 'expense_claims' in uid_src
    assert 'expense_payments' in uid_src
    assert 'expense_requests' in uid_src
    assert 'expense_advances' in uid_src


def test_layering_baseline_registers_expense_domain():
    import json

    baseline = json.loads(
        (ROOT / 'meta' / 'tests' / 'layering_baseline.json').read_text(encoding='utf-8'))
    domains = baseline['domains']
    d14 = domains['definitions']['D14']
    assert d14['name'] == '财务与费控'
    assert '^expense_' in d14['module_patterns']
    assert '^expense_' in d14['schema_patterns']
    assert 'D14' in domains['order']
    prefix = domains['prefix_registry']['expense']
    assert prefix['domain'] == 'D14'
    assert prefix['layer'] == 'L1'
    assert baseline['domain_layer_alignment']['allowed_layers']['D14'] == ['L1']
    assert '^expense_' in baseline['layers']['definitions']['L1']['module_patterns']
