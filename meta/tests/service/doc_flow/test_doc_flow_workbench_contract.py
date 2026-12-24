# -*- coding: utf-8 -*-
"""[S9-5 U1] 单据流工作台只读契约测试（S9-5-U1-01..06）。

覆盖：effective DTO 来源标注/租户覆盖、sources/query 上下文与已挂载判定、
simulate 分组草稿/group_overrides 草稿复算、统一错误码、零写入与守卫。
测试入口：python D:/filework/test.py --root D:/filework/gov-exec-worktree --file meta/tests/service/doc_flow/test_doc_flow_workbench_contract.py
"""
from __future__ import annotations

from pathlib import Path

import pytest

from meta.core.doc_flow_rule_store import ensure_doc_flow_rule_table, upsert_rules
from meta.core.doc_flow_schema import ensure_doc_flow_edge_tables
from meta.core.models import FieldType, MetaField, MetaObject
from meta.core.models_annotations import SemanticAnnotation
from meta.tests import test_db_support as _tds

pytestmark = pytest.mark.unit

SOURCE_BO = 'ui_sales_line'
HEAD_BO = 'ui_delivery'
LINE_BO = 'ui_delivery_line'
BO_IDS = (SOURCE_BO, HEAD_BO, LINE_BO)
_ROOT = Path(__file__).resolve().parents[4]


def _field(fid, ftype, **kw):
    return MetaField(id=fid, name=fid, field_type=ftype, db_column=fid, **kw)


def _metas():
    source = MetaObject(
        id=SOURCE_BO, name='工作台销售行', table_name='ui_sales_lines',
        fields=[
            _field('id', FieldType.INTEGER, required=True, unique=True),
            _field('order_no', FieldType.STRING),
            _field('item_name', FieldType.STRING),
            _field('unit', FieldType.STRING),
            _field('quantity', FieldType.FLOAT, required=True),
            _field('amount', FieldType.FLOAT),
        ])
    head = MetaObject(
        id=HEAD_BO, name='工作台交货头', table_name='ui_deliveries',
        fields=[
            _field('id', FieldType.INTEGER, required=True, unique=True),
            _field('delivery_no', FieldType.STRING),
            _field('order_no', FieldType.STRING),
            _field('created_at', FieldType.DATETIME),
        ])
    line = MetaObject(
        id=LINE_BO, name='工作台交货行', table_name='ui_delivery_lines',
        fields=[
            _field('id', FieldType.INTEGER, required=True, unique=True),
            _field('delivery_id', FieldType.INTEGER,
                   semantics=SemanticAnnotation(parent_key=True)),
            _field('item_name', FieldType.STRING),
            _field('unit', FieldType.STRING),
            _field('qty', FieldType.FLOAT),
            _field('amount', FieldType.FLOAT),
            _field('line_count', FieldType.INTEGER),
        ])
    return source, head, line


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    from meta.core.datasource import _clear_data_source_cache_for_testing
    from meta.core.tenant_context import tenant_scope
    monkeypatch.setenv('SQLITE_DB_DIR', str(tmp_path / 'db'))
    monkeypatch.delenv('APP_DB_ROUTING', raising=False)
    monkeypatch.delenv('ENABLED_APPS', raising=False)
    _clear_data_source_cache_for_testing()
    with tenant_scope(1):
        yield
    from meta.core.models import registry
    for bo_id in BO_IDS:
        registry._objects.pop(bo_id, None)
    _clear_data_source_cache_for_testing()


@pytest.fixture(autouse=True)
def _fixture_tables_system_scope():
    """夹具表 ui_* 为测试临时表（不在租户分类表内），PG 严格租户守卫下走系统作用域。"""
    from meta.core import db_backends as _db
    if _tds.current_backend() == _db.BACKEND_SQLITE:
        yield
        return
    from meta.core.tenant_context import system_scope
    with system_scope('test-doc-flow-workbench-fixture'):
        yield


@pytest.fixture
def env():
    app_ds, platform_ds = _tds.new_compat_conn(), _tds.new_compat_conn()
    from meta.core.models import registry
    from meta.core.schema_generator import sync_schema_from_meta
    from meta.core.table_name_validator import invalidate_cache
    metas = _metas()
    for meta in metas:
        registry.register(meta)
    invalidate_cache()
    sync_schema_from_meta(app_ds, list(metas))
    ensure_doc_flow_edge_tables(app_ds)
    ensure_doc_flow_rule_table(platform_ds)
    return app_ds, platform_ds


def _base_rule(rule_id='ui-rule', **overrides):
    rule = {
        'rule_id': rule_id,
        'source_bo': SOURCE_BO,
        'target_bo': HEAD_BO,
        'target_line_bo': LINE_BO,
        'head_fk_field': 'delivery_id',
        'source_qty_field': 'quantity',
        'target_qty_field': 'qty',
        'pool': 'ui_pool',
        'split_key': ['order_no'],
        'display_fields': ['order_no', 'item_name'],
        'selection_conditions': {
            'select': 'source.quantity >= 50',
            'append': 'source.quantity >= 90',
        },
        'sort_by': [{'field': 'order_no', 'direction': 'desc'}],
    }
    rule.update(overrides)
    return rule


def _rule(platform_ds, rule_id='ui-rule', tenant_id=0, **overrides):
    rule = _base_rule(rule_id, **overrides)
    rule['tenant_id'] = tenant_id
    upsert_rules(platform_ds, [rule])
    return rule_id


def _insert_source(app_ds, row_id, *, order_no='SO-1', qty=100,
                   item_name='A', amount=100):
    app_ds.insert('ui_sales_lines', {
        'id': row_id, 'order_no': order_no, 'item_name': item_name,
        'unit': 'PCS', 'quantity': qty, 'amount': amount,
    })


def _insert_edge(app_ds, edge_id, source_id, target_id, rule_id='ui-rule',
                 status='active'):
    app_ds.insert('doc_flow_edges', {
        'id': edge_id, 'source_bo': SOURCE_BO, 'source_id': str(source_id),
        'source_item': '', 'target_bo': HEAD_BO, 'target_id': str(target_id),
        'target_item': '', 'quantity': 1.0, 'amount': 0.0, 'currency': '',
        'unit': 'PCS', 'quantity_sign': 'normal', 'rule_id': rule_id,
        'derived_at': '2026-12-22T00:00:00', 'derived_by': 'test',
        'status': status, 'pool': 'ui_pool', 'tenant_id': 1,
        'edge_kind': 'normal', 'reverses_edge_id': '',
    })


def _snapshot(ds):
    tables = [r[0] for r in ds.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()]
    out = {}
    for table in tables:
        rows = ds.execute('SELECT * FROM "%s"' % table).fetchall()
        out[table] = sorted(repr(tuple(row)) for row in rows)
    return out


def _service(app_ds, platform_ds):
    from meta.services.doc_flow_service import DocFlowService
    return DocFlowService(app_ds, platform_ds)


def _patch_rule_validation(monkeypatch):
    monkeypatch.setattr(
        'meta.core.doc_conversion_contract.validate_rule_definition',
        lambda *a, **kw: [])


# ── U1-01/02 effective DTO ──────────────────────────────────────────────────

def test_effective_rule_dto_sources_and_snapshot(env):
    app_ds, platform_ds = env
    _rule(platform_ds)
    data = _service(app_ds, platform_ds).list_effective_rules()
    assert data['total'] == 1
    dto = data['rules'][0]

    # 可配字段仅来自规则 schema（无幽灵字段）
    configurable = dto['configurable_fields']
    assert len(configurable) == 40
    assert all(item['source'] == 'schema:doc_flow_rule' for item in configurable)
    names = {item['field'] for item in configurable}
    assert not ({'allow_append', 'target_modes', 'selection_modes'} & names)
    # S9-2a 新字段均由 schema 驱动（含枚举选项）
    assert {'edge_kind', 'reversal_anchor', 'idem_key_fields',
            'origin_ref_fields', 'return_base_field'} <= names
    by_name = {item['field']: item for item in configurable}
    assert by_name['edge_kind']['enum'] == ['normal', 'red_ink', 'counter']
    assert by_name['reversal_anchor']['enum'] == ['explicit', 'auto']
    assert by_name['edge_kind']['widget'] == 'select'

    # 派生能力 / 枚举 / 权限 / 字段元数据
    assert set(dto['derived_capabilities']) == {
        'two_level', 'append_supported', 'target_modes', 'selection_modes',
        'flow_direction', 'flow_direction_source',
    }
    derived = dto['derived_capabilities']
    assert derived['target_modes'] == ['create', 'append']
    assert derived['selection_modes'] == ['push', 'select', 'append']
    assert derived['append_supported'] is True
    assert derived['flow_direction'] in ('forward', 'reverse')
    assert derived['flow_direction_source'] == (
        'metric_config:flow_direction_by_edge_kind')
    assert set(dto['enums']) == {
        'direction', 'target_modes', 'selection_modes', 'edge_kind',
        'reversal_anchor', 'flow_direction', 'flow_direction_by_edge_kind',
        'quantity_fact_edge_kinds', 'non_quantity_edge_kinds',
        'external_flow_direction', 'unknown_flow_direction',
    }
    assert 'collab' in dto['enums']['non_quantity_edge_kinds']
    assert 'collab' not in dto['enums']['quantity_fact_edge_kinds']
    assert set(dto['target_fields']) == {'head', 'line'}
    assert dto['target_fields']['head']
    assert dto['target_fields']['line']
    for scope in ('head', 'line'):
        for item in dto['target_fields'][scope]:
            assert item['source'] == 'bo_metadata+field_policy'
            assert item['scope'] == scope
    assert set(dto['rule_permissions']) == {
        'source_read', 'target_create', 'target_update', 'append',
    }
    assert dto['append_available'] is True
    assert dto['append_blocked_reason'] == ''
    assert dto['blocked_reason'] == ''
    assert dto['effective_source'] == 'derived'

    # 来源标注覆盖全部契约自有键
    assert set(dto['field_sources']) == {
        'configurable_fields', 'derived_capabilities', 'flow_direction',
        'enums', 'target_fields', 'rule_permissions', 'append_available',
        'append_blocked_reason', 'blocked_reason', 'metadata_issues',
    }
    assert all(dto['field_sources'].values())


def test_effective_rule_derived_append_and_permissions(env):
    app_ds, platform_ds = env
    _rule(platform_ds, 'ui-single', target_line_bo='', head_fk_field='',
          split_key=[])
    _rule(platform_ds, 'ui-two')
    service = _service(app_ds, platform_ds)

    rules = {r['rule_id']: r for r in service.list_effective_rules()['rules']}
    single = rules['ui-single']
    assert single['derived_capabilities']['two_level'] is False
    assert single['derived_capabilities']['target_modes'] == ['create']
    assert single['append_available'] is False
    assert single['append_blocked_reason'] == 'DOC_FLOW_APPEND_UNSUPPORTED'
    assert single['blocked_reason'] == 'DOC_FLOW_APPEND_UNSUPPORTED'
    assert single['target_fields']['line'] == []

    denied = service.list_effective_rules(
        source_bo=SOURCE_BO,
        permissions_for=lambda rule: {
            'source_read': True, 'target_create': True,
            'target_update': False, 'append': False,
        })
    two = [r for r in denied['rules'] if r['rule_id'] == 'ui-two'][0]
    assert two['append_available'] is False
    assert two['append_blocked_reason'] == 'DOC_FLOW_FORBIDDEN'
    assert two['rule_permissions']['append'] is False


def test_effective_rules_tenant_override_priority_and_isolation(env):
    app_ds, platform_ds = env
    _rule(platform_ds, 'ui-tenant', display_fields=['order_no'])
    _rule(platform_ds, 'ui-tenant', tenant_id=1, display_fields=['item_name'])
    service = _service(app_ds, platform_ds)

    from meta.core.tenant_context import tenant_scope
    app_before = _snapshot(app_ds)
    platform_before = _snapshot(platform_ds)
    with tenant_scope(1):
        rows = service.list_effective_rules()['rules']
    assert len(rows) == 1
    assert rows[0]['tenant_id'] == 1
    assert rows[0]['display_fields'] == ['item_name']
    with tenant_scope(2):
        rows = service.list_effective_rules()['rules']
    assert len(rows) == 1
    assert rows[0]['tenant_id'] == 0
    assert rows[0]['display_fields'] == ['order_no']
    # 只读零写入
    assert _snapshot(app_ds) == app_before
    assert _snapshot(platform_ds) == platform_before


# ── U1-03 sources/query 上下文与已挂载 ───────────────────────────────────────

def test_query_sources_context_linked_and_metadata(env, monkeypatch):
    app_ds, platform_ds = env
    _rule(platform_ds)
    for idx, (no, qty) in enumerate((('SO-A', 10), ('SO-B', 90),
                                     ('SO-C', 50), ('SO-D', 100)), start=1):
        _insert_source(app_ds, idx, order_no=no, qty=qty)
    target_id = app_ds.insert('ui_deliveries', {'delivery_no': 'DN-1'})
    _insert_edge(app_ds, 'e-active', 2, target_id, status='active')
    # 非 active 边不是有效挂载判据
    _insert_edge(app_ds, 'e-rev', 4, target_id, status='reversed')
    service = _service(app_ds, platform_ds)

    app_before = _snapshot(app_ds)
    platform_before = _snapshot(platform_ds)
    select = service.query_sources('ui-rule', {
        'mode': 'select', 'target_bo': HEAD_BO, 'target_id': target_id,
        'head_context': {'target_id': target_id, 'target_bo': HEAD_BO},
    })
    assert [i['source_id'] for i in select['items']] == [4, 3, 2]
    assert select['columns'] == [
        {'field': 'order_no', 'label': 'order_no'},
        {'field': 'item_name', 'label': 'item_name'},
    ]
    by_id = {i['source_id']: i for i in select['items']}
    assert by_id[2]['already_linked'] is True
    assert by_id[2]['eligible'] is False
    assert by_id[2]['blocked_reason'] == 'DOC_FLOW_SOURCE_ALREADY_LINKED'
    assert by_id[4]['already_linked'] is False
    assert by_id[4]['eligible'] is True
    assert by_id[4]['blocked_reason'] == ''
    assert by_id[4]['remaining'] == pytest.approx(100.0)
    assert select['append_mode'] is False
    assert select['target_id'] == str(target_id)

    # append 缺省回退与 query/simulate 过滤一致（单函数）
    append = service.query_sources('ui-rule', {'mode': 'append'})
    assert [i['source_id'] for i in append['items']] == [4, 2]
    assert append['append_mode'] is True
    assert append['already_linked_checked'] is False

    _patch_rule_validation(monkeypatch)
    sim = service.simulate({
        'rule_id': 'ui-rule', 'mode': 'select',
        'sources': [{'source_id': i, 'quantity': 1} for i in (1, 2, 3, 4)],
    })
    assert [p['source_id'] for p in sim['previews']] == [4, 3, 2]
    assert sim['writes'] == 0
    # 只读零写入（含边表/目标表/规则表）
    assert _snapshot(app_ds) == app_before
    assert _snapshot(platform_ds) == platform_before


def test_query_sources_append_head_context_mismatch_blocks_candidate(env):
    app_ds, platform_ds = env
    _rule(platform_ds)
    for idx, (no, qty) in enumerate((('SO-A', 10), ('SO-B', 90),
                                     ('SO-C', 50), ('SO-D', 100)), start=1):
        _insert_source(app_ds, idx, order_no=no, qty=qty)
    service = _service(app_ds, platform_ds)
    result = service.query_sources('ui-rule', {
        'mode': 'append',
        'target_bo': HEAD_BO,
        'target_id': 999,
        'head_context': {
            'target_id': 999,
            'target_bo': HEAD_BO,
            'order_no': 'SO-B',
        },
    })
    assert [i['source_id'] for i in result['items']] == [4, 2]
    by_id = {i['source_id']: i for i in result['items']}
    assert by_id[4]['head_context_match'] is False
    assert by_id[4]['eligible'] is False
    assert by_id[4]['blocked_reason'] == '目标单头字段与源行分组键不一致'
    assert by_id[2]['head_context_match'] is True
    assert by_id[2]['eligible'] is True


def test_derive_revalidates_append_condition_and_head_context(env, monkeypatch):
    from meta.services.doc_flow_service import DocFlowServiceError

    app_ds, platform_ds = env
    _rule(platform_ds)
    _insert_source(app_ds, 1, order_no='SO-A', qty=100)
    _insert_source(app_ds, 3, order_no='SO-C', qty=50)
    app_ds.insert('ui_deliveries', {
        'id': 900, 'delivery_no': 'DN-9', 'order_no': 'SO-B',
    })
    _patch_rule_validation(monkeypatch)
    service = _service(app_ds, platform_ds)

    before = _snapshot(app_ds)
    # append 条件 quantity>=90：qty=50 的源行被拒绝且零写入
    with pytest.raises(DocFlowServiceError) as exc:
        service.derive({
            'rule_id': 'ui-rule',
            'sources': [{'source_id': 3, 'quantity': 5}],
            'target': {'mode': 'append', 'id': 900},
        })
    assert exc.value.code == 'DOC_FLOW_SELECTION_INVALID'
    assert exc.value.status == 409
    assert _snapshot(app_ds) == before

    # 目标单头 order_no=SO-B 与源行 SO-A 分组键不一致：拒绝且零写入
    with pytest.raises(DocFlowServiceError) as exc:
        service.derive({
            'rule_id': 'ui-rule',
            'sources': [{'source_id': 1, 'quantity': 5}],
            'target': {'mode': 'append', 'id': 900},
        })
    assert exc.value.code == 'DOC_FLOW_HEAD_CONTEXT_MISMATCH'
    assert exc.value.status == 409
    assert exc.value.details['field'] == 'order_no'
    assert _snapshot(app_ds) == before


def test_query_sources_validation_fail_closed(env):
    app_ds, platform_ds = env
    _rule(platform_ds)
    _rule(platform_ds, 'ui-single', target_line_bo='', head_fk_field='',
          split_key=[], target_doc_type='delivery')
    service = _service(app_ds, platform_ds)
    from meta.services.doc_flow_service import DocFlowServiceError

    with pytest.raises(DocFlowServiceError) as exc:
        service.query_sources('ui-rule', {'mode': 'select', 'unknown_key': 1})
    assert exc.value.code == 'DOC_FLOW_WORKBENCH_PARAM_UNKNOWN'
    assert exc.value.status == 400
    assert exc.value.details['path'] == 'unknown_key'
    assert exc.value.details['fix_hint']

    with pytest.raises(DocFlowServiceError) as exc:
        service.query_sources('ui-single', {'mode': 'append'})
    assert exc.value.code == 'DOC_FLOW_APPEND_UNSUPPORTED'
    assert exc.value.status == 409

    with pytest.raises(DocFlowServiceError) as exc:
        service.query_sources('ui-single', {
            'mode': 'select',
            'head_context': {'target_doc_type': 'wrong'},
        })
    assert exc.value.code == 'DOC_FLOW_HEAD_CONTEXT_MISMATCH'
    assert exc.value.details['field'] == 'target_doc_type'


# ── U1-04 simulate 分组草稿 / group_overrides / 与 derive 一致 ───────────────

def _agg_rule(platform_ds, rule_id='ui-agg'):
    _rule(
        platform_ds, rule_id,
        copied_fields=['item_name', 'unit'],
        aggregation={
            'qty': {'op': 'sum', 'source_field': 'quantity'},
            'amount': {'op': 'sum', 'source_field': 'amount'},
            'line_count': {'op': 'count'},
            'item_name': {'op': 'join', 'source_field': 'item_name',
                          'separator': ','},
        })


def test_simulate_groups_overrides_zero_write_and_derive_parity(env, monkeypatch):
    app_ds, platform_ds = env
    _agg_rule(platform_ds)
    _insert_source(app_ds, 1, order_no='SO-M', qty=4, amount=40, item_name='A')
    _insert_source(app_ds, 2, order_no='SO-M', qty=6, amount=60, item_name='B')
    _insert_source(app_ds, 3, order_no='SO-N', qty=5, amount=50, item_name='C')
    _patch_rule_validation(monkeypatch)
    service = _service(app_ds, platform_ds)
    sources = [{'source_id': 1, 'quantity': 4},
               {'source_id': 2, 'quantity': 6},
               {'source_id': 3, 'quantity': 5}]

    app_before = _snapshot(app_ds)
    platform_before = _snapshot(platform_ds)
    sim = service.simulate({'rule_id': 'ui-agg', 'sources': sources})
    assert sim['writes'] == 0
    assert _snapshot(app_ds) == app_before
    assert _snapshot(platform_ds) == platform_before
    groups = {g['split_key_values']['order_no']: g for g in sim['groups']}
    assert set(groups) == {'SO-M', 'SO-N'}
    assert groups['SO-M']['row_count'] == 2
    assert groups['SO-M']['quantity_total'] == pytest.approx(10.0)
    assert groups['SO-M']['target_fields']['qty'] == pytest.approx(10.0)
    assert groups['SO-M']['target_fields']['line_count'] == 2
    assert groups['SO-N']['target_fields']['qty'] == pytest.approx(5.0)
    assert sim['summary']['group_count'] == 2
    assert sim['summary']['row_count'] == 3
    assert sim['summary']['quantity_total'] == pytest.approx(15.0)
    assert sim['summary']['writes'] == 0
    gm = groups['SO-M']['group_key']
    gn = groups['SO-N']['group_key']
    assert gm not in ('', 'SO-M') and gn not in ('', 'SO-N')

    # 草稿覆盖：头字段覆盖 + 整组排除（不落库）
    overridden = service.simulate({
        'rule_id': 'ui-agg', 'sources': sources,
        'group_overrides': [
            {'group_key': gm, 'head': {'delivery_no': 'OV-1'}},
            {'group_key': gn, 'exclude': True},
        ],
    })
    assert _snapshot(app_ds) == app_before
    out = {g['group_key']: g for g in overridden['groups']}
    assert out[gm]['head']['delivery_no'] == 'OV-1'
    assert out[gn]['excluded'] is True
    summary = overridden['summary']
    assert summary['included_group_count'] == 1
    assert summary['excluded_group_count'] == 1
    assert summary['included_row_count'] == 2
    assert summary['excluded_row_count'] == 1
    assert summary['quantity_total'] == pytest.approx(10.0)
    assert summary['excluded_quantity_total'] == pytest.approx(5.0)
    assert summary['writes'] == 0
    assert all(p.get('excluded') for p in overridden['previews']
               if p['source_id'] == 3)

    # 与 derive 的分组/字段/数量一致；group_key 不落任何持久化行
    from meta.core.doc_flow_batch_engine import derive_batch
    derive_batch(app_ds, platform_ds, 'ui-agg', sources)
    line_rows = app_ds.execute(
        'SELECT qty, line_count, item_name FROM ui_delivery_lines').fetchall()
    derived = sorted((round(float(r[0]), 6), int(r[1]), str(r[2]))
                     for r in line_rows)
    simulated = sorted(
        (round(float(g['target_fields']['qty']), 6),
         int(g['target_fields']['line_count']),
         str(g['target_fields']['item_name']))
        for g in sim['groups'])
    assert derived == simulated
    dumped_app = repr(_snapshot(app_ds))
    dumped_platform = repr(_snapshot(platform_ds))
    assert gm not in dumped_app and gm not in dumped_platform
    assert gn not in dumped_app and gn not in dumped_platform


def test_simulate_group_overrides_and_params_fail_closed(env, monkeypatch):
    app_ds, platform_ds = env
    _agg_rule(platform_ds)
    _insert_source(app_ds, 1, order_no='SO-M', qty=4, amount=40)
    _patch_rule_validation(monkeypatch)
    service = _service(app_ds, platform_ds)
    from meta.services.doc_flow_service import DocFlowServiceError

    base = service.simulate({
        'rule_id': 'ui-agg', 'sources': [{'source_id': 1, 'quantity': 4}]})
    gk = base['groups'][0]['group_key']

    with pytest.raises(DocFlowServiceError) as exc:
        service.simulate({
            'rule_id': 'ui-agg',
            'sources': [{'source_id': 1, 'quantity': 4}],
            'group_overrides': [{'group_key': 'no-such-group',
                                 'exclude': True}],
        })
    assert exc.value.code == 'DOC_FLOW_GROUP_OVERRIDE_INVALID'
    assert exc.value.details['group_key'] == 'no-such-group'
    assert exc.value.details['row'] == 0
    assert exc.value.details['field'] == 'group_key'

    with pytest.raises(DocFlowServiceError) as exc:
        service.simulate({
            'rule_id': 'ui-agg',
            'sources': [{'source_id': 1, 'quantity': 4}],
            'group_overrides': [
                {'group_key': gk, 'head': {'no_such_field': 1}}],
        })
    assert exc.value.code == 'DOC_FLOW_GROUP_OVERRIDE_INVALID'
    assert exc.value.details['group_key'] == gk
    assert exc.value.details['field'] == 'no_such_field'

    with pytest.raises(DocFlowServiceError) as exc:
        service.simulate({
            'rule_id': 'ui-agg',
            'sources': [{'source_id': 1, 'quantity': 4}],
            'extra_param': True,
        })
    assert exc.value.code == 'DOC_FLOW_WORKBENCH_PARAM_UNKNOWN'
    assert exc.value.details['path'] == 'extra_param'


def test_candidate_filter_single_assertion_across_query_simulate_derive(
        env, monkeypatch):
    app_ds, platform_ds = env
    _rule(platform_ds, 'ui-filter', condition='source.quantity >= 50',
          selection_conditions={'select': 'source.quantity >= 50',
                                'append': 'source.quantity >= 90'})
    _insert_source(app_ds, 1, order_no='SO-X', qty=10)
    _insert_source(app_ds, 2, order_no='SO-Y', qty=90)
    _patch_rule_validation(monkeypatch)
    service = _service(app_ds, platform_ds)

    query_ids = [i['source_id'] for i in service.query_sources(
        'ui-filter', {'mode': 'select'})['items']]
    sim = service.simulate({
        'rule_id': 'ui-filter', 'mode': 'select',
        'sources': [{'source_id': 1, 'quantity': 1},
                    {'source_id': 2, 'quantity': 1}],
    })
    sim_ids = [p['source_id'] for p in sim['previews']]
    assert query_ids == sim_ids == [2]
    filtered = [w for w in sim['warnings']
                if w['code'] == 'DOC_FLOW_SOURCE_FILTERED']
    assert [(w['source_id'], w['reason']) for w in filtered] == [
        (1, 'expression')]
    assert sim['writes'] == 0

    from meta.core.doc_flow_batch_engine import derive_batch
    derive_batch(app_ds, platform_ds, 'ui-filter', [
        {'source_id': 1, 'quantity': 1},
        {'source_id': 2, 'quantity': 1},
    ])
    edge_sources = [r[0] for r in app_ds.execute(
        "SELECT source_id FROM doc_flow_edges WHERE rule_id = 'ui-filter' "
        "AND status = 'active'").fetchall()]
    assert edge_sources == ['2']
    # 多规则隔离：另一条规则不会混入本规则分组
    _rule(platform_ds, 'ui-other', split_key=['order_no'])
    sim_other = service.simulate({
        'rule_id': 'ui-other', 'sources': [{'source_id': 2, 'quantity': 1}]})
    assert sim_other['rule_id'] == 'ui-other'
    assert all(set(g['source_ids']) == {2} for g in sim_other['groups'])


# ── U1-05/06 错误码注册 / 字段守卫 ──────────────────────────────────────────

def test_workbench_error_codes_and_fix_hints_registered():
    from meta.core.doc_flow_workbench_contract import WORKBENCH_ERRORS
    from meta.core.error_codes import ERROR_HTTP_STATUS, ErrorCode
    from meta.core.error_fix_hints import FIX_HINTS

    required = {
        'DOC_FLOW_TARGET_NOT_SAVED', 'DOC_FLOW_APPEND_UNSUPPORTED',
        'DOC_FLOW_SOURCE_ALREADY_LINKED', 'DOC_FLOW_GROUP_OVERRIDE_INVALID',
        'DOC_FLOW_HEAD_CONTEXT_MISMATCH', 'DOC_FLOW_QTY_EXCEEDED',
    }
    enum_values = {item.value for item in ErrorCode}
    assert required <= enum_values
    assert required <= set(ERROR_HTTP_STATUS)
    assert required <= set(FIX_HINTS)
    assert required <= set(WORKBENCH_ERRORS)
    for code in required:
        assert ERROR_HTTP_STATUS[code] in (400, 403, 409)
        assert FIX_HINTS[code]['fix_hint']
        assert WORKBENCH_ERRORS[code]['fix_hint'] == FIX_HINTS[code]['fix_hint']


def test_field_registry_ui_contract_consumer_owner_exists():
    from meta.core import doc_flow_rule_fields as fields
    owners = fields.CONSUMER_OWNERS
    assert owners.get('ui_contract') == 'meta/core/doc_flow_workbench_contract.py'
    assert (_ROOT / owners['ui_contract']).exists()
    assert 'ui_contract' in fields.FIELD_CONSUMERS['aggregation']
    assert 'service' in fields.FIELD_CONSUMERS['aggregation']


# ── U3-04 derive 写侧：覆写/排除/幂等/审计/全成全败 ───────────────────────────

def test_derive_u3_group_overrides_exclude_and_audit(env, monkeypatch):
    from meta.services.doc_flow_service import DocFlowServiceError

    app_ds, platform_ds = env
    _agg_rule(platform_ds)
    _insert_source(app_ds, 1, order_no='SO-M', qty=4, amount=40, item_name='A')
    _insert_source(app_ds, 2, order_no='SO-M', qty=6, amount=60, item_name='B')
    _insert_source(app_ds, 3, order_no='SO-N', qty=5, amount=50, item_name='C')
    _patch_rule_validation(monkeypatch)
    service = _service(app_ds, platform_ds)
    sources = [{'source_id': 1, 'quantity': 4},
               {'source_id': 2, 'quantity': 6},
               {'source_id': 3, 'quantity': 5}]
    sim = service.simulate({'rule_id': 'ui-agg', 'sources': sources})
    groups = {g['split_key_values']['order_no']: g for g in sim['groups']}
    gm = groups['SO-M']['group_key']
    gn = groups['SO-N']['group_key']

    result = service.derive({
        'rule_id': 'ui-agg',
        'sources': sources,
        'target': {'mode': 'create', 'data': {'delivery_no': 'DH-BASE'}},
        'group_overrides': [
            {'group_key': gm, 'head': {'delivery_no': 'OV-M'}},
            {'group_key': gn, 'exclude': True},
        ],
    }, derived_by='alice')
    assert result['totals'] == {
        'requested': 2, 'written': 2, 'replayed': 0}
    assert len(result['target']['ids']) == 1
    heads = app_ds.execute(
        'SELECT id, delivery_no FROM ui_deliveries').fetchall()
    assert len(heads) == 1
    assert str(heads[0][1]) == 'OV-M'
    lines = app_ds.execute(
        'SELECT qty, line_count, amount FROM ui_delivery_lines').fetchall()
    assert len(lines) == 1
    assert float(lines[0][0]) == pytest.approx(10.0)
    assert int(lines[0][1]) == 2
    assert float(lines[0][2]) == pytest.approx(100.0)
    edges = app_ds.execute(
        'SELECT source_id, edge_kind, reverses_edge_id, derived_by, status '
        'FROM doc_flow_edges ORDER BY source_id').fetchall()
    assert [(str(e[0]), e[1], e[2], e[3], e[4]) for e in edges] == [
        ('1', 'normal', '', 'alice', 'active'),
        ('2', 'normal', '', 'alice', 'active'),
    ]

    # 越权/未知分组/非法字段 → fail-closed 零写入
    before = _snapshot(app_ds)
    with pytest.raises(DocFlowServiceError) as exc:
        service.derive({
            'rule_id': 'ui-agg', 'sources': sources,
            'group_overrides': [{'group_key': 'no-such-group',
                                 'exclude': True}]})
    assert exc.value.code == 'DOC_FLOW_GROUP_OVERRIDE_INVALID'
    assert exc.value.details['group_key'] == 'no-such-group'
    assert exc.value.details['row'] == 0
    assert exc.value.details['field'] == 'group_key'
    assert _snapshot(app_ds) == before

    with pytest.raises(DocFlowServiceError) as exc:
        service.derive({
            'rule_id': 'ui-agg', 'sources': sources,
            'group_overrides': [{'group_key': gm,
                                 'head': {'no_such_field': 1}}]})
    assert exc.value.code == 'DOC_FLOW_GROUP_OVERRIDE_INVALID'
    assert exc.value.details['field'] == 'no_such_field'
    assert _snapshot(app_ds) == before

    # 行字段用于组头覆盖 → 越权拒绝
    with pytest.raises(DocFlowServiceError) as exc:
        service.derive({
            'rule_id': 'ui-agg', 'sources': sources,
            'group_overrides': [{'group_key': gm, 'head': {'qty': 1}}]})
    assert exc.value.code == 'DOC_FLOW_GROUP_OVERRIDE_INVALID'
    assert exc.value.details['field'] == 'qty'
    assert _snapshot(app_ds) == before

    # target.data 未知字段 → 拒绝
    with pytest.raises(DocFlowServiceError) as exc:
        service.derive({
            'rule_id': 'ui-agg', 'sources': sources,
            'target': {'mode': 'create', 'data': {'no_such_field': 1}}})
    assert exc.value.code == 'DOC_FLOW_TARGET_MODE_INVALID'
    assert _snapshot(app_ds) == before

    # 全部组被排除 → 无可派生项，零写入
    exclusions = [{'group_key': g['group_key'], 'exclude': True}
                  for g in sim['groups']]
    with pytest.raises(DocFlowServiceError) as exc:
        service.derive({'rule_id': 'ui-agg', 'sources': sources,
                        'group_overrides': exclusions})
    assert exc.value.code == 'DOC_FLOW_QTY_INVALID'
    assert _snapshot(app_ds) == before

    # 任一源行超量 → 整批回滚，已有合法组也不落库
    with pytest.raises(DocFlowServiceError) as exc:
        service.derive({
            'rule_id': 'ui-agg',
            'sources': [{'source_id': 2, 'quantity': 6},
                        {'source_id': 3, 'quantity': 99}]})
    assert exc.value.code == 'DOC_FLOW_QTY_EXCEEDED'
    assert _snapshot(app_ds) == before


def test_derive_u3_append_line_overrides_and_replay_idempotent(
        env, monkeypatch):
    from meta.services.doc_flow_service import DocFlowServiceError

    app_ds, platform_ds = env
    _rule(platform_ds, 'ui-line', copied_fields=['item_name', 'unit'])
    _insert_source(app_ds, 1, order_no='SO-A', qty=100, item_name='A')
    _patch_rule_validation(monkeypatch)
    service = _service(app_ds, platform_ds)
    app_ds.insert('ui_deliveries', {'id': 900, 'delivery_no': 'KEEP'})

    payload = {
        'rule_id': 'ui-line',
        'sources': [{'source_id': 1, 'quantity': 5}],
        'target': {'mode': 'append', 'id': 900,
                   'data': {'item_name': 'OVR'}},
    }
    result = service.derive(payload, derived_by='bob')
    assert result['totals'] == {'requested': 1, 'written': 1, 'replayed': 0}
    assert result['target']['ids'] == [900]
    lines = app_ds.execute(
        'SELECT delivery_id, item_name, qty FROM ui_delivery_lines'
    ).fetchall()
    assert len(lines) == 1
    assert int(lines[0][0]) == 900
    assert str(lines[0][1]) == 'OVR'
    assert float(lines[0][2]) == pytest.approx(5.0)
    head = app_ds.execute(
        'SELECT delivery_no FROM ui_deliveries WHERE id = 900').fetchone()
    assert str(head[0]) == 'KEEP'
    edge = app_ds.execute(
        'SELECT id, quantity, derived_by, edge_kind, reverses_edge_id '
        'FROM doc_flow_edges').fetchone()
    assert float(edge[1]) == pytest.approx(5.0)
    assert str(edge[2]) == 'bob'
    assert (edge[3], edge[4]) == ('normal', '')

    # 同 7 元组重放：不新增边/行，原边不被修改
    replay = service.derive({
        'rule_id': 'ui-line',
        'sources': [{'source_id': 1, 'quantity': 5}],
        'target': {'mode': 'append', 'id': 900,
                   'data': {'item_name': 'OVR'}},
    }, derived_by='carol')
    assert replay['totals'] == {
        'requested': 1, 'written': 0, 'replayed': 1}
    edges = app_ds.execute(
        'SELECT id, quantity, derived_by FROM doc_flow_edges').fetchall()
    assert len(edges) == 1
    assert float(edges[0][1]) == pytest.approx(5.0)
    assert str(edges[0][2]) == 'bob'
    assert app_ds.execute(
        'SELECT COUNT(*) FROM ui_delivery_lines').fetchone()[0] == 1

    # 头行模式同源行同单头不同数量：拒绝且零写入（既有边不变）
    before_mismatch = _snapshot(app_ds)
    with pytest.raises(DocFlowServiceError) as exc:
        service.derive({
            'rule_id': 'ui-line',
            'sources': [{'source_id': 1, 'quantity': 3}],
            'target': {'mode': 'append', 'id': 900},
        }, derived_by='carol')
    assert exc.value.code == 'HEAD_LINE_MULTI_NOT_SUPPORTED'
    assert _snapshot(app_ds) == before_mismatch

    # append 仅允许行字段覆盖：头字段/组头覆盖被拒且零写入
    before = _snapshot(app_ds)
    gk = service.simulate({
        'rule_id': 'ui-line',
        'sources': [{'source_id': 1, 'quantity': 1}],
    })['groups'][0]['group_key']
    with pytest.raises(DocFlowServiceError) as exc:
        service.derive({
            'rule_id': 'ui-line',
            'sources': [{'source_id': 1, 'quantity': 1}],
            'target': {'mode': 'append', 'id': 900,
                       'data': {'delivery_no': 'HACK'}}})
    assert exc.value.code == 'DOC_FLOW_TARGET_MODE_INVALID'
    with pytest.raises(DocFlowServiceError) as exc:
        service.derive({
            'rule_id': 'ui-line',
            'sources': [{'source_id': 1, 'quantity': 1}],
            'target': {'mode': 'append', 'id': 900},
            'group_overrides': [{'group_key': gk,
                                 'head': {'delivery_no': 'HACK'}}]})
    assert exc.value.code == 'DOC_FLOW_GROUP_OVERRIDE_INVALID'
    assert exc.value.details['field'] == 'delivery_no'
    assert _snapshot(app_ds) == before


def test_derive_u3_structured_identity_ignores_reversed_edges(env, monkeypatch):
    app_ds, platform_ds = env
    _rule(platform_ds, 'ui-line', copied_fields=['item_name', 'unit'])
    _insert_source(app_ds, 1, order_no='SO-A', qty=100, item_name='A')
    _patch_rule_validation(monkeypatch)
    service = _service(app_ds, platform_ds)
    app_ds.insert('ui_deliveries', {'id': 900, 'delivery_no': 'KEEP'})
    # 历史冲销边（同 7 元组但结构化身份非 normal）不构成幂等命中
    app_ds.insert('doc_flow_edges', {
        'id': 'rev-edge-1', 'source_bo': SOURCE_BO, 'source_id': '1',
        'source_item': '', 'target_bo': HEAD_BO,
        'target_id': '900', 'target_item': '', 'quantity': 5.0,
        'amount': 0.0, 'currency': '', 'unit': 'PCS',
        'quantity_sign': 'normal', 'rule_id': 'ui-line',
        'derived_at': '2026-12-22T00:00:00', 'derived_by': 'legacy',
        'status': 'active', 'pool': 'ui_pool', 'tenant_id': 1,
        'edge_kind': 'reversal', 'reverses_edge_id': '',
    })
    result = service.derive({
        'rule_id': 'ui-line',
        'sources': [{'source_id': 1, 'quantity': 5}],
        'target': {'mode': 'append', 'id': 900},
    }, derived_by='bob')
    assert result['totals']['written'] == 1
    assert result['totals']['replayed'] == 0
    active_normal = app_ds.execute(
        "SELECT COUNT(*) FROM doc_flow_edges WHERE rule_id='ui-line' "
        "AND edge_kind='normal' AND COALESCE(reverses_edge_id,'')='' "
        "AND status='active'").fetchone()[0]
    assert active_normal == 1
