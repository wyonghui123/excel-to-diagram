# -*- coding: utf-8 -*-
"""CAP-32 状态 × 字段冻结内核测试（U-H1）。

口径：
- 只有字段出现在 `data` 中且值变化才拒绝（缺键 ≠ 显式 None）。
- 创建态不校验；`when` 未命中完全不触碰。
- 错误类 / 错误码由调用方 `error_factory(field, rule)` 注入。
"""

import pytest

pytestmark = pytest.mark.unit

from meta.core.field_freeze import (
    FieldFrozenError,
    assert_unlocked,
    policies_for,
    select_policies,
)


def _policy(**overrides):
    policy = {
        'id': 'test_policy',
        'fields': ['quote_no'],
        'when': {'state': ['submitted']},
        'effect': 'readonly',
        'rule': 'SQ_ERR_FIELD_LOCKED',
    }
    policy.update(overrides)
    return policy


class TestAssertUnlocked:
    def test_create_state_is_not_checked(self):
        assert_unlocked(
            {'quote_no': 'Q2'}, None, is_create=True,
            policies=[_policy()], context={'state': 'submitted'})

    def test_missing_key_differs_from_explicit_none(self):
        old = {'quote_no': 'Q1'}
        # 缺键：完全不校验
        assert_unlocked(
            {'currency_id': 'USD'}, old,
            policies=[_policy()], context={'state': 'submitted'})
        # 显式 None：视为改值
        with pytest.raises(FieldFrozenError):
            assert_unlocked(
                {'quote_no': None}, old,
                policies=[_policy()], context={'state': 'submitted'})

    def test_when_not_matched_leaves_field_untouched(self):
        assert_unlocked(
            {'quote_no': 'Q2'}, {'quote_no': 'Q1'},
            policies=[_policy()], context={'state': 'draft'})

    @pytest.mark.parametrize('effect', ['readonly', 'hidden', 'locked'])
    def test_freeze_effects(self, effect):
        policy = _policy() if effect != 'locked' else _policy(effect='readonly')
        entries = select_policies([policy])
        if effect == 'locked':
            from dataclasses import replace
            entries = [replace(entries[0], effect='locked')]
        with pytest.raises(FieldFrozenError):
            assert_unlocked(
                {'quote_no': 'Q2'}, {'quote_no': 'Q1'},
                policies=entries, context={'state': 'submitted'})

    def test_unknown_effect_does_not_block(self):
        assert_unlocked(
            {'quote_no': 'Q2'}, {'quote_no': 'Q1'},
            policies=[_policy(effect='required')],
            context={'state': 'submitted'})

    def test_error_factory_injects_field_and_rule(self):
        seen = {}

        class _Err(Exception):
            pass

        def factory(field, rule):
            seen['field'] = field
            seen['rule'] = rule
            return _Err('boom')

        with pytest.raises(_Err):
            assert_unlocked(
                {'quote_no': 'Q2'}, {'quote_no': 'Q1'},
                policies=[_policy()], context={'state': 'submitted'},
                error_factory=factory)
        assert seen == {'field': 'quote_no', 'rule': 'SQ_ERR_FIELD_LOCKED'}

    def test_comparator_can_relax_text_diff(self):
        assert_unlocked(
            {'quote_no': 1001}, {'quote_no': '1001'},
            policies=[_policy()], context={'state': 'submitted'},
            comparator=lambda field, old, new: str(old) == str(new))

    def test_always_policy_matches_any_state(self):
        policy = _policy(when={'always': True})
        with pytest.raises(FieldFrozenError):
            assert_unlocked(
                {'quote_no': 'Q2'}, {'quote_no': 'Q1'},
                policies=[policy], context={'state': None})

    def test_select_policies_filters_by_rule_and_id(self):
        entries = select_policies([
            _policy(id='a', rule='R-A'),
            _policy(id='b', rule='R-B'),
        ])
        assert [e.policy_id for e in select_policies(entries, rule='R-B')] == ['b']
        assert [e.policy_id for e in select_policies(entries, policy_id='a')] == ['a']


class TestWhitelistFreeze:
    """[CAP-32b 2026-12-12] `freeze_all_except`：除白名单外全冻结。"""

    def _whitelist(self, **overrides):
        policy = {
            'id': 'receipt_posted_immutable',
            'freeze_all_except': True,
            'except': ['status', 'remark'],
            'when': {'state': ['posted']},
            'effect': 'readonly',
            'rule': 'RC_POSTED_IMMUTABLE',
        }
        policy.update(overrides)
        return policy

    def test_except_fields_pass(self):
        assert_unlocked(
            {'status': 'posted', 'remark': 'ok'},
            {'status': 'draft', 'remark': 'x'},
            policies=[self._whitelist()], context={'state': 'posted'})

    def test_other_changed_fields_are_frozen(self):
        old = {'receipt_no': 'R1', 'supplier_party_id': 1}
        for payload in ({'receipt_no': 'R2'}, {'supplier_party_id': 2}):
            with pytest.raises(FieldFrozenError):
                assert_unlocked(payload, old, policies=[self._whitelist()],
                                context={'state': 'posted'})
        # 声明中从未出现的新字段同样冻结（白名单语义：新增字段默认锁定）
        with pytest.raises(FieldFrozenError):
            assert_unlocked({'future_field': 1}, old,
                            policies=[self._whitelist()],
                            context={'state': 'posted'})

    def test_unchanged_key_passes(self):
        assert_unlocked({'receipt_no': 'R1'}, {'receipt_no': 'R1'},
                        policies=[self._whitelist()], context={'state': 'posted'})

    def test_when_not_matched_passes(self):
        assert_unlocked({'receipt_no': 'R2'}, {'receipt_no': 'R1'},
                        policies=[self._whitelist()], context={'state': 'draft'})

    def test_parser_rejects_mixed_shapes(self):
        mixed = self._whitelist(fields=['receipt_no'])
        no_except = self._whitelist()
        no_except.pop('except')
        orphan = dict(_policy())
        orphan['except'] = ['quote_no']
        for payload in (mixed, no_except, orphan):
            with pytest.raises(ValueError):
                select_policies([payload])


class TestYamlDeclarations:
    """四种单据的字段级 diff：声明覆盖的字段冻结，未声明字段放行。"""

    def test_sales_quotation_left_draft_fields(self):
        policies = policies_for('sales_quotation', rule='SQ_ERR_FIELD_LOCKED')
        assert policies
        old = {field: 'old' for field in (
            'customer_account_id', 'currency_id', 'exchange_rate',
            'document_type_id', 'quote_date', 'valid_from')}
        for field in old:
            with pytest.raises(FieldFrozenError):
                assert_unlocked(
                    {field: 'new'}, old, policies=policies,
                    context={'state': 'submitted'})
        # [DTBO-M7] 与 field_policies 对齐后 payment_term_id 等金额/条款字段同样冻结
        for field in ('payment_term_id', 'gross_amount', 'sales_org_id'):
            with pytest.raises(FieldFrozenError):
                assert_unlocked(
                    {field: 'new'}, {field: 'old'},
                    policies=policies, context={'state': 'submitted'})

    def test_sales_contract_blank_old_is_skipped(self):
        policies = policies_for('sales_contract', rule='C-R3')
        with pytest.raises(FieldFrozenError):
            assert_unlocked(
                {'contract_no': 'C2'}, {'contract_no': 'C1'},
                policies=policies, context={'state': 'active'},
                comparator=lambda f, o, n: (o is None or o == '')
                or str(o) == str(n or ''))
        # 旧值为空：按原口径跳过
        assert_unlocked(
            {'contract_no': 'C2'}, {'contract_no': None},
            policies=policies, context={'state': 'active'},
            comparator=lambda f, o, n: (o is None or o == '')
            or str(o) == str(n or ''))

    @pytest.mark.parametrize('policy_id,editable', [
        ('sales_order_schedule_locked_after_draft', 'promised_qty'),
        ('sales_order_schedule_billing_locked_after_draft', 'billing_percent'),
    ])
    def test_sales_order_schedule_policy_split(self, policy_id, editable):
        policies = policies_for(
            'sales_order_schedule', policy_id=policy_id)
        with pytest.raises(FieldFrozenError):
            assert_unlocked(
                {'schedule_no': 'S2'}, {'schedule_no': 'S1'},
                policies=policies, context={'state': 'confirmed'},
                comparator=lambda f, o, n: str(o) == str(n))
        assert_unlocked(
            {editable: '2'}, {editable: '1'},
            policies=policies, context={'state': 'confirmed'},
            comparator=lambda f, o, n: str(o) == str(n))

    def test_customer_invoice_line_identity_fields(self):
        credit = policies_for(
            'customer_invoice_line', rule='INVOICE_CREDIT_LINE_LOCKED')
        plan = policies_for(
            'customer_invoice_line', rule='INVOICE_LINE_SOURCE_LOCKED')
        with pytest.raises(FieldFrozenError):
            assert_unlocked(
                {'original_invoice_line_id': 2},
                {'original_invoice_line_id': 1}, policies=credit)
        with pytest.raises(FieldFrozenError):
            assert_unlocked(
                {'schedule_id': 2}, {'schedule_id': 1}, policies=plan)
        # 计划行金额按 EPSILON 容差（由调用方 comparator 提供）
        assert_unlocked(
            {'billing_base_amount': '100.0000001'},
            {'billing_base_amount': '100.0'}, policies=plan,
            comparator=lambda f, o, n: abs(float(o) - float(n)) <= 0.0001)

    def test_receipt_posted_whitelist_declaration(self):
        """R-RC-6 / R-RC-12：`receipt.yaml` 声明化后仍只放行白名单字段。"""
        policies = policies_for('receipt', policy_id='receipt_posted_immutable')
        assert policies and policies[0].freeze_all
        old = {'receipt_no': 'R1', 'actual_arrival_date': None,
               'remark': 'a', 'status': 'posted', 'reversed_at': None}
        with pytest.raises(FieldFrozenError):
            assert_unlocked({'receipt_no': 'R2'}, old, policies=policies,
                            context={'state': 'posted'})
        assert_unlocked(
            {'actual_arrival_date': '2026-12-12', 'remark': 'b'},
            old, policies=policies, context={'state': 'posted'})
        # 冲销状态同样命中
        with pytest.raises(FieldFrozenError):
            assert_unlocked({'receipt_no': 'R2'}, old, policies=policies,
                            context={'state': 'reversed'})