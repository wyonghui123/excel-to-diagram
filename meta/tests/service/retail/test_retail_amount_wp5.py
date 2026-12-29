# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具经 _AdapterCompatConnection 将 AUTOINCREMENT 等 SQLite DDL 翻译为 PG 形态，双后端可跑
"""零售报价 / 促销金额口径（WP5 / FR-018~FR-020）回归与交叉一致测试。

依据: docs/specs/spec-pricing-amount-layer-2026-12-28.md §5（WP5）

覆盖:
  · PriceQuote 内部 Decimal + ``to_dict`` 边界兼容 + trace 字段；
  · ``rule_discount`` / ``compute_line_net`` 舍入模式（half_up / half_even /
    toward_zero）与 0 / 2 / 4 位精度；
  · 负净额政策（clamp_zero / allow_negative）显式标记；
  · ``quote_lines`` 编排的精度上下文（arg / currency / default）、
    负净额透传与输出兼容；
  · ``PromotionService.evaluate_line`` 透传 decimals / rounding；
  · 与 WP4 ``amount_kernel.compute_line`` 的交叉一致向量。
"""
import json
import tempfile
from decimal import Decimal
from pathlib import Path

import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection

pytestmark = pytest.mark.unit

from meta.core.amount_kernel import compute_line  # noqa: E402
from meta.services import retail_price_quote as rpq  # noqa: E402
from meta.services.promotion_evaluator import (  # noqa: E402
    NEGATIVE_NET_ALLOW, NEGATIVE_NET_CLAMP, PriceQuote, compute_line_net,
    evaluate, rule_discount,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

AT = '2026-12-14 20:00'
WINDOW = {'valid_from': '2026-12-14 00:00', 'valid_to': '2026-12-15 00:00'}


def _promotion(rules, scopes=None, status='active', **extra):
    promotion = {
        'id': extra.pop('id', 1),
        'code': extra.pop('code', 'P1'),
        'status': status,
        'rules': rules,
        'scopes': scopes if scopes is not None else [],
    }
    promotion.update(WINDOW)
    promotion.update(extra)
    return promotion


def _rule(rule_type, benefit, priority=100, version=1, condition=None,
          rule_id=11):
    return {
        'id': rule_id,
        'type': rule_type,
        'benefit': benefit,
        'condition': condition,
        'priority': priority,
        'version': version,
        'concurrency_mode': 'exclusive',
    }


# ---------------------------------------------------------------- PriceQuote
def test_price_quote_decimal_fields_and_to_dict_compat():
    quote = evaluate({
        'base_price': 10.0, 'qty': 3, 'at': AT, 'store_id': 1, 'item_id': 9,
        'promotions': [_promotion([_rule('percent_off', {'percent': 0.2})])],
    })
    assert isinstance(quote.unit_price, Decimal)
    assert isinstance(quote.discount_amount, Decimal)
    assert quote.unit_price == Decimal('8.00')
    assert quote.discount_amount == Decimal('6.00')
    assert quote.decimals == 2
    assert quote.rounding == 'half_up'
    assert quote.negative_net_policy == NEGATIVE_NET_CLAMP
    assert quote.negative_net_clamped is False
    assert len(quote.trace) == 1

    trace = quote.trace[0]
    assert trace['rule_id'] == 11
    assert trace['condition_matched'] is True
    assert trace['discount_amount'] == '6.00'
    assert trace['decimals'] == 2
    assert trace['rounding'] == 'half_up'
    assert trace['selected'] is True

    payload = quote.to_dict()
    assert payload['unit_price'] == 8.0
    assert payload['unit_price_trace'] == '8.00'
    assert payload['discount_amount'] == 6.0
    assert payload['discount_amount_trace'] == '6.00'
    assert payload['decimals'] == 2
    assert payload['rounding'] == 'half_up'
    assert payload['negative_net_policy'] == NEGATIVE_NET_CLAMP
    assert payload['negative_net_clamped'] is False
    assert payload['trace'][0]['selected'] is True
    assert payload['promotion_hits'][0]['rule_version'] == 1


def test_evaluate_trace_lists_candidates_and_selected_winner():
    cheap = _promotion(
        [_rule('percent_off', {'percent': 0.1}, priority=10, rule_id=21)],
        id=1, code='CHEAP')
    deep = _promotion(
        [_rule('percent_off', {'percent': 0.5}, priority=20, rule_id=22)],
        id=2, code='DEEP')
    quote = evaluate({
        'base_price': Decimal('10'), 'qty': 1, 'at': AT,
        'promotions': [deep, cheap],
    })
    assert len(quote.trace) == 2
    selected = [entry for entry in quote.trace if entry['selected']]
    assert len(selected) == 1
    assert selected[0]['promotion_code'] == 'CHEAP'
    assert selected[0]['rule_id'] == 21
    assert selected[0]['condition_matched'] is True
    assert selected[0]['discount_amount'] == '1.00'
    assert selected[0]['decimals'] == 2
    assert selected[0]['rounding'] == 'half_up'
    assert quote.promotion_hits[0]['rule_id'] == 21


def test_evaluate_same_priority_version_discount_tie_breaks_by_id():
    left = _promotion(
        [_rule('percent_off', {'percent': 0.2}, rule_id=20)],
        id=2, code='LEFT')
    right = _promotion(
        [_rule('percent_off', {'percent': 0.2}, rule_id=10)],
        id=1, code='RIGHT')
    quote = evaluate({
        'base_price': 10, 'qty': 1, 'at': AT,
        'promotions': [left, right],
    })
    assert quote.promotion_hits[0]['rule_id'] == 10


# ---------------------------------------------------------- rounding helpers
@pytest.mark.parametrize('unit_price, expected', [
    ('0.5', {'half_up': '0.01', 'half_even': '0.00', 'toward_zero': '0.00'}),
    ('2.5', {'half_up': '0.03', 'half_even': '0.02', 'toward_zero': '0.02'}),
])
def test_rule_discount_rounding_modes(unit_price, expected):
    rule = _rule('percent_off', {'percent': 0.01})
    for mode, want in expected.items():
        got = rule_discount(rule, unit_price, 1, decimals=2, rounding=mode)
        assert isinstance(got, Decimal)
        assert str(got) == want


def test_rule_discount_legacy_rounding_alias_maps_half_up():
    rule = _rule('percent_off', {'percent': 0.01})
    assert str(rule_discount(rule, '0.5', 1, decimals=2, rounding='round')) == '0.01'
    assert str(rule_discount(rule, '0.5', 1, decimals=2, rounding='down')) == '0.00'


def test_evaluate_precision_0_2_4():
    promotions = [_promotion([_rule('percent_off', {'percent': 0.25})])]
    base = {'base_price': '10.01', 'qty': 1, 'at': AT,
            'promotions': promotions}

    zero = evaluate(dict(base, decimals=0))
    assert zero.decimals == 0
    assert zero.discount_amount == Decimal('3')
    assert zero.unit_price == Decimal('7')
    assert zero.trace[0]['decimals'] == 0

    two = evaluate(dict(base, decimals=2))
    assert two.discount_amount == Decimal('2.50')
    assert two.unit_price == Decimal('7.51')

    four = evaluate(dict(base, decimals=4))
    assert four.discount_amount == Decimal('2.5025')
    assert four.unit_price == Decimal('7.5075')
    assert four.trace[0]['discount_amount'] == '2.5025'


def test_evaluate_negative_net_policy_is_recorded():
    promotions = [_promotion([_rule('amount_off', {'amount': 99})])]
    quote = evaluate({
        'base_price': 10, 'qty': 1, 'at': AT, 'promotions': promotions,
        'negative_net_policy': NEGATIVE_NET_ALLOW,
    })
    assert quote.negative_net_policy == NEGATIVE_NET_ALLOW
    assert quote.negative_net_clamped is False
    assert quote.promotion_hits[0]['discount_amount'] == 10.0
    # 规则折扣自身不超过行金额，因此净额为 0 而非负值
    assert quote.unit_price == Decimal('0.00')


def test_compute_line_net_basic_and_rounding():
    net, clamped = compute_line_net(10, 2, 5)
    assert net == Decimal('15.00')
    assert clamped is False

    net, clamped = compute_line_net('0.005', 1, 0, decimals=2, rounding='half_up')
    assert net == Decimal('0.01')
    net, clamped = compute_line_net('0.005', 1, 0, decimals=2, rounding='half_even')
    assert net == Decimal('0.00')
    net, clamped = compute_line_net('0.005', 1, 0, decimals=2, rounding='toward_zero')
    assert net == Decimal('0.00')

    net, clamped = compute_line_net('10', 1, 0, decimals=4)
    assert net == Decimal('10.0000')


def test_compute_line_net_negative_policies():
    net, clamped = compute_line_net(10, 1, 15)
    assert net == Decimal('0.00')
    assert clamped is True

    net, clamped = compute_line_net(
        10, 1, 15, negative_net_policy=NEGATIVE_NET_ALLOW)
    assert net == Decimal('-5.00')
    assert clamped is False

    net, clamped = compute_line_net(
        10, 1, 15, decimals=0, rounding='half_up')
    assert str(net) == '0'
    assert clamped is True

    with pytest.raises(ValueError):
        compute_line_net(10, 1, 15, negative_net_policy='bogus')


# ------------------------------------------------------------- quote_lines
@pytest.fixture
def ds():
    conn = _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='wp5_')), 'mem.db'))
    ds = MemDataSource(conn)
    try:
        yield ds
    finally:
        conn.close()


def _patch_quote(monkeypatch, *, base_price='10.00',
                 promotions=None, currency_meta=None,
                 evaluate_line=None):
    monkeypatch.setattr(
        rpq.RetailAvailabilityService, 'require_store',
        lambda self, store_id: {'id': store_id, 'org_id': 1})
    monkeypatch.setattr(
        rpq.PricingDeterminationService, 'resolve',
        lambda self, **kwargs: {
            'matched': True, 'rate_table': {'id': 3},
            'procedure_code': 'P', 'sequence_code': 'S'})
    price = Decimal(str(base_price))

    def fake_base(pricing, resolved, store_id, item_id, at, *,
                  decimals=2, rounding='half_up'):
        return {'unit_price': price, 'reason': None, 'price_source': 'store'}

    monkeypatch.setattr(rpq, '_base_price', fake_base)
    monkeypatch.setattr(
        rpq.PromotionService, 'load_context',
        lambda self, at=None, store_id=None, item_id=None:
            list(promotions or ()))
    if currency_meta is not None:
        monkeypatch.setattr(
            rpq, 'resolve_currency_meta',
            lambda ds, currency, **kw: currency_meta)
    if evaluate_line is not None:
        monkeypatch.setattr(
            rpq.PromotionService, 'evaluate_line', evaluate_line)


def test_quote_lines_decimal_precision_and_context(ds, monkeypatch):
    _patch_quote(monkeypatch, base_price='1.2345')
    result = rpq.quote_lines(
        ds, store_id=7, decimals=4,
        lines=[{'item_id': 9, 'quantity': 3}], at=AT)
    assert result['pricing_failed'] is False
    assert result['reference_net'] == 3.7035
    assert result['amount_context'] == {
        'decimals': 4, 'rounding': 'half_up',
        'negative_net_policy': 'clamp_zero', 'source': 'argument',
    }
    item = result['items'][0]
    assert item['base_price'] == 1.2345
    assert item['line_net'] == 3.7035
    assert item['line_net_trace'] == '3.7035'
    assert item['quantity'] == 3.0
    assert item['negative_net_clamped'] is False


def test_quote_lines_currency_decimal_places(ds, monkeypatch):
    _patch_quote(
        monkeypatch, base_price='10',
        currency_meta={'id': 5, 'code': 'JPY', 'decimal_places': 0})
    promotions = [_promotion([_rule('percent_off', {'percent': 0.25})])]
    _patch_quote(
        monkeypatch, base_price='10', promotions=promotions,
        currency_meta={'id': 5, 'code': 'JPY', 'decimal_places': 0})
    result = rpq.quote_lines(
        ds, store_id=7, currency='JPY',
        lines=[{'item_id': 9, 'quantity': 1}], at=AT)
    context = result['amount_context']
    assert context['decimals'] == 0
    assert context['source'] == 'currency'
    assert context['currency'] == 'JPY'
    item = result['items'][0]
    # 10 × 25% = 2.5 → 0 位 half_up 3；净额 = 10 - 3 = 7
    assert item['discount_amount'] == 3.0
    assert item['line_net'] == 7.0
    assert item['line_net_trace'] == '7'
    assert result['reference_net'] == 7.0


def test_quote_lines_currency_lookup_failure_falls_back(ds, monkeypatch):
    _patch_quote(monkeypatch, base_price='10')

    def boom(ds_, currency, **kw):
        raise RuntimeError('currencies table missing')

    monkeypatch.setattr(rpq, 'resolve_currency_meta', boom)
    result = rpq.quote_lines(
        ds, store_id=7, currency='JPY',
        lines=[{'item_id': 9, 'quantity': 1}], at=AT)
    context = result['amount_context']
    assert context['decimals'] == 2
    assert context['source'] == 'default'
    assert 'currency' not in context
    assert result['items'][0]['line_net'] == 10.0


def test_quote_lines_negative_net_clamped_and_allowed(ds, monkeypatch):
    def over_discount(self, **kwargs):
        return {
            'unit_price': 0.0, 'price_source': 'promotion',
            'discount_amount': 15.0,
            'discount_amount_trace': '15.00',
            'promotion_hits': [],
            'negative_net_clamped': False,
        }

    _patch_quote(monkeypatch, base_price='10', evaluate_line=over_discount)
    clamped = rpq.quote_lines(
        ds, store_id=7, lines=[{'item_id': 9, 'quantity': 1}], at=AT)
    assert clamped['items'][0]['negative_net_clamped'] is True
    assert clamped['items'][0]['line_net'] == 0.0
    assert clamped['reference_net'] == 0.0

    allowed = rpq.quote_lines(
        ds, store_id=7,
        negative_net_policy=NEGATIVE_NET_ALLOW,
        lines=[{'item_id': 9, 'quantity': 1}], at=AT)
    assert allowed['items'][0]['negative_net_clamped'] is False
    assert allowed['items'][0]['line_net'] == -5.0
    assert allowed['reference_net'] == -5.0
    assert allowed['amount_context']['negative_net_policy'] == \
        NEGATIVE_NET_ALLOW


def test_quote_lines_invalid_negative_policy_raises(ds):
    with pytest.raises(ValueError):
        rpq.quote_lines(
            ds, store_id=7, negative_net_policy='bogus',
            lines=[{'item_id': 9, 'quantity': 1}], at=AT)


# ------------------------------------------------- PromotionService passthrough
@pytest.fixture
def promo_ds():
    from meta.migrations import v566__retail_pricing_promotion as v566
    from meta.migrations import v684__promotion_rule_binding as v684
    conn = _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='wp5_p_')), 'mem.db'))
    try:
        for ddl in v566.TABLE_SQLS:
            conn.execute(ddl)
        v684.migrate_conn(conn)
        conn.execute(
            'CREATE TABLE IF NOT EXISTS approval_policies ('
            'id INTEGER PRIMARY KEY AUTOINCREMENT, scope_bo TEXT, '
            'trigger_action TEXT, status TEXT, code TEXT, name TEXT, '
            'priority INTEGER, effective_from TEXT)')
        data_source = MemDataSource(conn)
        promotion_id = data_source.insert('promotions', {
            'code': 'P5', 'name': 'P5', 'channel': 'all',
            'status': 'approved',
            'valid_from': WINDOW['valid_from'],
            'valid_to': WINDOW['valid_to'], 'tenant_id': 1,
        })
        rule_id = data_source.insert('promotion_rules', {
            'type': 'percent_off', 'concurrency_mode': 'exclusive',
            'priority': 100, 'benefit': json.dumps({'percent': 0.01}),
            'version': 1, 'tenant_id': 1,
        })
        data_source.insert('promotion_rule_bindings', {
            'promotion_id': promotion_id, 'promotion_rule_id': rule_id,
            'priority': 100, 'status': 'active', 'tenant_id': 1,
        })
        data_source.insert('promotion_scopes', {
            'promotion_id': promotion_id, 'scope_type': 'store',
            'scope_ref': '7', 'tenant_id': 1,
        })
        yield data_source
    finally:
        conn.close()


def test_promotion_service_evaluate_line_passthrough(promo_ds):
    from meta.services.promotion_service import PromotionService

    service = PromotionService(promo_ds)
    half_up = service.evaluate_line(
        base_price=2.5, qty=1, at=AT, store_id=7, item_id=9,
        decimals=2, rounding='half_up')
    assert half_up['discount_amount'] == 0.03
    assert half_up['discount_amount_trace'] == '0.03'
    assert half_up['unit_price'] == 2.47
    assert half_up['rounding'] == 'half_up'
    assert half_up['decimals'] == 2
    assert half_up['trace'][0]['rounding'] == 'half_up'
    assert half_up['trace'][0]['decimals'] == 2

    half_even = service.evaluate_line(
        base_price=2.5, qty=1, at=AT, store_id=7, item_id=9,
        decimals=2, rounding='half_even')
    assert half_even['discount_amount'] == 0.02
    assert half_even['discount_amount_trace'] == '0.02'
    assert half_even['unit_price'] == 2.48
    assert half_even['rounding'] == 'half_even'
    assert half_even['trace'][0]['rounding'] == 'half_even'

    toward_zero = service.evaluate_line(
        base_price=2.5, qty=1, at=AT, store_id=7, item_id=9,
        decimals=2, rounding='toward_zero')
    assert toward_zero['discount_amount'] == 0.02
    assert toward_zero['rounding'] == 'toward_zero'

    zero_dp = service.evaluate_line(
        base_price=10, qty=1, at=AT, store_id=7, item_id=9, decimals=0)
    assert zero_dp['decimals'] == 0
    assert zero_dp['discount_amount'] == 0.0
    assert zero_dp['price_source'] == 'base'


# ------------------------------------------- cross consistency with kernel
@pytest.mark.parametrize('qty, price, pct, decimals, rounding', [
    (3, '10', '20', 2, 'half_up'),
    (2, '100', '10', 2, 'half_up'),
    (4, '2.5', '25', 2, 'half_up'),
    (1, '0.5', '1', 2, 'half_up'),
    (1, '2.5', '1', 2, 'half_even'),
    (1, '1.5', '1', 2, 'toward_zero'),
    (2, '10.01', '12.5', 4, 'half_up'),
])
def test_evaluator_matches_amount_kernel_vectors(
        qty, price, pct, decimals, rounding):
    promotions = [_promotion(
        [_rule('percent_off', {'percent': Decimal(pct) / Decimal('100')})])]
    quote = evaluate({
        'base_price': price, 'qty': qty, 'at': AT,
        'promotions': promotions,
        'decimals': decimals, 'rounding': rounding,
    })
    kernel = compute_line(
        qty, price, discount_pct=pct, decimals=decimals, rounding=rounding)
    assert quote.discount_amount == kernel['discount_amount']
    net, clamped = compute_line_net(
        price, qty, quote.discount_amount,
        decimals=decimals, rounding=rounding)
    assert net == kernel['net_amount']
    assert clamped is False
    assert quote.unit_price == (kernel['net_amount'] / Decimal(qty)).quantize(
        Decimal(1).scaleb(-decimals))
