# -*- coding: utf-8 -*-
"""M10c 规则运营能力（测试场景 / CSV 导入导出 / where-used / diff）单测。"""
from __future__ import annotations

import pytest

from meta.services.rule_ops_service import (
    ENTRY_CSV_COLUMNS,
    RULE_OPS_CSV_FORMULA_FORBIDDEN,
    RULE_OPS_CSV_INVALID,
    RULE_OPS_NOT_FOUND,
    RULE_OPS_PERMISSION_DENIED,
    RULE_OPS_TARGET_INVALID,
    RuleOpsError,
    RuleOpsService,
    csv_columns,
    export_entries_csv,
    parse_entries_csv,
)
from meta.tests.factories.rule_ops_factory import (
    draft_table_id,
    entry_output,
    init_rule_ops_db,
    insert_approval_policy_ref,
    insert_custom_field,
    insert_decision_definition,
    insert_decision_dependency,
    insert_decision_table,
    insert_decision_variant,
    make_sqlite_data_source,
    status_counts,
)

VALID_OUTPUT = {
    'severity': 'error', 'message': '超过限额',
    'disposition': 'block', 'code': 'LIMIT_EXCEEDED',
}


def _seed_db(tmp_path):
    db_path = tmp_path / 'm10c.db'
    conn = init_rule_ops_db(db_path)
    ds = make_sqlite_data_source(db_path)
    return conn, ds


def _entry(seq, condition, output=None, enabled=1):
    return {'seq': seq, 'condition': condition,
            'output': output if output is not None else VALID_OUTPUT,
            'enabled': enabled}


def test_m10c_csv_columns_derived_and_roundtrip_formula_guard():
    columns = csv_columns()
    assert [item['column'] for item in columns] == list(ENTRY_CSV_COLUMNS)
    assert all(item['label'] for item in columns)
    entries = [
        {'seq': 1, 'condition_json': {'field': 'amount', 'op': 'ge', 'value': 100},
         'output_json': VALID_OUTPUT, 'enabled': 1, 'effective_from': None,
         'effective_to': None},
        {'seq': 2, 'condition_json': True, 'output_json': VALID_OUTPUT,
         'enabled': 0, 'effective_from': '2026-01-01', 'effective_to': None},
    ]
    csv_text = export_entries_csv(entries)
    parsed, errors = parse_entries_csv(csv_text)
    assert errors == []
    assert [item['seq'] for item in parsed] == [1, 2]
    assert parsed[0]['condition_json'] == entries[0]['condition_json']
    assert parsed[1]['enabled'] is False
    assert parsed[1]['effective_from'] == '2026-01-01'

    formula_csv = csv_text.replace('2026-01-01', '=SUM(A1)')
    _, formula_errors = parse_entries_csv(formula_csv)
    assert any(err['code'] == RULE_OPS_CSV_FORMULA_FORBIDDEN
               for err in formula_errors)

    bad_header = csv_text.replace('condition_json', 'condition')
    _, header_errors = parse_entries_csv(bad_header)
    assert header_errors and header_errors[0]['code'] == RULE_OPS_CSV_INVALID

    bad_json_csv = csv_text.replace('{', '{bad', 1)
    _, json_errors = parse_entries_csv(bad_json_csv)
    assert any(err['code'] == RULE_OPS_CSV_INVALID for err in json_errors)


def test_m10c_import_dry_run_and_writes_draft_only(tmp_path):
    conn, ds = _seed_db(tmp_path)
    try:
        insert_custom_field(conn)
        insert_decision_table(
            conn, table_id=1, status='active', version='v1',
            entries=[_entry(1, {'field': 'cf_cost', 'op': 'ge', 'value': 1000})])
        svc = RuleOpsService(ds, tenant_id=1, roles={'rule_admin'}, actor='tester')
        exported = svc.export_table_csv('expense_limit_check')
        assert exported['ok'] and exported['entry_count'] == 1
        assert exported['columns'] == csv_columns()
        csv_text = exported['csv'].replace('LIMIT_EXCEEDED', 'BIG_LIMIT')

        preview = svc.import_entries_to_draft(
            'expense_limit_check', csv_text, dry_run=True)
        assert preview['ok'] and preview['written'] is False
        assert preview['changed'] is True
        assert preview['diff']['modified']
        assert status_counts(conn, 'expense_limit_check') == {'active': 1}

        written = svc.import_entries_to_draft(
            'expense_limit_check', csv_text, expected_hash=preview['hash'])
        assert written['ok'] and written['written'] is True
        assert status_counts(conn, 'expense_limit_check') == {
            'active': 1, 'draft': 1}
        assert 'LIMIT_EXCEEDED' in entry_output(conn, 1)
        draft_id = draft_table_id(conn, 'expense_limit_check')
        assert draft_id is not None
        assert 'BIG_LIMIT' in entry_output(conn, draft_id)

        mismatch = svc.import_entries_to_draft(
            'expense_limit_check', csv_text, expected_hash='not-the-hash')
        assert mismatch['ok'] is False
        assert mismatch['errors'][0]['code'] == 'RULE_OPS_HASH_MISMATCH'

        invalid_fact_csv = csv_text.replace('cf_cost', 'unknown_fact')
        failed = svc.import_entries_to_draft(
            'expense_limit_check', invalid_fact_csv)
        assert failed['ok'] is False and failed['written'] is False
        assert failed['errors'][0]['code'] == 'RULE_OPS_VALIDATION_FAILED'

        viewer = RuleOpsService(ds, tenant_id=1, roles={'viewer'})
        with pytest.raises(RuleOpsError) as exc:
            viewer.import_entries_to_draft('expense_limit_check', csv_text)
        assert exc.value.code == RULE_OPS_PERMISSION_DENIED
        assert any(e['event'] == 'table.import' and e['action'] == 'IMPORT'
                   for e in svc.audit_events)
    finally:
        conn.close()


def test_m10c_scenarios_save_run_and_tenant_isolation(tmp_path):
    conn, ds = _seed_db(tmp_path)
    try:
        insert_custom_field(conn)
        insert_decision_table(
            conn, table_id=1, status='active', version='v1',
            entries=[_entry(1, {'field': 'cf_cost', 'op': 'ge', 'value': 1000})])
        svc = RuleOpsService(ds, tenant_id=1, roles={'rule_admin'})
        case = svc.save_scenario(
            'expense_limit_check', '超限场景', {'cf_cost': 1200},
            context={'currency': 'CNY'})
        assert case['case_id']
        saved = svc.list_scenarios('expense_limit_check')
        assert saved[0]['record'] == {'cf_cost': 1200}
        result = svc.run_scenario(
            'expense_limit_check', case_id=case['case_id'], config_mode='baseline')
        assert result['ok'] is True
        assert result['decision'] == 'blocked'
        assert result['scenario_case_id'] == case['case_id']
        assert result['table_code'] == 'expense_limit_check'
        assert any(e['event'] == 'scenario.run' for e in svc.audit_events)

        other_tenant = RuleOpsService(ds, tenant_id=2, roles={'rule_admin'})
        assert other_tenant.list_scenarios() == []
        with pytest.raises(RuleOpsError) as exc:
            other_tenant.run_scenario('expense_limit_check', case_id=case['case_id'])
        assert exc.value.code == RULE_OPS_NOT_FOUND

        viewer = RuleOpsService(ds, tenant_id=1, roles={'viewer'})
        with pytest.raises(RuleOpsError) as exc:
            viewer.save_scenario('expense_limit_check', 'x', {'cf_cost': 1})
        assert exc.value.code == RULE_OPS_PERMISSION_DENIED
        assert svc.delete_scenario(case['case_id']) is True
        assert svc.list_scenarios() == []
    finally:
        conn.close()


def test_m10c_scenario_visible_to_new_service_instance(tmp_path):
    """HTTP 每请求新建 RuleOpsService：同一库+租户下场景必须跨实例可见。"""
    conn, ds = _seed_db(tmp_path)
    try:
        insert_custom_field(conn)
        insert_decision_table(
            conn, table_id=1, status='active', version='v1',
            entries=[_entry(1, {'field': 'cf_cost', 'op': 'ge', 'value': 1000})])
        writer = RuleOpsService(ds, tenant_id=1, roles={'rule_admin'})
        case = writer.save_scenario(
            'expense_limit_check', '跨实例场景', {'cf_cost': 1200})
        reader = RuleOpsService(ds, tenant_id=1, roles={'rule_admin'})
        listed = reader.list_scenarios('expense_limit_check')
        assert [item['case_id'] for item in listed] == [case['case_id']]
        result = reader.run_scenario(
            'expense_limit_check', case_id=case['case_id'],
            config_mode='baseline')
        assert result['ok'] is True and result['decision'] == 'blocked'
        assert reader.delete_scenario(case['case_id']) is True
        assert RuleOpsService(
            ds, tenant_id=1, roles={'rule_admin'}).list_scenarios() == []
    finally:
        conn.close()


def test_m10c_where_used_custom_field_and_decision_references(tmp_path):
    conn, ds = _seed_db(tmp_path)
    try:
        insert_decision_table(
            conn, table_id=1, code='cost_check', status='active',
            object_id='sales_order',
            entries=[_entry(1, {'field': 'cf_cost', 'op': 'ge', 'value': 10})])
        insert_custom_field(conn)
        insert_approval_policy_ref(conn, field_id='cf_cost')
        insert_decision_definition(
            conn, def_id=1, key='base_def', name='基础决策',
            source_table_code='cost_check', status='active')
        insert_decision_definition(
            conn, def_id=2, key='child_def', name='子决策',
            source_table_code='other_check', status='active')
        insert_decision_dependency(
            conn, decision_id=2, depends_on_key='base_def', seq=1)
        insert_decision_variant(
            conn, code='cost_check_cn', name='中国成本',
            base_key='cost_check', variant_key='cost_check', status='active')

        svc = RuleOpsService(ds, tenant_id=1, roles={'rule_admin'})
        field_impact = svc.where_used('custom_field', 'sales_order.cf_cost')
        assert field_impact['ok'] and field_impact['total'] == 2
        refs_by_target = {
            item['target']: item for item in field_impact['references']}
        assert refs_by_target['decision_table']['code'] == 'cost_check'
        assert refs_by_target['approval_policy']['code'] == 'AP_COST'
        assert field_impact['groups']['approval_policies'][0]['target'] == \
            'approval_policy'
        assert field_impact['blocked'] is True

        table_impact = svc.where_used('decision_table', 'cost_check')
        refs = {(item['target'], item['relation']) for item in table_impact['references']}
        assert ('decision_variant', 'base') in refs
        assert ('decision_definition', 'source_table') in refs

        def_impact = svc.where_used('decision_definition', 'base_def')
        rels = {(item['code'], item['relation']) for item in def_impact['references']}
        assert ('child_def', 'depends_on') in rels

        by_rule_key = svc.where_used('rule_key', 'decision_table:cost_check')
        assert by_rule_key['target_type'] == 'decision_table'
        assert by_rule_key['target_key'] == 'cost_check'
        assert by_rule_key['total'] == table_impact['total']

        with pytest.raises(RuleOpsError) as exc:
            svc.where_used('unknown_type', 'x')
        assert exc.value.code == RULE_OPS_TARGET_INVALID
    finally:
        conn.close()


def test_m10c_diff_draft_active_and_bundle_hashes(tmp_path):
    conn, ds = _seed_db(tmp_path)
    try:
        active_entry = _entry(1, {'field': 'amount', 'op': 'ge', 'value': 1000})
        insert_decision_table(
            conn, table_id=1, status='active', version='v1', entries=[active_entry])
        insert_decision_table(
            conn, table_id=2, status='draft', version='v2', entries=[
                active_entry,
                _entry(2, {'field': 'amount', 'op': 'ge', 'value': 1000},
                       {'severity': 'warning', 'message': '提示',
                        'disposition': 'warn_ack', 'code': 'WARN'}),
            ])
        svc = RuleOpsService(ds, tenant_id=1, roles={'rule_admin'})
        diff = svc.diff_draft_active('expense_limit_check')
        assert diff['ok'] and diff['same'] is False
        assert diff['draft_present'] and diff['active_present']
        assert len(diff['entries']['added']) == 1
        assert set(diff['entries']['added'][0]) >= {'seq', 'condition_json'}
        changed = {item['field']: item for item in diff['changed_fields']}
        assert changed['version']['before'] == 'v1'
        assert changed['version']['after'] == 'v2'
        assert any(risk['code'] == 'DUPLICATE_CONDITION' for risk in diff['risks'])
        assert diff['draft_hash'] != diff['active_hash']

        bundle_diff = svc.diff_bundles(
            {'decision_tables': [{'code': 'a', 'version': 'v1'}]},
            {'decision_tables': [{'code': 'a', 'version': 'v2'}]})
        assert bundle_diff['same'] is False
        assert bundle_diff['changed_sections'][0]['section'] == 'decision_tables'
        same = svc.diff_bundles(
            {'decision_tables': [{'code': 'a'}]},
            {'decision_tables': [{'code': 'a'}]})
        assert same['same'] is True and same['changed_sections'] == []
    finally:
        conn.close()

# --- P2 PG 兼容（批 55）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
