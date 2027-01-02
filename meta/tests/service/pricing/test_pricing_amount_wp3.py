# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema，SQLite 走临时库
"""WP3 / FR-011~FR-014：定价确定服务一次计算 + 币种/税率/留痕统一测试。

覆盖:
  a. 计算与持久化分离：persist=True 只计算一次、落库一次
  b. 跨币种统一走 currency_convert：direct / inverse / 缺汇率
  c. 税率上下文：tax_code 生效税率、舍入模式、缺税率降级留痕
  d. amount-trace.v1 envelope / calc 步骤 / 折扣附加费 Decimal 口径
  e. price_rounding_adjustment 与 amount 权威口径
"""
from decimal import Decimal

import pytest

pytestmark = pytest.mark.unit

from meta.services.pricing_determination_service import (
    REASON_CURRENCY_MISMATCH,
    PricingDeterminationService,
)
from meta.services.pricing_service import PricingCalculation
from meta.tests.factories._pricing_w1_helpers import (
    create_pricing_tables,
    seed_rate_table,
    seed_rule,
    seed_row,
)

_EXTRA_DDL = """
CREATE TABLE currencies (
    id INTEGER PRIMARY KEY,
    code TEXT,
    decimal_places INTEGER DEFAULT 2,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE currency_rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    currency_id INTEGER,
    to_currency_id INTEGER,
    rate_type TEXT,
    rate TEXT,
    valid_from TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE tax_codes (
    id INTEGER PRIMARY KEY,
    code TEXT,
    rounding TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE tax_rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tax_code_id INTEGER,
    rate_percent TEXT,
    effective_from TEXT,
    effective_to TEXT,
    tenant_id INTEGER DEFAULT 1
);
"""


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


@pytest.fixture
def db_path(tmp_path):
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn('pricing_wp3.db', tmp_path=tmp_path)
    try:
        create_pricing_tables(conn)
        # _EXTRA_DDL 以 TEXT 存 rate（量化断言依赖字符串口径），覆盖最小结构中的 REAL 列
        conn.execute('DROP TABLE currencies')
        conn.execute('DROP TABLE currency_rates')
        conn.executescript(_EXTRA_DDL)
        conn.commit()
        seed_row(conn, 'calc_procedures', id=1, code='PRICE_STD',
                 name='标准定价过程')
        seed_row(conn, 'lookup_sequences', id=1, code='LK_ITEM_STD',
                 name='物料查找序列')
        seed_rate_table(conn, code='PL_CNY', name='CNY 价目表', currency='CNY')
        seed_rule(conn, code='PD_STD', rate_table_id=1)
        yield conn
    finally:
        conn.close()


@pytest.fixture
def ds(db_path):
    from meta.tests.shared.mocks import MemDataSource
    yield MemDataSource(db_path)


class _SplitStub:
    """桩 PricingService：只暴露分离后的计算 / 持久化接口。"""

    def __init__(self, net='83.5', steps=None, hit_ids=(11,), traces=None):
        self.net = net
        self.steps = steps if steps is not None else [
            {'seq': 10, 'element_type': 'list_price', 'rate_type': 'PRICE',
             'amount': '100', 'running_net_amount': '100'},
            {'seq': 20, 'element_type': 'discount',
             'rate_type': 'RT_DISC_LINE',
             'amount': '-20', 'running_net_amount': '80'},
            {'seq': 30, 'element_type': 'surcharge',
             'rate_type': 'RT_SURCHARGE_LINE',
             'amount': '3.5', 'running_net_amount': '83.5'},
        ]
        self.hit_ids = list(hit_ids)
        self.traces = list(traces or [])
        self.calculate_calls = []
        self.persist_calls = []

    def load_candidates(self, rate_table_id, valid_on=None):
        return [1]

    def calculate_line(self, **kwargs):
        self.calculate_calls.append(kwargs)
        return PricingCalculation(
            process={'id': 1, 'code': 'PRICE_STD'},
            base=Decimal(str(kwargs['base'])),
            net=Decimal(str(self.net)),
            calc={'step_results': list(self.steps), 'subtotals': {},
                  'trace': []},
            hit_ids=list(self.hit_ids),
            lk_traces=list(self.traces),
            valid_on=kwargs.get('valid_on'),
        )

    def persist_calculation(self, calculation, **kwargs):
        self.persist_calls.append(kwargs)
        return 99


def _service(ds, stub):
    return PricingDeterminationService(ds, pricing_service=stub)


class TestOneCalculationPersistSeparated:

    def test_persist_true_calculates_once_and_persists_once(self, ds):
        stub = _SplitStub()
        out = _service(ds, stub).determine_line(
            item_id=2, qty=1, currency='CNY', price_date='2026-10-25',
            sales_org_id=318, order_type_id=1,
            document_id=10, document_line_id=100, persist=True)

        assert out['pricing_status'] == 'determined'
        assert len(stub.calculate_calls) == 1
        assert len(stub.persist_calls) == 1
        assert stub.persist_calls[0]['document_id'] == 10
        assert stub.persist_calls[0]['document_line_id'] == 100
        assert out['trace']['result_id'] == 99
        assert out['amount'] == pytest.approx(83.5)

    def test_persist_false_never_persists(self, ds):
        stub = _SplitStub()
        out = _service(ds, stub).determine_line(
            item_id=2, qty=1, currency='CNY', price_date='2026-10-25',
            sales_org_id=318, order_type_id=1, persist=False)

        assert out['pricing_status'] == 'determined'
        assert len(stub.calculate_calls) == 1
        assert stub.persist_calls == []
        assert out['trace']['result_id'] is None

    def test_trace_envelope_and_calc_steps(self, ds):
        stub = _SplitStub()
        out = _service(ds, stub).determine_line(
            item_id=2, qty=1, currency='CNY', price_date='2026-10-25',
            sales_org_id=318, order_type_id=1, document_id=10,
            document_line_id=100)

        trace = out['trace']
        assert trace['schema_version'] == 'amount-trace.v1'
        assert trace['formula_version'] in ('v1', 'v2')
        assert trace['document']['type'] == 'sales_order'
        assert trace['document']['id'] == 10
        assert trace['document']['line_id'] == 100
        assert trace['document']['business_date'] == '2026-10-25'
        assert trace['document']['date_fallback'] is False
        assert trace['currency']['code'] == 'CNY'
        assert trace['currency']['decimals'] == 2
        assert trace['currency']['rounding'] == 'half_up'
        assert trace['lookup']['procedure_code'] == 'PRICE_STD'
        assert trace['lookup']['hit_ids'] == [11]
        assert trace['calc']['base'] == '1'
        steps = trace['calc']['steps']
        assert [s['seq'] for s in steps] == [10, 20, 30]
        assert steps[0]['amount'] == '100'
        assert steps[2]['running_net_amount'] == '83.5'
        assert trace['amounts']['unit_price'] == '83.50'
        assert trace['amounts']['line_amount'] == '83.5'
        assert trace['amounts']['scale'] == 2
        assert trace['discount_amount'] == pytest.approx(20.0)
        assert trace['surcharge_amount'] == pytest.approx(3.5)


class TestCurrencyResolution:

    def test_direct_rate_via_currency_convert(self, db_path, ds):
        seed_row(db_path, 'currencies', id=1, code='CNY', decimal_places=2)
        seed_row(db_path, 'currencies', id=2, code='USD', decimal_places=2)
        seed_row(db_path, 'currency_rates', currency_id=1, to_currency_id=2,
                 rate_type='spot', rate='0.14', valid_from='2026-01-01')
        stub = _SplitStub(net='700')

        out = _service(ds, stub).determine_line(
            item_id=2, qty=1, currency='USD', price_date='2026-10-25',
            sales_org_id=318, order_type_id=1)

        assert out['pricing_status'] == 'determined'
        assert out['amount'] == pytest.approx(98.0)
        assert out['unit_price'] == pytest.approx(98.0)
        trace = out['trace']
        assert trace['fx']['from_currency'] == 'CNY'
        assert trace['fx']['to_currency'] == 'USD'
        assert trace['fx']['direction'] == 'direct'
        assert trace['fx']['rate'] == '0.14'
        assert trace['fx']['source'] == 'resolver'
        assert trace['fx']['target_scale'] == 2
        assert trace['table_amount'] == pytest.approx(700.0)
        assert trace['currency_converted'] is True
        assert trace['price_currency'] == 'CNY'

    def test_inverse_rate_quantized_ten_digits(self, db_path, ds):
        seed_row(db_path, 'currencies', id=1, code='CNY', decimal_places=2)
        seed_row(db_path, 'currencies', id=2, code='USD', decimal_places=2)
        # 只配置 USD -> CNY = 7，取 CNY -> USD 走 inverse
        seed_row(db_path, 'currency_rates', currency_id=2, to_currency_id=1,
                 rate_type='spot', rate='7', valid_from='2026-01-01')
        stub = _SplitStub(net='700')

        out = _service(ds, stub).determine_line(
            item_id=2, qty=1, currency='USD', price_date='2026-10-25',
            sales_org_id=318, order_type_id=1)

        assert out['pricing_status'] == 'determined'
        assert out['amount'] == pytest.approx(100.0)
        fx = out['trace']['fx']
        assert fx['direction'] == 'inverse'
        assert fx['rate'] == '0.1428571429'
        assert fx['raw_rate'] == '7'
        assert fx['quantized_scale'] == 10
        assert out['trace']['exchange_rate'] == pytest.approx(7.0)

    def test_missing_rate_fails_currency_mismatch(self, db_path, ds):
        seed_row(db_path, 'currencies', id=1, code='CNY', decimal_places=2)
        seed_row(db_path, 'currencies', id=2, code='USD', decimal_places=2)
        stub = _SplitStub(net='700')

        out = _service(ds, stub).determine_line(
            item_id=2, qty=1, currency='USD', price_date='2026-10-25',
            sales_org_id=318, order_type_id=1)

        assert out['pricing_status'] == 'failed'
        assert out['reason'] == REASON_CURRENCY_MISMATCH
        assert out['trace']['price_currency'] == 'CNY'
        assert out['trace']['fx']['error_code'] == 'CurrencyRateMissing'
        assert out['trace']['error']['code'] == REASON_CURRENCY_MISMATCH
        assert stub.calculate_calls == []

    def test_currency_decimal_places_drive_scale(self, db_path, ds):
        seed_row(db_path, 'currencies', id=1, code='CNY', decimal_places=2)
        seed_row(db_path, 'currencies', id=2, code='JPY', decimal_places=0)
        seed_row(db_path, 'currency_rates', currency_id=1, to_currency_id=2,
                 rate_type='spot', rate='20', valid_from='2026-01-01')
        stub = _SplitStub(net='10.5')

        out = _service(ds, stub).determine_line(
            item_id=2, qty=1, currency='JPY', price_date='2026-10-25',
            sales_org_id=318, order_type_id=1)

        # 10.5 * 20 = 210；但 0 位币种只会在非整数时体现差异
        assert out['pricing_status'] == 'determined'
        assert out['trace']['currency']['decimals'] == 0
        assert out['trace']['amounts']['scale'] == 0
        stub2 = _SplitStub(net='10.5')
        seed_row(db_path, 'currency_rates', currency_id=1, to_currency_id=2,
                 rate_type='spot', rate='0.3', valid_from='2026-02-01')
        out2 = _service(ds, stub2).determine_line(
            item_id=2, qty=1, currency='JPY', price_date='2026-10-25',
            sales_org_id=318, order_type_id=1)
        # 10.5 * 0.3 = 3.15 -> 0 位 HALF_UP = 3
        assert out2['amount'] == pytest.approx(3.0)


class TestTaxAndRounding:

    def test_tax_context_and_amounts(self, db_path, ds):
        seed_row(db_path, 'currencies', id=1, code='CNY', decimal_places=2)
        seed_row(db_path, 'tax_codes', id=7, code='VAT13', rounding='half_up')
        seed_row(db_path, 'tax_rates', tax_code_id=7, rate_percent='13',
                 effective_from='2026-01-01', effective_to=None)
        stub = _SplitStub(net='700')

        out = _service(ds, stub).determine_line(
            item_id=2, qty=1, currency='CNY', price_date='2026-10-25',
            sales_org_id=318, order_type_id=1, tax_code_id=7)

        assert out['pricing_status'] == 'determined'
        trace = out['trace']
        assert trace['tax']['tax_code_id'] == 7
        assert trace['tax']['rate_percent'] == '13'
        assert trace['tax']['effective_from'] == '2026-01-01'
        assert trace['tax']['effective_to'] is None
        assert trace['tax']['rounding'] == 'half_up'
        assert trace['tax']['rounding_level'] == 'line'
        assert trace['tax']['error_code'] is None
        assert trace['amounts']['tax_amount'] == '91.00'
        assert trace['amounts']['gross_amount'] == '791.00'

    def test_tax_rounding_mode_applied(self, db_path, ds):
        seed_row(db_path, 'currencies', id=1, code='CNY', decimal_places=2)
        seed_row(db_path, 'tax_codes', id=8, code='VAT_FLOOR',
                 rounding='floor')
        seed_row(db_path, 'tax_rates', tax_code_id=8, rate_percent='13',
                 effective_from='2026-01-01', effective_to=None)
        stub = _SplitStub(net='10.05')

        out = _service(ds, stub).determine_line(
            item_id=2, qty=1, currency='CNY', price_date='2026-10-25',
            sales_org_id=318, order_type_id=1, tax_code_id=8)

        assert out['trace']['tax']['rounding'] == 'floor'
        assert out['trace']['amounts']['tax_rounding'] == 'floor'
        # 10.05 * 13% = 1.3065 -> floor 2 位 = 1.30
        assert out['trace']['amounts']['tax_amount'] == '1.30'

    def test_missing_tax_rate_degrades_with_trace(self, db_path, ds):
        seed_row(db_path, 'currencies', id=1, code='CNY', decimal_places=2)
        seed_row(db_path, 'tax_codes', id=9, code='EMPTY',
                 rounding='half_up')
        stub = _SplitStub(net='700')

        out = _service(ds, stub).determine_line(
            item_id=2, qty=1, currency='CNY', price_date='2026-10-25',
            sales_org_id=318, order_type_id=1, tax_code_id=9)

        assert out['pricing_status'] == 'determined'
        assert out['trace']['tax']['error_code'] == 'TAX_RATE_MISSING'
        assert out['trace']['amounts']['tax_amount'] is None
        assert out['trace']['amounts']['gross_amount'] is None

    def test_price_rounding_adjustment_recorded(self, ds):
        stub = _SplitStub(net='10', steps=[])
        out = _service(ds, stub).determine_line(
            item_id=2, qty=3, currency='CNY', price_date='2026-10-25',
            sales_org_id=318, order_type_id=1)

        assert out['pricing_status'] == 'determined'
        assert out['amount'] == pytest.approx(10.0)
        assert out['unit_price'] == pytest.approx(3.33)
        assert out['trace']['amounts']['unit_price'] == '3.33'
        # 3 * 3.33 = 9.99，相对权威 amount=10 的尾差 = -0.01
        assert out['trace']['amounts']['price_rounding_adjustment'] == '-0.01'
        assert out['trace']['amounts']['line_amount'] == '10'
