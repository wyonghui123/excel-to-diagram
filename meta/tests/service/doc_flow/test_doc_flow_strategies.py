# -*- coding: utf-8 -*-
"""[L25 S7-02/03/04] 类型映射 / 选单过滤排序 / 合并聚合 + 校验。"""
from __future__ import annotations

import pytest

from meta.core.doc_conversion_contract import validate_rule_definition
from meta.core.doc_flow_derive_engine import DocFlowDeriveError
from meta.core.doc_flow_rule_store import ensure_doc_flow_rule_table, upsert_rules
from meta.core.doc_flow_schema import ensure_doc_flow_edge_tables
from meta.core.models import FieldType, MetaField, MetaObject
from meta.tests import test_db_support as _tds

pytestmark = pytest.mark.unit

SOURCE_BO = 's7_order_line'
HEAD_BO = 's7_invoice'
LINE_BO = 's7_invoice_line'
BO_IDS = (SOURCE_BO, HEAD_BO, LINE_BO)


def _field(fid, ftype, **kw):
    return MetaField(id=fid, name=fid, field_type=ftype, db_column=fid, **kw)


def _metas():
    source = MetaObject(
        id=SOURCE_BO, name='S7 销售行', table_name='s7_so_lines',
        fields=[
            _field('id', FieldType.INTEGER, required=True, unique=True),
            _field('order_no', FieldType.STRING),
            _field('item_name', FieldType.STRING),
            _field('unit', FieldType.STRING),
            _field('quantity', FieldType.FLOAT, required=True),
            _field('amount', FieldType.FLOAT),
            _field('doc_type', FieldType.STRING),
            _field('line_type_id', FieldType.STRING),
        ])
    head = MetaObject(
        id=HEAD_BO, name='S7 发票头', table_name='s7_invoices',
        fields=[
            _field('id', FieldType.INTEGER, required=True, unique=True),
            _field('invoice_no', FieldType.STRING),
            _field('order_no', FieldType.STRING),
            _field('created_at', FieldType.DATETIME),
            _field('updated_at', FieldType.DATETIME),
        ])
    line = MetaObject(
        id=LINE_BO, name='S7 发票行', table_name='s7_invoice_lines',
        fields=[
            _field('id', FieldType.INTEGER, required=True, unique=True),
            _field('invoice_id', FieldType.INTEGER),
            _field('line_no', FieldType.INTEGER),
            _field('item_name', FieldType.STRING),
            _field('unit', FieldType.STRING),
            _field('qty', FieldType.FLOAT),
            _field('amount', FieldType.FLOAT),
            _field('avg_qty', FieldType.FLOAT),
            _field('min_amt', FieldType.FLOAT),
            _field('max_amt', FieldType.FLOAT),
            _field('line_count', FieldType.INTEGER),
            _field('doc_type', FieldType.STRING),
            _field('line_type_id', FieldType.STRING),
            _field('created_at', FieldType.DATETIME),
            _field('updated_at', FieldType.DATETIME),
        ])
    return source, head, line


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    from meta.core.datasource import _clear_data_source_cache_for_testing
    monkeypatch.setenv('SQLITE_DB_DIR', str(tmp_path / 'db'))
    monkeypatch.delenv('APP_DB_ROUTING', raising=False)
    monkeypatch.delenv('ENABLED_APPS', raising=False)
    _clear_data_source_cache_for_testing()
    yield
    from meta.core.models import registry
    for bo_id in BO_IDS:
        registry._objects.pop(bo_id, None)
    _clear_data_source_cache_for_testing()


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


def _rule(platform_ds, rule_id='s7-strategy', **overrides):
    base = {
        'rule_id': rule_id, 'source_bo': SOURCE_BO, 'target_bo': HEAD_BO,
        'target_line_bo': LINE_BO, 'head_fk_field': 'invoice_id',
        'source_qty_field': 'quantity', 'target_qty_field': 'qty',
        'pool': 'billing', 'split_key': ['order_no'],
    }
    base.update(overrides)
    upsert_rules(platform_ds, [base])
    return rule_id


def _insert_source(app_ds, row_id, *, order_no='SO-1', qty=10,
                   amount=100, doc_type='sales', line_type='normal',
                   item_name='A', unit='PCS'):
    app_ds.insert('s7_so_lines', {
        'id': row_id, 'order_no': order_no, 'item_name': item_name,
        'unit': unit, 'quantity': qty, 'amount': amount,
        'doc_type': doc_type, 'line_type_id': line_type,
    })


def _derive(app_ds, platform_ds, rule_id, items, **kwargs):
    from meta.core.doc_flow_batch_engine import derive_batch
    return derive_batch(app_ds, platform_ds, rule_id, items, **kwargs)


def _rows(app_ds, bo_id, where=None, params=()):
    from meta.core.meta_repository import MetaRepository
    repo = MetaRepository(app_ds, bo_id)
    return repo.query(where, params) if where else repo.query()


# ── 校验 ─────────────────────────────────────────────────────────────────────

def test_strategy_validation_rules():
    def base(**overrides):
        rule = {
            'rule_id': 's7-val', 'source_bo': 'shipment_line',
            'target_bo': 'inventory_transaction',
            'source_qty_field': 'qty', 'target_qty_field': 'qty',
            'pool': 'inventory_issue',
        }
        rule.update(overrides)
        return rule

    def codes(rule):
        return {i['code'] for i in validate_rule_definition(rule)}

    assert 'DOC_FLOW_EXPRESSION_INVALID' in codes(base(
        selection_conditions={'select': 'source.qty >>'}))
    assert 'DOC_FLOW_EXPRESSION_FIELD_UNKNOWN' in codes(base(
        selection_conditions={'select': 'source.no_such_field > 0'}))
    assert 'DOC_FLOW_SELECTION_INVALID' in codes(base(
        selection_conditions={'unknown_mode': 'source.qty > 0'}))
    assert 'DOC_FLOW_SORT_FIELD_MISSING' in codes(base(
        sort_by=[{'field': 'no_such_field', 'direction': 'asc'}]))
    assert 'DOC_FLOW_SORT_INVALID' in codes(base(
        sort_by=[{'field': 'qty', 'direction': 'up'}]))
    assert 'DOC_FLOW_TYPE_INVALID' in codes(base(source_doc_type=123))
    # 聚合校验
    assert 'DOC_FLOW_AGGREGATION_NEEDS_SPLIT_KEY' in codes(base(
        aggregation={'qty': {'op': 'sum', 'source_field': 'qty'}}))
    with_split = {'split_key': ['item_id']}
    assert 'DOC_FLOW_AGGREGATION_INVALID' in codes(base(
        **with_split, aggregation={'qty': {'op': 'bad'}}))
    assert 'DOC_FLOW_AGGREGATION_INVALID' in codes(base(
        **with_split, aggregation={'qty': {'op': 'sum'}}))
    assert 'DOC_FLOW_AGGREGATION_SOURCE_MISSING' in codes(base(
        **with_split, aggregation={'qty': {'op': 'sum',
                                           'source_field': 'ghost'}}))
    assert 'DOC_FLOW_AGGREGATION_INVALID' in codes(base(
        **with_split, aggregation={'qty': {'op': 'sum', 'source_field': 'qty'},
                                   'code': {'op': 'join', 'source_field': 'remark'}}))
    # 旧 merge 字段：非默认拒绝且 fix_hint 指向 aggregation
    issues = validate_rule_definition(base(merge_key=['a']))
    merge_issue = [i for i in issues if i['code'] == 'DOC_FLOW_MERGE_LEGACY_UNSUPPORTED']
    assert merge_issue and 'aggregation' in merge_issue[0]['fix_hint']


# ── 类型映射 ─────────────────────────────────────────────────────────────────

def test_type_mapping_filter_default_and_reject(env):
    app_ds, platform_ds = env
    _rule(platform_ds, 's7-type',
          source_doc_type='sales', source_line_type='normal',
          target_doc_type='invoice', target_line_type='std')
    _insert_source(app_ds, 1, doc_type='sales', line_type='normal')
    batch = _derive(app_ds, platform_ds, 's7-type',
                    [{'source_id': 1, 'quantity': 5}])
    assert batch.total_edges == 1
    line = _rows(app_ds, LINE_BO)
    assert line[0]['doc_type'] == 'invoice'
    assert line[0]['line_type_id'] == 'std'

    # 来源类型不匹配：明确报错、零写入
    _insert_source(app_ds, 2, order_no='SO-2',
                   doc_type='purchase', line_type='normal')
    with pytest.raises(DocFlowDeriveError) as exc:
        _derive(app_ds, platform_ds, 's7-type',
                [{'source_id': 2, 'quantity': 5}])
    assert exc.value.code == 'DOC_FLOW_RULE_INVALID'
    assert '来源单据类型不匹配' in exc.value.message
    assert len(_rows(app_ds, LINE_BO)) == 1

    # /sources 列表也按规则声明的源类型过滤（仅 sales 行可见）
    from meta.services.doc_flow_service import DocFlowService
    listed = DocFlowService(app_ds, platform_ds).list_sources(
        's7-type', include_zero_open=True, page_size=50)
    assert [item['source_id'] for item in listed['items']] == [1]
    assert listed['type_mapping']['source_doc_type'] == 'sales'

    # 空声明：不限制、不设默认（兼容旧规则）
    _rule(platform_ds, 's7-type-empty')
    _insert_source(app_ds, 3, order_no='SO-3', doc_type='purchase')
    batch3 = _derive(app_ds, platform_ds, 's7-type-empty',
                     [{'source_id': 3, 'quantity': 5}])
    assert batch3.total_edges == 1
    assert _rows(app_ds, LINE_BO, 'id = ?',
                 (batch3.results[0].target_id,))[0]['doc_type'] is None


# ── 排序 / 选单 / 追加 ───────────────────────────────────────────────────────

def test_sort_by_stable_order_in_derive_and_query(env, monkeypatch):
    from meta.services.doc_flow_service import DocFlowService
    app_ds, platform_ds = env
    _rule(platform_ds, 's7-sort',
          split_key=[],
          sort_by=[{'field': 'order_no', 'direction': 'desc'}],
          selection_conditions={'select': 'source.quantity >= 50',
                                'append': 'source.quantity >= 90'})
    for idx, (no, qty) in enumerate((('SO-A', 10), ('SO-B', 90),
                                     ('SO-C', 50), ('SO-D', 100)), start=1):
        _insert_source(app_ds, idx, order_no=no, qty=qty)
    batch = _derive(app_ds, platform_ds, 's7-sort', [
        {'source_id': 1, 'quantity': 1},
        {'source_id': 2, 'quantity': 1},
        {'source_id': 3, 'quantity': 1},
        {'source_id': 4, 'quantity': 1},
    ])
    assert [r.source_id for r in batch.results] == [4, 3, 2, 1]

    monkeypatch.setattr(
        'meta.core.doc_conversion_contract.validate_rule_definition',
        lambda *a, **kw: [])
    service = DocFlowService(app_ds, platform_ds)
    select = service.query_sources('s7-sort', {'mode': 'select'})
    assert [i['source_id'] for i in select['items']] == [4, 3, 2]
    assert select['total'] == 3 and select['filtered'] == 1
    append = service.query_sources('s7-sort', {'mode': 'append'})
    assert [i['source_id'] for i in append['items']] == [4, 2]
    assert append['append_mode'] is True
    push = service.query_sources('s7-sort', {'mode': 'push'})
    assert [i['source_id'] for i in push['items']] == [4, 3, 2, 1]

    sim = service.simulate({
        'rule_id': 's7-sort', 'mode': 'select',
        'sources': [{'source_id': 1, 'quantity': 1},
                    {'source_id': 2, 'quantity': 1},
                    {'source_id': 3, 'quantity': 1},
                    {'source_id': 4, 'quantity': 1}],
    })
    assert [p['source_id'] for p in sim['previews']] == [4, 3, 2]
    assert sim['writes'] == 0
    assert sim['mode'] == 'select'

    # /sources 类型筛选与 rule_id 过滤
    typed = service.list_sources('s7-sort', filters={
        'source_doc_type': 'sales', 'rule_id': 'other-rule'})
    assert typed['items'] == [] and typed.get('type_mapping')


# ── 合并聚合 ─────────────────────────────────────────────────────────────────

def test_aggregation_ops_and_conservation(env, monkeypatch):
    app_ds, platform_ds = env
    aggregation = {
        'qty': {'op': 'sum', 'source_field': 'quantity'},
        'amount': {'op': 'sum', 'source_field': 'amount'},
        'avg_qty': {'op': 'avg', 'source_field': 'quantity'},
        'min_amt': {'op': 'min', 'source_field': 'amount'},
        'max_amt': {'op': 'max', 'source_field': 'amount'},
        'line_count': {'op': 'count'},
        'item_name': {'op': 'join', 'source_field': 'item_name',
                      'separator': ','},
    }
    _rule(platform_ds, 's7-agg', copied_fields=['item_name', 'unit'],
          aggregation=aggregation)
    _insert_source(app_ds, 1, order_no='SO-M', qty=4, amount=40,
                   item_name='A', unit='PCS')
    _insert_source(app_ds, 2, order_no='SO-M', qty=6, amount=60,
                   item_name='B', unit='BOX')
    batch = _derive(app_ds, platform_ds, 's7-agg', [
        {'source_id': 1, 'quantity': 4},
        {'source_id': 2, 'quantity': 6},
    ])
    assert batch.total_edges == 2
    assert len(batch.heads) == 1
    assert batch.results[0].target_id == batch.results[1].target_id
    line = _rows(app_ds, LINE_BO)[0]
    assert line['qty'] == pytest.approx(10.0)
    assert line['amount'] == pytest.approx(100.0)
    assert line['avg_qty'] == pytest.approx(5.0)
    assert line['min_amt'] == pytest.approx(40.0)
    assert line['max_amt'] == pytest.approx(60.0)
    assert line['line_count'] == 2
    assert line['item_name'] == 'A,B'
    assert line['unit'] == 'PCS'  # 非聚合/非键字段取首行
    assert any(w['code'] == 'DOC_FLOW_AGGREGATE_FIRST_ROW'
               and 'unit' in w['fields'] for w in batch.warnings)

    # simulate 展示聚合结果（与运行期共用聚合求值，零写入）
    monkeypatch.setattr(
        'meta.core.doc_conversion_contract.validate_rule_definition',
        lambda *a, **kw: [])
    from meta.services.doc_flow_service import DocFlowService
    service = DocFlowService(app_ds, platform_ds)
    sim = service.simulate({
        'rule_id': 's7-agg',
        'sources': [{'source_id': 1, 'quantity': 4},
                    {'source_id': 2, 'quantity': 6}],
    })
    assert sim['writes'] == 0
    assert len(sim['aggregation_previews']) == 1
    agg_preview = sim['aggregation_previews'][0]
    assert agg_preview['split_key_values'] == {'order_no': 'SO-M'}
    assert sorted(agg_preview['source_ids']) == [1, 2]
    assert agg_preview['target_fields']['qty'] == pytest.approx(10.0)
    assert agg_preview['target_fields']['amount'] == pytest.approx(100.0)
    assert agg_preview['target_fields']['line_count'] == 2
    assert agg_preview['target_fields']['item_name'] == 'A,B'
    assert any(w['code'] == 'DOC_FLOW_AGGREGATE_FIRST_ROW'
               and 'unit' in w['fields'] for w in sim['warnings'])

    # 数量不守恒：只聚合金额未聚合数量 → fail-closed 回滚
    _rule(platform_ds, 's7-agg-bad', copied_fields=['item_name'],
          aggregation={'amount': {'op': 'sum', 'source_field': 'amount'}})
    _insert_source(app_ds, 3, order_no='SO-N', qty=4, amount=40)
    _insert_source(app_ds, 4, order_no='SO-N', qty=6, amount=60)
    with pytest.raises(DocFlowDeriveError) as exc:
        _derive(app_ds, platform_ds, 's7-agg-bad', [
            {'source_id': 3, 'quantity': 4},
            {'source_id': 4, 'quantity': 6},
        ])
    assert exc.value.code == 'DOC_FLOW_QTY_CONSERVATION_VIOLATION'
    # 只有上一成功分组留下的 1 个单头/1 行/2 条边
    assert len(_rows(app_ds, HEAD_BO)) == 1
    assert len(_rows(app_ds, LINE_BO)) == 1


# --- P2 PG 兼容（批 72）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
