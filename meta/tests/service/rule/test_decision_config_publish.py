# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移 DDL 保留 SQLite 建表语法，兼容连接在 PG 模式自动翻译
# ALLOW_RAW_SQL: 本用例构造隔离库表结构并执行迁移 DDL
"""M4/M5 决策表与命名决策的配置发布闭环（用例级隔离库，不碰主库）。"""
import pytest

from meta.core.decision_runtime import DecisionRuntime
from meta.services.decision_table_service import (
    DecisionTableNotFound,
    DecisionTableService,
)
from meta.services.rule_config_publish_service import (
    RuleConfigError,
    RuleConfigPublishService,
)
from meta.migrations import (
    v605__decision_table_tables as v605,
    v606__decision_definition_tables as v606,
    v607__decision_previous_ids as v607,
)

pytestmark = pytest.mark.integration

_MAIN_TABLES = ('audit_logs', 'orgs', 'enum_types', 'number_sequences')


@pytest.fixture(autouse=True)
def _p2_relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


def _make_service(tmp_path):
    from meta.tests import test_db_support as _tds
    from meta.tests.shared.db_schema import create_audit_logs
    from meta.tests.shared.schema_subset import create_tables

    conn = _tds.new_compat_conn('decision_config.db', tmp_path=tmp_path)
    create_tables(conn, [n for n in _MAIN_TABLES if n != 'audit_logs'])
    create_audit_logs(conn)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() == _p2_db.BACKEND_PG:
        conn.execute(
            'ALTER TABLE audit_logs ALTER COLUMN object_id TYPE TEXT')
    for ddl in v605.TABLE_DDL.values():
        conn.execute(ddl)
    for sql in v605.INDEX_SQLS:
        conn.execute(sql)
    for ddl in v606.TABLE_DDL.values():
        conn.execute(ddl)
    for sql in v606.INDEX_SQLS:
        conn.execute(sql)
    for table in v607.TABLES:
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (
            table, v607.COLUMN_NAME, v607.COLUMN_DDL))
    conn.commit()
    ds = _tds.CompatSchemaDS(conn)
    return ds, RuleConfigPublishService(data_source=ds)


def _table_payload(code='expense_limit_table', threshold=100,
                   version='v1', code_output='LIMIT_V1'):
    return {
        'code': code,
        'name': '费用限额校验',
        'object_id': 'contract_obligation',
        'decision_type': 'validation',
        'hit_policy': 'first',
        'version': version,
        'entries': [{
            'seq': 1,
            'condition': {'field': 'amount', 'op': '>=', 'value': threshold},
            'output': {
                'severity': 'error',
                'message': '超过限额',
                'disposition': 'block',
                'code': code_output,
            },
        }],
    }


def _definition_payload(key='approval.expense_threshold', **overrides):
    payload = {
        'key': key,
        'name': '费用审批阈值',
        'source_kind': 'decision_table',
        'source_table_code': 'expense_limit_table',
        'version': 'v1',
        'dependencies': [],
    }
    payload.update(overrides)
    return payload


def test_decision_table_draft_publish_simulate_rollback(tmp_path):
    ds, service = _make_service(tmp_path)

    with pytest.raises(RuleConfigError) as exc:
        bad = _table_payload()
        bad['decision_type'] = 'unknown'
        service.save_draft('decision_table', bad)
    assert 'decision_type 必须是' in str(exc.value)

    draft = service.save_draft('decision_table', _table_payload())
    assert draft['status'] == 'draft'
    assert draft['rule_key'] == 'expense_limit_table'
    assert draft['row']['entries'][0]['condition_json']
    assert draft['row']['entries'][0]['output_json']

    published = service.publish('decision_table',
                                {'code': 'expense_limit_table'})
    assert published['status'] == 'active'
    assert published['row']['entries']

    table_service = DecisionTableService(data_source=ds)
    hit = table_service.evaluate('expense_limit_table', {'amount': 150})
    assert hit['ok'] is True
    assert hit['final']['matched'] is True
    assert hit['decision'] == 'blocked'
    assert hit['decisions'][0]['findings'][0]['code'] == 'LIMIT_V1'
    assert hit['row_order'] == 'seq ASC, id ASC'

    miss = table_service.evaluate('expense_limit_table', {'amount': 50})
    assert miss['final']['matched'] is False
    assert miss['unmatched_reason'] == 'no_entry_matched'

    # 草稿 v2：阈值 200；试算 baseline/draft diff
    draft_v2 = service.save_draft(
        'decision_table',
        _table_payload(threshold=200, version='v2', code_output='LIMIT_V2'))
    assert draft_v2['status'] == 'draft'
    simulated = table_service.simulate(
        'expense_limit_table', record={'amount': 150}, config_mode='both')
    assert simulated['config_mode'] == 'both'
    assert simulated['baseline']['decision'] == 'blocked'
    assert simulated['draft']['final']['matched'] is False
    assert simulated['diff']
    assert simulated['source_version'] == 'v2'

    discarded = service.discard_draft('decision_table:expense_limit_table')
    assert discarded['status'] == 'discarded'
    with pytest.raises(DecisionTableNotFound, match='没有草稿'):
        table_service.simulate(
            'expense_limit_table', record={'amount': 150},
            config_mode='draft')

    # 发布 v2 后回滚到 v1
    service.save_draft(
        'decision_table',
        _table_payload(threshold=200, version='v2', code_output='LIMIT_V2'))
    v2 = service.publish('decision_table', {'code': 'expense_limit_table'})
    assert v2['status'] == 'active'
    assert table_service.evaluate(
        'expense_limit_table', {'amount': 150})['final']['matched'] is False

    from meta.core.decision_table_compiler import cached_table
    assert table_service.get_compiled('expense_limit_table')
    assert cached_table('expense_limit_table') is not None
    rolled = service.rollback('decision_table', {
        'rule_key': 'decision_table:expense_limit_table'})
    assert rolled['status'] == 'active'
    assert rolled['restored'] == 1
    assert cached_table('expense_limit_table') is None

    restored = table_service.evaluate(
        'expense_limit_table', {'amount': 150})
    assert restored['final']['matched'] is True
    assert restored['decisions'][0]['findings'][0]['code'] == 'LIMIT_V1'

    history = service.history(
        target='decision_table',
        rule_key='decision_table:expense_limit_table')
    actions = {item['action'] for item in history['items']}
    assert {'SAVE', 'PUBLISH', 'ROLLBACK'} <= actions


def test_decision_definition_validation_publish_runtime_and_trace(tmp_path):
    ds, service = _make_service(tmp_path)
    service.save_draft('decision_table', _table_payload())
    service.publish('decision_table', {'code': 'expense_limit_table'})

    with pytest.raises(RuleConfigError) as exc:
        service.save_draft('decision_definition', _definition_payload(
            source_kind='rule_set'))
    assert 'DECISION_SOURCE_INVALID' in str(exc.value)

    with pytest.raises(RuleConfigError) as exc:
        service.save_draft('decision_definition', _definition_payload(
            source_kind='rule_set', source_table_code=None,
            source_object_id='contract_obligation',
            source_rule_type='validation',
            source_rule_key_prefix='rule:'))
    assert '必须且只能填一个' in str(exc.value)

    with pytest.raises(RuleConfigError) as exc:
        service.save_draft('decision_definition', _definition_payload(
            source_object_id='contract_obligation'))
    assert '不得填写 rule_set 列' in str(exc.value)

    with pytest.raises(RuleConfigError) as exc:
        service.save_draft('decision_definition', _definition_payload(
            dependencies=[{'depends_on_key': 'missing.decision'}]))
    assert 'DECISION_DEP_UNKNOWN' in str(exc.value)

    with pytest.raises(RuleConfigError) as exc:
        service.save_draft('decision_definition', _definition_payload(
            dependencies=[{'depends_on_key': 'approval.expense_threshold'}]))
    assert 'DECISION_DEP_CYCLE' in str(exc.value)

    draft = service.save_draft('decision_definition', _definition_payload())
    assert draft['status'] == 'draft'
    published = service.publish(
        'decision_definition', {'key': 'approval.expense_threshold'})
    assert published['status'] == 'active'

    runtime = DecisionRuntime(ds=ds)
    result = runtime.evaluate(
        'approval.expense_threshold', {'amount': 150})
    assert result['matched'] is True
    assert result['outputs']['code'] == 'LIMIT_V1'
    miss = runtime.evaluate('approval.expense_threshold', {'amount': 50})
    assert miss['matched'] is False

    from meta.core.rule_trace_service import RuleTraceService

    trace = RuleTraceService().build(
        'contract_obligation', data={'amount': 150},
        scenarios=['decision_table', 'decision_definition'],
        data_source=ds)
    by_scenario = {node['scenario']: node for node in trace['scenarios']}
    assert by_scenario['decision_table']['decision'] == 'applied'
    assert by_scenario['decision_definition']['decision'] == 'applied'
    assert by_scenario['decision_definition']['detail']['definitions'][0]['key'] \
        == 'approval.expense_threshold'

    from meta.core.rule_explainer import SCENARIOS, explain

    assert {'decision_table', 'decision_definition'} <= set(SCENARIOS)
    table_explain = explain(
        'contract_obligation', 'decision_table',
        data={'amount': 150}, table_code='expense_limit_table',
        data_source=ds)
    assert table_explain['ok'] is True
    assert table_explain['decision'] == 'blocked'
    assert table_explain['rule_id'] == 'decision_table:expense_limit_table'
    assert table_explain['factors']['candidates']

    definition_explain = explain(
        'contract_obligation', 'decision_definition',
        data={'amount': 150}, decision_key='approval.expense_threshold',
        data_source=ds)
    assert definition_explain['decision'] == 'applied'
    assert definition_explain['rule_id'] == (
        'decision_definition:approval.expense_threshold')
    assert definition_explain['factors']['matched'] is True


def test_decision_key_rename_alias_and_no_reuse(tmp_path):
    ds, service = _make_service(tmp_path)
    service.save_draft('decision_table', _table_payload())
    service.publish('decision_table', {'code': 'expense_limit_table'})

    # 未知 previous_ids 拒绝
    with pytest.raises(RuleConfigError) as exc:
        service.save_draft('decision_table', dict(
            _table_payload(code='expense_limit_table_next'),
            previous_ids=['never_existed']))
    assert 'RULE_KEY_PREVIOUS_UNKNOWN' in str(exc.value)

    # 重命名：新键声明旧键别名，发布后旧键解析到新键
    renamed = _table_payload(
        code='expense_limit_table_v2', code_output='LIMIT_V2')
    renamed['previous_ids'] = ['expense_limit_table']
    service.save_draft('decision_table', renamed)
    published = service.publish(
        'decision_table', {'code': 'expense_limit_table_v2'})
    assert published['status'] == 'active'
    assert published['superseded'] == 1

    table_service = DecisionTableService(data_source=ds)
    hit = table_service.evaluate('expense_limit_table', {'amount': 150})
    assert hit['decision'] == 'blocked'
    assert hit['decisions'][0]['findings'][0]['code'] == 'LIMIT_V2'
    assert table_service.get_active('expense_limit_table')['table']['code'] \
        == 'expense_limit_table_v2'
    assert table_service.get_active('expense_limit_table_v2') is not None

    # 旧键不得复用；别名冲突拒绝
    with pytest.raises(RuleConfigError) as exc:
        service.save_draft('decision_table', _table_payload())
    assert 'RULE_KEY_ALIAS_REUSED' in str(exc.value)
    with pytest.raises(RuleConfigError) as exc:
        service.save_draft('decision_table', dict(
            _table_payload(code='expense_limit_table_other'),
            previous_ids=['expense_limit_table']))
    assert 'RULE_KEY_PREVIOUS_CONFLICT' in str(exc.value)


def test_decision_definition_rename_alias(tmp_path):
    ds, service = _make_service(tmp_path)
    service.save_draft('decision_table', _table_payload())
    service.publish('decision_table', {'code': 'expense_limit_table'})
    service.save_draft('decision_definition', _definition_payload())
    service.publish('decision_definition', {'key': 'approval.expense_threshold'})

    renamed = _definition_payload(
        key='approval.expense_limit',
        previous_ids=['approval.expense_threshold'])
    service.save_draft('decision_definition', renamed)
    service.publish('decision_definition', {'key': 'approval.expense_limit'})

    runtime = DecisionRuntime(ds=ds)
    assert runtime.resolve_key('approval.expense_threshold') == 'approval.expense_limit'
    result = runtime.evaluate('approval.expense_threshold', {'amount': 150})
    assert result['matched'] is True
    assert runtime.definition('approval.expense_threshold') is not None
