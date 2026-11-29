# -*- coding: utf-8 -*-
"""开票就绪判定原语单测（CAP-14 / U-D4）。"""

from decimal import Decimal

from meta.core.billing_readiness import (
    check,
    evaluate,
    first,
    positive_check,
    quantity_check,
    state_check,
)


class TestEvaluate:
    def test_empty_checks_are_billable(self):
        assert evaluate([]) == {'billable': True, 'reasons': []}

    def test_only_unsatisfied_collected_in_order(self):
        result = evaluate([
            check('A', True, '不应出现'),
            check('B', False, '原因二', 'f2'),
            check('C', False, '原因三', 'f3'),
        ])
        assert result['billable'] is False
        assert [item['code'] for item in result['reasons']] == ['B', 'C']
        assert result['reasons'][0] == {
            'code': 'B', 'message': '原因二', 'field': 'f2'}

    def test_first_returns_none_when_billable(self):
        assert first(evaluate([check('A', True)])) is None
        assert first(evaluate([check('A', False, 'x')]))['message'] == 'x'


class TestStateCheck:
    def test_scalar_and_collection_allowed(self):
        assert state_check('E', 'm', 'posted', ('posted', 'closed'))['satisfied']
        assert not state_check('E', 'm', 'draft', ('posted',))['satisfied']

    def test_none_never_in_allowed(self):
        assert not state_check('E', 'm', None, ('posted',))['satisfied']


class TestQuantityCheck:
    def test_within_exact_boundary(self):
        assert quantity_check('E', 'm', 10, 10)['satisfied']

    def test_tolerance_absorbs_tail(self):
        assert quantity_check('E', 'm', 10.00005, 10,
                              tolerance=Decimal('0.0001'))['satisfied']
        assert not quantity_check('E', 'm', 10.01, 10,
                                  tolerance=Decimal('0.0001'))['satisfied']

    def test_string_and_decimal_inputs(self):
        assert quantity_check('E', 'm', '5', Decimal('4'),
                              tolerance='1')['satisfied']

    def test_blank_requested_treated_as_zero(self):
        assert quantity_check('E', 'm', None, 0)['satisfied']
        assert not quantity_check('E', 'm', '', 0, tolerance=-1)['satisfied']


class TestPositiveCheck:
    def test_positive_required(self):
        assert positive_check('E', 'm', 1)['satisfied']
        assert not positive_check('E', 'm', 0)['satisfied']
        assert not positive_check('E', 'm', '-0.1')['satisfied']
        assert not positive_check('E', 'm', None)['satisfied']