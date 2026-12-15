# -*- coding: utf-8 -*-
"""销售订单商务默认值解析测试（§2.4 账户默认 → 控制参数 → 留空）"""

import pytest

pytestmark = pytest.mark.unit

from meta.api import bo_api


class _FakeDS:
    def __init__(self, account=None):
        self.account = account or {}
        self.queries = []

    def get_table_columns(self, table):
        # 精简夹具：无 tenant_id 列 ⇒ 租户改写器按「表已跳过」处理
        return []

    def query(self, sql, params=None):
        self.queries.append((sql, params))
        if 'FROM customer_sales_orgs' in sql:
            return []          # 未配置组织差异 = 沿用账户级（零回归）
        if 'FROM customer_accounts' in sql:
            return [self.account] if self.account else []
        raise AssertionError('unexpected sql: %s' % sql)


class _FakeResolver:
    def __init__(self, mapping):
        self.mapping = mapping
        self.calls = []

    def resolve_many(self, codes, dims, domain=None):
        self.calls.append((list(codes), dict(dims), domain))
        return {code: self.mapping.get(code) for code in codes}


BASE = {
    'document_type_id': 1,
    'order_date': '2026-10-25',
    'customer_account_id': 4,
    'org_id': 318,
    'sales_org_id': 318,
    'currency_id': 8,
    'exchange_rate': 1,
}


@pytest.fixture()
def ds(monkeypatch):
    # 实现位于 meta.api.bo.common（bo_api 只是 re-export），patch 必须打到实现模块
    from meta.api.bo import common as bo_common
    fake = _FakeDS(account={'default_payment_term_id': 1,
                            'default_incoterm_code': 'EXW'})
    monkeypatch.setattr(bo_common, '_get_data_source', lambda: fake)
    return fake


class TestSalesOrderDefaults:

    def test_account_defaults_fill_blank_fields(self, ds):
        out = bo_api._apply_create_defaults('sales_order', dict(BASE))
        assert out['payment_term_id'] == 1
        assert out['incoterm_code'] == 'EXW'

    def test_explicit_values_are_not_overridden(self, ds):
        data = dict(BASE, payment_term_id=99, incoterm_code='FOB')
        out = bo_api._apply_create_defaults('sales_order', data)
        assert out['payment_term_id'] == 99
        assert out['incoterm_code'] == 'FOB'

    def test_exchange_rate_date_filled_from_order_date(self, ds):
        out = bo_api._apply_create_defaults(
            'sales_order', dict(BASE, exchange_rate=7.08))
        assert out['exchange_rate_date'] == '2026-10-25'

    def test_exchange_rate_date_kept_when_given(self, ds):
        out = bo_api._apply_create_defaults(
            'sales_order',
            dict(BASE, exchange_rate=7.08, exchange_rate_date='2026-10-20'))
        assert out['exchange_rate_date'] == '2026-10-20'

    def test_exchange_rate_date_blank_for_local_currency(self, ds):
        out = bo_api._apply_create_defaults('sales_order', dict(BASE))
        assert out.get('exchange_rate_date') is None

    def test_control_parameter_fallback(self, monkeypatch):
        from meta.services import control_parameter_service as cps
        from meta.api.bo import common as bo_common
        fake = _FakeDS(account={})
        monkeypatch.setattr(bo_common, '_get_data_source', lambda: fake)
        resolver = _FakeResolver({'default_payment_term': 7,
                                  'default_incoterm': 'CPT'})
        monkeypatch.setattr(cps, 'get_control_parameter_resolver', lambda: resolver)

        out = bo_api._apply_create_defaults('sales_order', dict(BASE))
        assert out['payment_term_id'] == 7
        assert out['incoterm_code'] == 'CPT'
        codes, dims, domain = resolver.calls[0]
        assert codes == ['default_payment_term', 'default_incoterm']
        assert dims == {'org_id': 318, 'document_type_id': 1}
        assert domain == 'sales'

    def test_control_parameter_left_blank(self, monkeypatch):
        from meta.services import control_parameter_service as cps
        from meta.api.bo import common as bo_common
        monkeypatch.setattr(bo_common, '_get_data_source',
                            lambda: _FakeDS(account={}))
        monkeypatch.setattr(
            cps, 'get_control_parameter_resolver',
            lambda: _FakeResolver({}))
        out = bo_api._apply_create_defaults('sales_order', dict(BASE))
        assert out.get('payment_term_id') is None
        assert out.get('incoterm_code') is None

    def test_other_objects_untouched(self):
        data = {'foo': 1}
        assert bo_api._apply_create_defaults('customer_account', data) is data
