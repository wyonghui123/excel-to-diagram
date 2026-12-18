# ALLOW_RAW_SQL: 用例在内存库自建 store_profiles / rate_records / items 最小表
# -*- coding: utf-8 -*-
"""零售 R3：门店价（SSOT #11）——三档改价约束 + 门店价下线回落。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md D-R36 / §12.7.7 D

  · 门店价真源 = ``rate_record``（``keys={location_id,item_id}``），不建价格表；
  · 三档约束（``store_profiles.price_control_mode``）：
    ``central`` 禁止门店维护 / ``store`` 放行 / ``store_range`` 校验区间；
  · 门店价缺失时回落物料基础价（``LK_STORE_ITEM`` 槽位 10 → 20）。
"""

import json
import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
pytestmark = pytest.mark.unit

from meta.core.guard_registry import GUARDS, GuardContext  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

STORE_ID = 7
ITEM_ID = 9
TABLE_ID = 3

DDL = (
    'CREATE TABLE store_profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'location_id INTEGER, price_control_mode TEXT, min_margin_pct REAL, '
    'max_discount_pct REAL, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE rate_records (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'code TEXT, rate_table_id INTEGER, keys TEXT, value REAL, rate REAL, '
    'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, '
    'name TEXT, standard_cost REAL, tenant_id INTEGER NOT NULL DEFAULT 1)',
)


@pytest.fixture
def env():
    conn = _p2_mem_conn()
    for ddl in DDL:
        conn.execute(ddl)
    ds = MemDataSource(conn)
    ds.insert('items', {'id': ITEM_ID, 'code': 'I9', 'name': '面包'})
    try:
        yield {'conn': conn, 'ds': ds}
    finally:
        conn.close()


def _profile(ds, mode, min_margin=None, max_discount=None):
    ds.insert('store_profiles', {
        'location_id': STORE_ID, 'price_control_mode': mode,
        'min_margin_pct': min_margin, 'max_discount_pct': max_discount,
        'tenant_id': 1})


def _rate(ds, keys, value, status='active'):
    return ds.insert('rate_records', {
        'code': 'R-%s' % json.dumps(keys, sort_keys=True), 'rate_table_id': TABLE_ID,
        'keys': json.dumps(keys), 'value': value, 'rate': None,
        'status': status, 'tenant_id': 1})


def _price_change(ds, price, item_id=ITEM_ID, store_id=STORE_ID,
                  action='crud_create'):
    return GuardContext(
        object_id='rate_record', action=action,
        params={'rate_table_id': TABLE_ID,
                'keys': json.dumps({'location_id': store_id,
                                    'item_id': item_id}),
                'value': price, 'status': 'active'},
        old_data={}, data_source=ds)


def _run(ctx):
    return GUARDS['retail_store_price_change'](ctx)


def test_guard_is_registered():
    assert 'retail_store_price_change' in GUARDS


def test_non_store_price_record_passes(env):
    _profile(env['ds'], 'central')
    ctx = GuardContext(
        object_id='rate_record', action='crud_create',
        params={'rate_table_id': TABLE_ID,
                'keys': json.dumps({'item_id': ITEM_ID}), 'value': 10},
        old_data={}, data_source=env['ds'])
    assert _run(ctx).ok


def test_central_mode_rejects_store_price(env):
    _profile(env['ds'], 'central')
    result = _run(_price_change(env['ds'], 9.5))
    assert not result.ok
    assert result.rule == 'RETAIL_STORE_PRICE_INVALID'
    assert 'central' in result.message


def test_store_mode_allows_store_price(env):
    _profile(env['ds'], 'store')
    assert _run(_price_change(env['ds'], 9.5)).ok


def test_missing_profile_rejects_store_price(env):
    result = _run(_price_change(env['ds'], 9.5))
    assert not result.ok
    assert '未配置经营属性' in result.message


def test_store_range_requires_at_least_one_bound(env):
    _profile(env['ds'], 'store_range')
    _rate(env['ds'], {'item_id': ITEM_ID}, 10.0)
    result = _run(_price_change(env['ds'], 9.5))
    assert not result.ok
    assert 'min_margin_pct' in result.message


def test_store_range_requires_base_price(env):
    _profile(env['ds'], 'store_range', max_discount=0.2)
    result = _run(_price_change(env['ds'], 9.5))
    assert not result.ok
    assert '基础价' in result.message


def test_store_range_blocks_discount_above_cap(env):
    _profile(env['ds'], 'store_range', max_discount=0.2)
    _rate(env['ds'], {'item_id': ITEM_ID}, 10.0)
    result = _run(_price_change(env['ds'], 7.0))
    assert not result.ok
    assert '折扣' in result.message


def test_store_range_allows_discount_within_cap(env):
    _profile(env['ds'], 'store_range', max_discount=0.2)
    _rate(env['ds'], {'item_id': ITEM_ID}, 10.0)
    assert _run(_price_change(env['ds'], 8.5)).ok


def test_store_range_ignores_other_store_base_price(env):
    _profile(env['ds'], 'store_range', max_discount=0.2)
    _rate(env['ds'], {'location_id': STORE_ID, 'item_id': ITEM_ID}, 10.0)
    result = _run(_price_change(env['ds'], 8.5))
    assert not result.ok
    assert '基础价' in result.message


def test_store_range_requires_cost_for_margin(env):
    _profile(env['ds'], 'store_range', min_margin=0.2)
    _rate(env['ds'], {'item_id': ITEM_ID}, 10.0)
    result = _run(_price_change(env['ds'], 9.0))
    assert not result.ok
    assert '成本' in result.message


def test_store_range_checks_margin(env):
    _profile(env['ds'], 'store_range', min_margin=0.2)
    _rate(env['ds'], {'item_id': ITEM_ID}, 10.0)
    env['ds'].update('items', ITEM_ID, {'standard_cost': 6.0})
    assert _run(_price_change(env['ds'], 8.0)).ok
    result = _run(_price_change(env['ds'], 7.0))
    assert not result.ok
    assert '毛利率' in result.message


# --------------------------------------------------------------- 下线回落
def _base_price(monkeypatch, traces):
    from meta.services.retail_price_quote import _base_price as resolve_base
    from meta.services.pricing_service import PricingService

    def fake_price_line(self, **kwargs):
        hits = [hit for trace in traces for hit in (trace.get('hit_ids') or [])]
        return {'net_amount': 9.0, 'hit_ids': hits, 'traces': traces}

    monkeypatch.setattr(PricingService, 'price_line', fake_price_line)

    class _StubSequence:
        def get_sequence(self, code):
            return None

    class _StubDS:
        def query(self, sql, params=None):
            return [{'steps': json.dumps(
                [{'seq': 10, 'key_schema_id': 1},
                 {'seq': 20, 'key_schema_id': 2}])}]

    class _StubPricing:
        pricing = _StubSequence()
        ds = _StubDS()

        def _one(self, sql, params):
            return {'key_fields': json.dumps(
                ['location_id', 'item_id'] if params[0] == 1 else ['item_id'])}

    resolved = {'matched': True, 'reason': None,
                'rate_table': {'id': TABLE_ID}, 'procedure_code': 'PP_STD',
                'sequence_code': 'LK_ITEM_STD'}
    return resolve_base(_StubPricing(), resolved, STORE_ID, ITEM_ID,
                        '2026-12-14')


def test_store_price_hit_is_attributed_to_store(monkeypatch):
    result = _base_price(monkeypatch, [{'hit_ids': [1], 'slot_seq': 10}])
    assert result['price_source'] == 'store'
    assert result['unit_price'] == 9.0


def test_fallback_to_item_price_when_store_missing(monkeypatch):
    result = _base_price(monkeypatch,
                         [{'hit_ids': [], 'slot_seq': 10},
                          {'hit_ids': [2], 'slot_seq': 20}])
    assert result['price_source'] == 'base'
    assert result['unit_price'] == 9.0


def test_miss_returns_no_candidate(monkeypatch):
    result = _base_price(monkeypatch, [{'hit_ids': [], 'slot_seq': 10},
                                       {'hit_ids': [], 'slot_seq': 20}])
    assert result['unit_price'] is None
    assert result['reason'] == 'NO_CANDIDATE'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
