# -*- coding: utf-8 -*-
"""零售 R3 促销求值器（纯函数）：唯一生效价 / 范围 / 门槛 / 排他裁决。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §4.4.6 / §12.7.7（A）
"""

import pytest

pytestmark = pytest.mark.unit

from meta.services.promotion_evaluator import (  # noqa: E402
    PRICE_SOURCE_BASE, PRICE_SOURCE_PROMOTION, PriceQuote,
    condition_matches, evaluate, is_promotion_effective, rule_discount,
    scope_matches,
)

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


def _rule(rule_type, benefit, priority=100, version=1, condition=None):
    return {
        'id': 11,
        'type': rule_type,
        'benefit': benefit,
        'condition': condition,
        'priority': priority,
        'version': version,
        'concurrency_mode': 'exclusive',
    }


def test_no_promotion_returns_base_quote():
    quote = evaluate({'base_price': 10.0, 'qty': 2, 'at': AT})
    assert isinstance(quote, PriceQuote)
    assert quote.unit_price == 10.0
    assert quote.price_source == PRICE_SOURCE_BASE
    assert quote.promotion_hits == ()


def test_percent_off_applies_to_line():
    quote = evaluate({
        'base_price': 10.0, 'qty': 3, 'at': AT, 'store_id': 1, 'item_id': 9,
        'promotions': [_promotion([_rule('percent_off', {'percent': 0.2})])],
    })
    assert quote.price_source == PRICE_SOURCE_PROMOTION
    assert quote.discount_amount == 6.0
    assert quote.unit_price == 8.0
    assert quote.promotion_hits[0]['rule_type'] == 'percent_off'
    assert quote.promotion_hits[0]['rule_version'] == 1


def test_percent_accepts_hundred_based_value():
    quote = evaluate({
        'base_price': 10.0, 'qty': 1, 'at': AT,
        'promotions': [_promotion([_rule('amount_off', {'amount': 0})])],
    })
    assert quote.price_source == PRICE_SOURCE_BASE
    quote = evaluate({
        'base_price': 10.0, 'qty': 1, 'at': AT,
        'promotions': [_promotion(
            [_rule('percent_off', {'percent': 20})])],
    })
    assert quote.discount_amount == 2.0


def test_exclusive_priority_wins_single_hit():
    cheap = _promotion([_rule('percent_off', {'percent': 0.1}, priority=10)],
                       id=1, code='CHEAP')
    deep = _promotion([_rule('percent_off', {'percent': 0.5}, priority=20)],
                      id=2, code='DEEP')
    quote = evaluate({
        'base_price': 10.0, 'qty': 1, 'at': AT,
        'promotions': [deep, cheap],
    })
    assert len(quote.promotion_hits) == 1
    assert quote.promotion_hits[0]['promotion_code'] == 'CHEAP'
    assert quote.discount_amount == 1.0


def test_same_priority_prefers_latest_version():
    old = _promotion([_rule('percent_off', {'percent': 0.1}, version=1)],
                     id=1, code='OLD')
    new = _promotion([_rule('percent_off', {'percent': 0.3}, version=2)],
                     id=2, code='NEW')
    quote = evaluate({
        'base_price': 10.0, 'qty': 1, 'at': AT, 'promotions': [old, new],
    })
    assert quote.promotion_hits[0]['promotion_code'] == 'NEW'
    assert quote.promotion_hits[0]['rule_version'] == 2


def test_scope_must_match_declared_dimension():
    scoped = _promotion([_rule('percent_off', {'percent': 0.2})],
                        scopes=[{'scope_type': 'store', 'scope_ref': '7'}],
                        id=1)
    other_store = evaluate({
        'base_price': 10.0, 'qty': 1, 'at': AT, 'store_id': 8,
        'promotions': [scoped],
    })
    assert other_store.price_source == PRICE_SOURCE_BASE
    same_store = evaluate({
        'base_price': 10.0, 'qty': 1, 'at': AT, 'store_id': 7,
        'promotions': [scoped],
    })
    assert same_store.price_source == PRICE_SOURCE_PROMOTION


def test_item_group_scope_matches_any_group():
    scoped = _promotion([_rule('amount_off', {'amount': 2})],
                        scopes=[{'scope_type': 'item_group',
                                 'scope_ref': '31'}])
    hit = evaluate({
        'base_price': 10.0, 'qty': 1, 'at': AT,
        'item_group_ids': [31, 32], 'promotions': [scoped],
    })
    miss = evaluate({
        'base_price': 10.0, 'qty': 1, 'at': AT,
        'item_group_ids': [32], 'promotions': [scoped],
    })
    assert hit.discount_amount == 2.0
    assert miss.price_source == PRICE_SOURCE_BASE


def test_time_window_and_status_gate():
    promotion = _promotion([_rule('percent_off', {'percent': 0.2})])
    assert is_promotion_effective(promotion, AT) is True
    assert is_promotion_effective(promotion, '2026-12-15 00:00') is False
    assert is_promotion_effective(promotion, '2026-12-13 23:59') is False
    assert is_promotion_effective(
        dict(promotion, status='draft'), AT) is False
    assert is_promotion_effective(
        dict(promotion, status='revoked'), AT) is False
    assert is_promotion_effective(
        dict(promotion), '2026-12-14T20:00') is True


def test_condition_min_amount_and_min_qty():
    rule = _rule('amount_off', {'amount': 5},
                 condition={'min_amount': 100, 'min_qty': 3})
    assert condition_matches(rule['condition'], 3, 120) is True
    assert condition_matches(rule['condition'], 2, 120) is False
    assert condition_matches(rule['condition'], 3, 90) is False
    quote = evaluate({
        'base_price': 20.0, 'qty': 2, 'at': AT,
        'promotions': [_promotion([rule])],
    })
    assert quote.price_source == PRICE_SOURCE_BASE


def test_time_window_condition_uses_time_of_day():
    rule = _rule('percent_off', {'percent': 0.5},
                 condition={'time_window': {'from': '19:00', 'to': '22:00'}})
    assert condition_matches(rule['condition'], 1, 10, '2026-12-14 20:00')
    assert not condition_matches(
        rule['condition'], 1, 10, '2026-12-14 18:59')


def test_buy_x_get_y_and_bundle_and_nth():
    assert rule_discount(
        _rule('buy_x_get_y', {'buy_qty': 2, 'gift_qty': 1}), 10.0, 6) == 20.0
    assert rule_discount(
        _rule('bundle_price', {'bundle_qty': 3, 'bundle_amount': 25}), 10.0,
        3) == pytest.approx(5.0)
    assert rule_discount(
        _rule('nth_discount', {'nth': 2, 'percent': 0.5}), 10.0, 4) == 10.0
    assert rule_discount(
        _rule('member_price', {'unit_price': 8}), 10.0, 2) == 4.0


def test_discount_never_exceeds_line_amount():
    assert rule_discount(
        _rule('amount_off', {'amount': 100}), 10.0, 1) == 10.0
    assert rule_discount(
        _rule('percent_off', {'percent': 300}), 10.0, 1) == 10.0


def test_declaration_json_text_is_accepted():
    promotion = _promotion(
        [_rule('percent_off', '{"percent": 0.25}')], id=5, code='JSON')
    quote = evaluate({
        'base_price': 8.0, 'qty': 2, 'at': AT, 'promotions': [promotion],
    })
    assert quote.discount_amount == 4.0
    assert quote.unit_price == 6.0


def test_scope_matches_without_rows_means_all_stores():
    assert scope_matches([], store_id=1, item_id=2) is True
    assert scope_matches(None, store_id=1) is True
    assert scope_matches(
        [{'scope_type': 'item', 'scope_ref': '2'}], item_id=2) is True
    assert scope_matches(
        [{'scope_type': 'item', 'scope_ref': '2'}], item_id=3) is False
    assert scope_matches(
        [{'scope_type': 'member_tier', 'scope_ref': 'gold'}],
        member_tier=None) is False
