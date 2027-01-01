# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 临时 SQLite 夹具直插/停用目标以验证 fail-closed 与解析隔离。
"""M9a-3：决策变体解析 / 路由 / explain / dry-run / 缓存与租户隔离测试。"""
import pytest

from meta.core import rule_customization as rc
from meta.core import rule_dry_run
from meta.core.decision_runtime import DecisionService, DecisionRuntime
from meta.core.decision_table_compiler import evaluate_table
from meta.core.rule_explainer import explain
from meta.core.rule_trace_service import RuleTraceService
from meta.core.tenant_context import tenant_scope
from meta.migrations import (
    v605__decision_table_tables as v605,
    v606__decision_definition_tables as v606,
    v607__decision_previous_ids as v607,
    v618__decision_variant_table as v618,
)
from meta.services.decision_table_service import DecisionTableService
from meta.services.rule_config_publish_service import (
    RuleConfigPublishService,
)
from meta.services.rule_simulate_service import get_rule_simulate_service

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


def _make_service(tmp_path, name='variant_res.db'):
    from meta.core import db_backends as _p2_db
    from meta.tests import test_db_support as _tds
    from meta.tests.shared.db_schema import create_audit_logs
    from meta.tests.shared.schema_subset import create_tables

    conn = _tds.new_compat_conn(name, tmp_path=tmp_path)
    create_tables(conn, [t for t in _MAIN_TABLES if t != 'audit_logs'])
    create_audit_logs(conn)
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
    for ddl in v618.TABLE_DDL.values():
        conn.execute(ddl)
    for sql in v618.INDEX_SQLS:
        conn.execute(sql)
    conn.commit()
    ds = _tds.CompatSchemaDS(conn)
    return ds, RuleConfigPublishService(data_source=ds)


def _entry(seq, condition, code):
    return {
        'seq': seq,
        'condition': condition,
        'output': {
            'severity': 'error',
            'message': code,
            'disposition': 'block',
            'code': code,
        },
    }


def _table_payload(code, entries=None):
    return {
        'code': code,
        'name': code,
        'object_id': 'contract_obligation',
        'decision_type': 'validation',
        'hit_policy': 'first',
        'version': 'v1',
        'entries': entries or [_entry(
            1, {'field': 'amount', 'op': '>=', 'value': 100}, code.upper())],
    }


def _seed_table(svc, code, entries=None):
    svc.save_draft('decision_table', _table_payload(code, entries))
    svc.publish('decision_table', {'code': code})


def _variant_payload(code, base_key, variant_key, **overrides):
    payload = {
        'code': code,
        'name': code,
        'target_type': 'decision_table',
        'base_key': base_key,
        'variant_key': variant_key,
        'priority': 0,
        'version': 'v1',
    }
    payload.update(overrides)
    return payload


def _publish_variant(svc, code, base_key, variant_key, **overrides):
    svc.save_draft(
        'decision_variant',
        _variant_payload(code, base_key, variant_key, **overrides))
    return svc.publish('decision_variant', {'code': code})


def _seed_route_tables(svc):
    _seed_table(svc, 'base_table')
    _seed_table(svc, 'org_table')
    _seed_table(svc, 'org_doc_table')
    _seed_table(svc, 'role_table')


# ── 解析矩阵 / 优先级 / 生效窗口 / 缓存 / 租户 ──────────────────────────

def test_resolve_variant_ranking_window_cache_and_tenant_isolation(tmp_path):
    ds, svc = _make_service(tmp_path)
    _seed_route_tables(svc)
    _publish_variant(svc, 'var_org', 'base_table', 'org_table',
                     scope_org_id='10')
    _publish_variant(svc, 'var_org_doc', 'base_table', 'org_doc_table',
                     scope_org_id='10', scope_document_type='sales',
                     effective_from='2026-01-01T00:00:00',
                     effective_to='2026-06-01T00:00:00')
    _publish_variant(svc, 'var_org_p10', 'base_table', 'role_table',
                     scope_org_id='10', priority=10)

    rc.invalidate_customization_cache()
    matched = rc.resolve_variant(
        'decision_table', 'base_table',
        {'org_id': '10', 'document_type': 'sales',
         'effective_at': '2026-03-01T00:00:00'},
        data_source=ds)
    assert matched.matched is True
    assert matched.matched_variant_code == 'var_org_doc'
    assert matched.resolved_key == 'org_doc_table'
    assert matched.specificity == ('org_id', 'document_type')
    assert matched.priority == 0
    assert matched.context['org_id'] == '10'
    assert matched.context['tenant_id'].startswith('***')
    reasons = {item['code']: item['reason']
               for item in matched.candidates}
    assert reasons['var_org_doc'] == 'winner'
    assert reasons['var_org'] == 'outranked'
    assert reasons['var_org_p10'] == 'outranked'
    assert all(item['eligible'] for item in matched.candidates)

    # 同特异性按 priority DESC；scope 不匹配的候选带原因
    by_priority = rc.resolve_variant(
        'decision_table', 'base_table',
        {'org_id': '10', 'document_type': 'purchase',
         'effective_at': '2026-03-01T00:00:00'},
        data_source=ds)
    assert by_priority.matched_variant_code == 'var_org_p10'
    assert by_priority.resolved_key == 'role_table'
    assert by_priority.specificity == ('org_id',)
    reasons = {item['code']: item['reason']
               for item in by_priority.candidates}
    assert reasons['var_org_doc'] == 'scope_mismatch'
    assert reasons['var_org'] == 'outranked'

    # effective_to 为开区间边界：等于窗口终点即不生效
    boundary = rc.resolve_variant(
        'decision_table', 'base_table',
        {'org_id': '10', 'document_type': 'sales',
         'effective_at': '2026-06-01T00:00:00'},
        data_source=ds)
    assert boundary.matched_variant_code == 'var_org_p10'
    reasons = {item['code']: item['reason']
               for item in boundary.candidates}
    assert reasons['var_org_doc'] == 'not_effective'

    # 上下文未命中任何变体 → 回退 base_key，候选保留过滤原因
    fallback = rc.resolve_variant(
        'decision_table', 'base_table',
        {'org_id': '20', 'effective_at': '2026-03-01T00:00:00'},
        data_source=ds)
    assert fallback.matched is False
    assert fallback.resolved_key == 'base_table'
    assert fallback.matched_variant_id is None
    assert {item['reason'] for item in fallback.candidates} == {
        'scope_mismatch'}

    # 缓存命中与失效
    cache_context = {'org_id': '10',
                     'effective_at': '2026-03-01T00:00:00'}
    cached_one = rc.resolve_variant(
        'decision_table', 'base_table', cache_context,
        data_source=ds)
    cached_two = rc.resolve_variant(
        'decision_table', 'base_table', cache_context,
        data_source=ds)
    assert cached_one is cached_two
    rc.invalidate_customization_cache()
    refreshed = rc.resolve_variant(
        'decision_table', 'base_table', cache_context,
        data_source=ds)
    assert refreshed is not cached_one
    assert refreshed.resolved_key == cached_one.resolved_key
    uncached = rc.resolve_variant(
        'decision_table', 'base_table', cache_context,
        data_source=ds, use_cache=False)
    assert uncached is not refreshed

    # 伪造租户拒绝；切换租户后看不到其他租户变体
    with pytest.raises(rc.VariantResolutionError) as error:
        rc.resolve_variant(
            'decision_table', 'base_table',
            {'tenant_id': 999, 'org_id': '10'}, data_source=ds)
    assert error.value.code == rc.RULE_CUSTOMIZATION_CONTEXT_INVALID
    with tenant_scope(2):
        isolated = rc.resolve_variant(
            'decision_table', 'base_table', {'org_id': '10'},
            data_source=ds)
    assert isolated.matched is False
    assert isolated.resolved_key == 'base_table'


def test_ambiguous_tie_flag_and_invalid_type(tmp_path):
    ds, svc = _make_service(tmp_path)
    _seed_route_tables(svc)
    # 同作用域/priority 不相等才能发布；用直接插入模拟历史歧义数据
    svc.save_draft('decision_variant', _variant_payload(
        'var_tie_a', 'base_table', 'org_table', scope_org_id='10'))
    svc.publish('decision_variant', {'code': 'var_tie_a'})
    columns = ('code', 'name', 'target_type', 'base_key', 'variant_key',
               'scope_org_id', 'priority', 'status')
    svc._scoped_execute(
        'INSERT INTO decision_variants (%s) VALUES (?,?,?,?,?,?,?,?)'
        % ', '.join(columns),
        ('var_tie_b', 'tie', 'decision_table', 'base_table', 'role_table',
         '10', 0, 'active'))
    rc.invalidate_customization_cache()
    result = rc.resolve_variant(
        'decision_table', 'base_table', {'org_id': '10'}, data_source=ds)
    assert result.ambiguous is True
    assert result.matched is True
    assert any(item['reason'] == 'tie_id_desc'
               and item['winner'] for item in result.candidates)

    with pytest.raises(rc.VariantResolutionError) as error:
        rc.resolve_variant('nope', 'base_table', {}, data_source=ds)
    assert error.value.code == rc.RULE_VARIANT_TYPE_INVALID


def test_variant_target_unavailable_fail_closed(tmp_path):
    ds, svc = _make_service(tmp_path)
    _seed_table(svc, 'base_table')
    _seed_table(svc, 'variant_table')
    _publish_variant(svc, 'var_org', 'base_table', 'variant_table',
                     scope_org_id='10')
    # 直接停用目标，模拟运行期目标不可用
    svc._scoped_execute(
        "UPDATE decision_tables SET status = 'inactive' WHERE code = ?",
        ('variant_table',))
    rc.invalidate_customization_cache()
    with pytest.raises(rc.VariantResolutionError) as error:
        rc.resolve_variant(
            'decision_table', 'base_table', {'org_id': '10'},
            data_source=ds, use_cache=False)
    assert error.value.code == rc.RULE_VARIANT_TARGET_UNAVAILABLE

    table_service = DecisionTableService(data_source=ds)
    with pytest.raises(Exception) as eval_error:
        table_service.evaluate(
            'base_table', {'amount': 150},
            customization_context={'org_id': '10'})
    assert getattr(eval_error.value, 'code', '') == \
        rc.RULE_VARIANT_TARGET_UNAVAILABLE

    explained = explain(
        'contract_obligation', 'decision_table',
        data={'amount': 150}, table_code='base_table',
        data_source=ds, customization_context={'org_id': '10'})
    assert explained['ok'] is False
    assert rc.RULE_VARIANT_TARGET_UNAVAILABLE in explained['reason']


# ── 决策表 / 命名决策 / 试算 / explain / dry-run 接入 ──────────────────

def test_decision_table_route_simulate_explain_and_context_facts(tmp_path):
    ds, svc = _make_service(tmp_path)
    _seed_table(svc, 'base_table', [_entry(
        1, {'field': 'amount', 'op': '>=', 'value': 100}, 'BASE_LIMIT')])
    _seed_table(svc, 'variant_table', [_entry(
        1, {
            'logic': 'and',
            'children': [
                {'field': 'amount', 'op': 'ge', 'value': 50},
                {'field': 'context.role_code', 'op': 'eq', 'value': 'buyer'},
            ],
        }, 'VARIANT_LIMIT')])
    _publish_variant(svc, 'var_buyer', 'base_table', 'variant_table',
                     scope_role_code='buyer')

    table_service = DecisionTableService(data_source=ds)
    matched = table_service.evaluate(
        'base_table', {'amount': 60},
        customization_context={'role_code': 'buyer'})
    assert matched['table_code'] == 'variant_table'
    assert matched['requested_table_code'] == 'base_table'
    assert matched['decision'] == 'blocked'
    assert matched['decisions'][0]['findings'][0]['code'] == 'VARIANT_LIMIT'
    assert matched['customization']['matched_variant_code'] == 'var_buyer'
    assert matched['customization']['resolved_key'] == 'variant_table'

    base = table_service.evaluate('base_table', {'amount': 60})
    assert base['table_code'] == 'base_table'
    assert base['decision'] != 'blocked'
    assert 'customization' not in base

    seller = table_service.evaluate(
        'base_table', {'amount': 60},
        customization_context={'role_code': 'seller'})
    assert seller['table_code'] == 'base_table'
    assert seller['customization']['matched'] is False

    simulated = table_service.simulate(
        'base_table', record={'amount': 60},
        customization_context={'role_code': 'buyer'})
    assert simulated['table_code'] == 'variant_table'
    assert simulated['customization']['resolved_key'] == 'variant_table'
    assert simulated['decision'] == 'blocked'

    aggregate = get_rule_simulate_service(data_source=ds).simulate(
        'decision_table', object_type='contract_obligation',
        data={'amount': 60}, table_code='base_table',
        customization_context={'role_code': 'buyer'})
    assert aggregate['ok'] is True
    assert aggregate['table_code'] == 'variant_table'
    assert aggregate['customization']['matched_variant_code'] == 'var_buyer'

    explained = explain(
        'contract_obligation', 'decision_table',
        data={'amount': 60}, table_code='base_table',
        data_source=ds, customization_context={'role_code': 'buyer'})
    assert explained['ok'] is True
    assert explained['decision'] == 'blocked'
    assert explained['rule_id'] == 'decision_table:variant_table'
    assert explained['customization']['matched_variant_code'] == 'var_buyer'
    assert explained['customization']['candidates']


def test_decision_definition_service_route_and_explain(tmp_path):
    ds, svc = _make_service(tmp_path)
    _seed_table(svc, 'base_table', [_entry(
        1, {'field': 'amount', 'op': '>=', 'value': 100}, 'BASE_LIMIT')])
    _seed_table(svc, 'variant_table', [_entry(
        1, {'field': 'amount', 'op': '>=', 'value': 50}, 'VARIANT_LIMIT')])
    for key, table_code in (('dec.base', 'base_table'),
                            ('dec.alt', 'variant_table')):
        svc.save_draft('decision_definition', {
            'key': key, 'name': key, 'source_kind': 'decision_table',
            'source_table_code': table_code, 'version': 'v1',
            'dependencies': []})
        svc.publish('decision_definition', {'key': key})
    _publish_variant(svc, 'var_def', 'dec.base', 'dec.alt',
                     target_type='decision_definition',
                     scope_role_code='buyer')

    service = DecisionService(data_source=ds)
    matched = service.evaluate(
        'dec.base', {'amount': 60},
        customization_context={'role_code': 'buyer'})
    assert matched['matched'] is True
    assert matched['decision_key'] == 'dec.alt'
    assert matched['requested_key'] == 'dec.base'
    assert matched['customization']['matched_variant_code'] == 'var_def'
    assert matched['outputs']['findings'][0]['code'] == 'VARIANT_LIMIT'

    base = service.evaluate('dec.base', {'amount': 60})
    assert base['matched'] is False
    assert 'customization' not in base

    many = service.evaluate_many(
        ['dec.base'], {'amount': 60},
        customization_context={'role_code': 'buyer'})
    assert many['dec.base']['decision_key'] == 'dec.alt'

    explained = explain(
        'contract_obligation', 'decision_definition',
        data={'amount': 60}, decision_key='dec.base',
        data_source=ds, customization_context={'role_code': 'buyer'})
    assert explained['ok'] is True
    assert explained['decision'] == 'applied'
    assert explained['rule_id'] == 'decision_definition:dec.alt'
    assert explained['factors']['decision_key'] == 'dec.base'
    assert explained['factors']['resolved_key'] == 'dec.alt'
    assert explained['customization']['matched_variant_code'] == 'var_def'

    runtime = DecisionRuntime(ds=ds)
    runtime_result = runtime.evaluate(
        'dec.base', {'amount': 60},
        customization_context={'role_code': 'buyer'})
    assert runtime_result['decision_key'] == 'dec.alt'


def test_trace_records_variant_hit_and_candidates(tmp_path):
    ds, svc = _make_service(tmp_path)
    _seed_table(svc, 'base_table', [_entry(
        1, {'field': 'amount', 'op': '>=', 'value': 100}, 'BASE_LIMIT')])
    _seed_table(svc, 'variant_table', [_entry(
        1, {'field': 'amount', 'op': '>=', 'value': 50}, 'VARIANT_LIMIT')])
    _publish_variant(svc, 'var_buyer', 'base_table', 'variant_table',
                     scope_role_code='buyer')
    for key, table_code in (('dec.base', 'base_table'),
                            ('dec.alt', 'variant_table')):
        svc.save_draft('decision_definition', {
            'key': key, 'name': key, 'source_kind': 'decision_table',
            'source_table_code': table_code, 'version': 'v1',
            'dependencies': []})
        svc.publish('decision_definition', {'key': key})
    _publish_variant(svc, 'var_def', 'dec.base', 'dec.alt',
                     target_type='decision_definition',
                     scope_role_code='buyer')

    builder = RuleTraceService()
    table_trace = builder.build(
        'contract_obligation', data={'amount': 60},
        scenarios=['decision_table'], dims={'table_code': 'base_table'},
        data_source=ds, customization_context={'role_code': 'buyer'})
    table_node = table_trace['scenarios'][0]
    assert table_node['decision'] == 'applied'
    assert table_node['rule_id'] == 'decision_table:variant_table'
    assert table_node['detail']['customization'][
        'matched_variant_code'] == 'var_buyer'
    assert table_node['detail']['customization']['candidates']
    assert table_node['detail']['tables'][0]['requested_table_code'] == \
        'base_table'

    definition_trace = builder.build(
        'contract_obligation', data={'amount': 60},
        scenarios=['decision_definition'], dims={'decision_key': 'dec.base'},
        data_source=ds, customization_context={'role_code': 'buyer'})
    definition_node = definition_trace['scenarios'][0]
    assert definition_node['decision'] == 'applied'
    assert definition_node['rule_id'] == 'decision_definition:dec.alt'
    assert definition_node['detail']['customization'][
        'matched_variant_code'] == 'var_def'
    assert definition_node['detail']['definitions'][0]['resolved_key'] == \
        'dec.alt'


def test_dry_run_context_snapshot_and_snapshot_variant_resolution(tmp_path):
    ds, svc = _make_service(tmp_path)
    _seed_table(svc, 'base_table', [_entry(
        1, {'field': 'amount', 'op': '>=', 'value': 100}, 'BASE_LIMIT')])
    _seed_table(svc, 'variant_table', [_entry(
        1, {'field': 'amount', 'op': '>=', 'value': 50}, 'VARIANT_LIMIT')])
    table_service = DecisionTableService(data_source=ds)
    compiled_base = table_service.get_compiled('base_table')
    compiled_variant = table_service.get_compiled('variant_table')
    context = {'role_code': 'buyer'}

    preview = rule_dry_run.dry_run_decision_table(
        compiled_variant, {'amount': 60}, customization_context=context)
    assert preview['ok'] is True
    assert preview['dry_run'] is True
    assert preview['customization']['context']['role_code'] == 'buyer'
    assert preview['customization']['context']['tenant_id'].startswith('***')

    class _FakeTableService:
        def __init__(self, tables):
            self.tables = tables

        def get_compiled(self, code):
            return self.tables[code]

        def evaluate_compiled(self, compiled, record, context=None, now=None):
            return evaluate_table(
                compiled, record, context=context, now=now)

    snapshot = {
        'key': 'dec.base',
        'definitions': [
            {'key': 'dec.base', 'name': 'base',
             'source_kind': 'decision_table',
             'source_table_code': 'base_table', 'status': 'active'},
            {'key': 'dec.alt', 'name': 'alt',
             'source_kind': 'decision_table',
             'source_table_code': 'variant_table', 'status': 'active'},
        ],
        'dependencies': {},
        'variants': [{
            'id': 1, 'code': 'var_def', 'target_type':
            'decision_definition', 'base_key': 'dec.base',
            'variant_key': 'dec.alt', 'scope_role_code': 'buyer',
            'priority': 0, 'status': 'active',
        }],
        'table_service': _FakeTableService({
            'base_table': compiled_base,
            'variant_table': compiled_variant,
        }),
    }
    snapshot_preview = rule_dry_run.dry_run_decision_definition(
        snapshot, {'amount': 60}, customization_context=context)
    assert snapshot_preview['ok'] is True
    assert snapshot_preview['resolved_key'] == 'dec.alt'
    assert snapshot_preview['customization']['matched_variant_code'] == 'var_def'
    assert snapshot_preview['outputs']['findings'][0]['code'] == 'VARIANT_LIMIT'

    aggregate = rule_dry_run.simulate(
        'contract_obligation', 'submit', record={'amount': 60},
        decision_table=compiled_variant,
        customization_context=context)
    assert aggregate['decision_table']['customization']['context'][
        'role_code'] == 'buyer'

# --- P2 PG 兼容（批 70）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
