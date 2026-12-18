# -*- coding: utf-8 -*-
"""分析引擎 / guard 过滤文法单测（Spec §6.2，M3-T0）。

覆盖:
1. 维度声明算子（eq/gte/lte/in/contains）生成参数化谓词与参数顺序；
2. 模型级 search_columns 生成 OR-LIKE；
3. 运行期参数 @as_of 展开与参数顺序（SELECT → WHERE → GROUP BY）；
4. guard 算子白名单、search/as_of 校验；
5. 维度成员查询跳过自身维度过滤。
"""

import pytest

pytestmark = pytest.mark.unit

import os
import sys

_PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, _PROJECT_ROOT)

import meta  # noqa: F401  （触发元模型注册）
from meta.api import analytics_guard as guard
from meta.core import analytics_errors as ae
from meta.core.analytical_engine import (
    AnalyticalEngine,
    AnalyticalModelDef,
    DimensionDef,
    MeasureDef,
)
from meta.core.analytics_errors import AnalyticsError


def _demo_model() -> AnalyticalModelDef:
    model = AnalyticalModelDef(
        enabled=True, fact_table='dummy_fact', fact_alias='f')
    model.measures['amount'] = MeasureDef(
        id='amount', field='f.amount', aggregation='sum')
    model.dimensions['supplier_account_id'] = DimensionDef(
        id='supplier_account_id', field='f.supplier_account_id',
        filter_ops=['eq'])
    model.dimensions['currency_code'] = DimensionDef(
        id='currency_code', field='f.currency_code', filter_ops=['eq', 'in'])
    model.dimensions['ledger_date'] = DimensionDef(
        id='ledger_date',
        field='date(COALESCE(f.posting_date, f.promised_date))',
        filter_ops=['gte', 'lte'])
    model.dimensions['aging_bucket'] = DimensionDef(
        id='aging_bucket',
        field=(
            "CASE WHEN MAX(0, julianday(@as_of) "
            "- julianday(COALESCE(f.posting_date, f.promised_date))) <= 30 "
            "THEN '0-30' WHEN MAX(0, julianday(@as_of) "
            "- julianday(COALESCE(f.posting_date, f.promised_date))) <= 60 "
            "THEN '31-60' ELSE '90+' END"),
        filter_ops=['eq', 'in'])
    model.dimensions['source_doc_no'] = DimensionDef(
        id='source_doc_no', field='f.source_doc_no',
        filter_ops=['eq', 'contains'])
    model.search_columns = ['f.source_doc_no', 'f.source_object']
    model.runtime_params = ['as_of']
    return model


@pytest.fixture
def engine():
    eng = AnalyticalEngine(None)
    eng._model_cache['demo'] = _demo_model()
    return eng


class TestFilterClause:
    def test_scalar_filter_is_eq(self, engine):
        sql, params = engine.build_star_query(
            'demo', ['supplier_account_id'], ['amount'],
            filters={'supplier_account_id': 'S1'})
        assert 'f.supplier_account_id = ?' in sql
        assert params == ['S1']

    def test_range_ops(self, engine):
        sql, params = engine.build_star_query(
            'demo', ['supplier_account_id'], ['amount'],
            filters={'ledger_date': {'gte': '2026-01-01', 'lte': '2026-01-31'}})
        assert 'date(COALESCE(f.posting_date, f.promised_date)) >= ?' in sql
        assert 'date(COALESCE(f.posting_date, f.promised_date)) <= ?' in sql
        assert params == ['2026-01-01', '2026-01-31']

    def test_in_op_placeholders(self, engine):
        sql, params = engine.build_star_query(
            'demo', ['supplier_account_id'], ['amount'],
            filters={'currency_code': {'in': ['CNY', 'USD']}})
        assert 'f.currency_code IN (?,?)' in sql
        assert params == ['CNY', 'USD']

    def test_contains_escapes_like(self, engine):
        sql, params = engine.build_star_query(
            'demo', ['supplier_account_id'], ['amount'],
            filters={'source_doc_no': {'contains': 'PO_100%'}})
        assert "CAST(f.source_doc_no AS TEXT) LIKE ? ESCAPE '\\'" in sql
        assert params == ['%PO\\_100\\%%']

    def test_search_or_like(self, engine):
        sql, params = engine.build_star_query(
            'demo', ['supplier_account_id'], ['amount'],
            filters={'search': 'PO-1'})
        assert ("CAST(f.source_doc_no AS TEXT) LIKE ? ESCAPE '\\' OR "
                "CAST(f.source_object AS TEXT) LIKE ? ESCAPE '\\'") in sql
        assert params == ['%PO-1%', '%PO-1%']

    def test_undeclared_op_rejected(self, engine):
        with pytest.raises(AnalyticsError) as exc:
            engine.build_star_query(
                'demo', ['supplier_account_id'], ['amount'],
                filters={'supplier_account_id': {'in': ['S1']}})
        assert exc.value.code == ae.INVALID_FIELD

    def test_unknown_filter_key_ignored_by_engine(self, engine):
        """guard 负责拒绝未知键；引擎只处理它认识的键，不生成谓词。"""
        sql, params = engine.build_star_query(
            'demo', ['supplier_account_id'], ['amount'],
            filters={'unknown_key': 'x'})
        assert 'unknown_key' not in sql
        assert params == []

    def test_runtime_as_of_param_order(self, engine):
        sql, params = engine.build_star_query(
            'demo', ['aging_bucket'], ['amount'],
            filters={'as_of': '2026-02-15'})
        # SELECT 表达式与 GROUP BY 表达式各展开 2 次 @as_of（两个分支）
        assert params == ['2026-02-15'] * 4
        assert 'GROUP BY' in sql and '@as_of' not in sql
        assert sql.index('julianday(?)') < sql.index('GROUP BY')

    def test_measure_expression_expands_as_of(self, engine):
        """度量里的 @as_of 也必须展开，且参数排在维度参数之后。"""
        model = engine._model_cache['demo']
        model.measures['aged_amount'] = MeasureDef(
            id='aged_amount', field=(
                'CASE WHEN MAX(0, julianday(@as_of) - julianday('
                'f.posting_date)) > 90 THEN f.amount ELSE 0 END'),
            aggregation='sum')
        try:
            sql, params = engine.build_star_query(
                'demo', ['currency_code'], ['aged_amount'],
                filters={'as_of': '2026-02-15'})
        finally:
            model.measures.pop('aged_amount', None)
        assert 'SUM(CASE WHEN' in sql and '@as_of' not in sql
        assert params == ['2026-02-15']

    def test_runtime_params_do_not_emit_predicate(self, engine):
        sql, params = engine.build_star_query(
            'demo', ['supplier_account_id'], ['amount'],
            filters={'as_of': '2026-02-15'})
        assert params == []
        assert 'WHERE' not in sql


class TestSupplierLedgerModel:
    """台账视图 YAML 的新过滤契约已落到解析后的模型。"""

    def test_declared_dimensions_and_filter_ops(self):
        model = AnalyticalEngine(None).get_analytical_model(
            'supplier_uninvoiced_open_line')
        assert model is not None and model.enabled
        assert model.dimensions['currency_code'].filter_ops == ['eq', 'in']
        assert model.dimensions['org_id'].filter_ops == ['eq', 'in']
        assert model.dimensions['ledger_date'].filter_ops == ['gte', 'lte']
        assert model.dimensions['aging_bucket'].filter_ops == ['eq', 'in']
        assert '@as_of' in model.dimensions['aging_bucket'].field
        assert model.search_columns == ['f.source_doc_no', 'f.source_object']
        assert model.runtime_params == ['as_of']
        # KPI/合计度量（口径对齐 service.metrics/_group_totals）
        for measure_id in ('line_count', 'amount_missing_count',
                           'accrual_open_amount', 'draft_row_count',
                           'aged_90_plus_count', 'aged_90_plus_amount'):
            assert measure_id in model.measures
        assert '@as_of' in model.measures['aged_90_plus_amount'].field


class TestGuardFilters:
    def test_scalar_and_ops_accepted(self):
        normalized = guard.validate_filters(_demo_model(), {
            'supplier_account_id': 'S1',
            'ledger_date': {'gte': '2026-01-01', 'lte': '2026-01-31'},
            'currency_code': {'in': ['CNY']},
            'as_of': '2026-01-31',
            'search': ' PO-1 ',
        })
        assert normalized['search'] == 'PO-1'
        assert normalized['as_of'] == '2026-01-31'

    def test_undeclared_op_rejected(self):
        with pytest.raises(AnalyticsError):
            guard.validate_filters(_demo_model(),
                                   {'supplier_account_id': {'in': ['S1']}})

    def test_unknown_op_rejected(self):
        with pytest.raises(AnalyticsError):
            guard.validate_filters(_demo_model(),
                                   {'ledger_date': {'like': 'x'}})

    def test_unknown_key_rejected(self):
        with pytest.raises(AnalyticsError):
            guard.validate_filters(_demo_model(), {'org_id': 1})

    def test_as_of_format(self):
        with pytest.raises(AnalyticsError):
            guard.validate_filters(_demo_model(), {'as_of': '2026/01/31'})

    def test_search_requires_columns(self):
        model = _demo_model()
        model.search_columns = []
        with pytest.raises(AnalyticsError):
            guard.validate_filters(model, {'search': 'PO-1'})

    def test_in_empty_rejected(self):
        with pytest.raises(AnalyticsError):
            guard.validate_filters(_demo_model(), {'currency_code': {'in': []}})


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


class TestMemberDiscovery:
    @pytest.fixture
    def sql_engine(self, tmp_path):
        from meta.tests import test_db_support as _tds

        ds = _tds.make_ds(tmp_path, 'filters.db')
        ds.execute(
            'CREATE TABLE dummy_fact ('
            'id INTEGER PRIMARY KEY, supplier_account_id TEXT, '
            'currency_code TEXT, source_doc_no TEXT, source_object TEXT, '
            'posting_date TEXT, promised_date TEXT, amount REAL)')
        rows = [
            {'id': 1, 'supplier_account_id': 'S1', 'currency_code': 'CNY',
             'source_doc_no': 'PO-1', 'source_object': 'receipt',
             'posting_date': '2026-01-01', 'promised_date': None,
             'amount': 100.0},
            {'id': 2, 'supplier_account_id': 'S1', 'currency_code': 'EUR',
             'source_doc_no': 'PO-2', 'source_object': 'receipt',
             'posting_date': '2026-01-01', 'promised_date': None,
             'amount': 50.0},
            {'id': 3, 'supplier_account_id': 'S2', 'currency_code': 'EUR',
             'source_doc_no': 'PO-3', 'source_object': 'receipt',
             'posting_date': '2026-01-01', 'promised_date': None,
             'amount': 10.0},
        ]
        # ALLOW_RAW_SQL: dummy_fact 是过滤引擎单测临时表，注册表无对应 Factory。
        for row in rows:
            ds.execute(
                'INSERT INTO dummy_fact VALUES (?,?,?,?,?,?,?,?)',
                (row['id'], row['supplier_account_id'], row['currency_code'],
                 row['source_doc_no'], row['source_object'],
                 row['posting_date'], row['promised_date'], row['amount']))
        eng = AnalyticalEngine(ds)
        eng._model_cache['demo'] = _demo_model()
        return eng

    def test_member_query_skips_own_dimension(self, sql_engine):
        members = sql_engine.get_dimension_members(
            'demo', 'supplier_account_id',
            filters={'supplier_account_id': 'S2',
                     'currency_code': {'in': ['CNY']}})
        assert [m.value for m in members] == ['S1']

    def test_execute_aging_bucket_with_as_of(self, sql_engine):
        rows = sql_engine.execute_olap_query(
            'demo', ['aging_bucket'], ['amount'],
            filters={'as_of': '2026-02-15'}, use_cache=False)
        assert len(rows) == 1
        # 2026-01-01 → 2026-02-15 共 45 天 → 31-60 桶
        assert rows[0]['aging_bucket'] == '31-60'
        assert rows[0]['amount'] == pytest.approx(160.0)