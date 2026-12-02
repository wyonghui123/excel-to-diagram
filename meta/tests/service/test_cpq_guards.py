# -*- coding: utf-8 -*-
"""CPQ T3 / T6 守卫单测

· T3 EquipmentGuardInterceptor: service_end > service_start
· T6 行折扣闸门: 超阈值或存在改价行 → 合成审批快照
"""

from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.equipment_guard_interceptor import (
    EquipmentGuardInterceptor,
)
from meta.core.interceptors.sales_quotation_guard_interceptor import (
    _QUOTE_GATE_KWARGS,
)
from meta.services.document_approval_gate import DocumentApprovalGate


def _equipment_context(action='crud_create', params=None, old_data=None):
    return SimpleNamespace(
        meta_object=SimpleNamespace(id='equipment'),
        action=action,
        params=params or {},
        old_data=old_data or {},
    )


class TestEquipmentGuard:
    def test_should_execute_only_for_equipment_writes(self):
        guard = EquipmentGuardInterceptor()
        assert guard.should_execute(_equipment_context()) is True
        assert guard.should_execute(
            _equipment_context(action='crud_delete')) is False
        context = _equipment_context()
        context.meta_object = SimpleNamespace(id='item')
        assert guard.should_execute(context) is False

    def test_valid_service_period_passes(self):
        EquipmentGuardInterceptor().before_action(_equipment_context(
            params={'service_start': '2026-01-01',
                    'service_end': '2027-01-01'}))

    @pytest.mark.parametrize('start, end', [
        ('2026-01-01', '2026-01-01'),
        ('2026-01-01', '2025-12-31'),
    ])
    def test_invalid_service_period_raises(self, start, end):
        with pytest.raises(ValidationFailedError) as error:
            EquipmentGuardInterceptor().before_action(_equipment_context(
                params={'service_start': start, 'service_end': end}))
        assert '服务结束日期' in str(error.value)

    def test_update_merges_old_data(self):
        guard = EquipmentGuardInterceptor()
        # 旧 start + 新 end 组合非法
        with pytest.raises(ValidationFailedError):
            guard.before_action(_equipment_context(
                action='crud_update',
                params={'service_end': '2025-12-31'},
                old_data={'service_start': '2026-01-01'}))
        # 只改无关字段不触发
        guard.before_action(_equipment_context(
            action='crud_update',
            params={'name': 'X'},
            old_data={'service_start': '2026-01-01',
                      'service_end': '2027-01-01'}))


class _FakeDataSource:
    def __init__(self, rows=None, error=None):
        self._rows = rows or []
        self._error = error

    def query(self, _sql, _params=None):
        if self._error:
            raise self._error
        return self._rows


def _gate(rows=None, error=None, old_data=None):
    """闸门单测入口：直接构造公共实现，阈值固定 5%。"""
    gate = DocumentApprovalGate(_FakeDataSource(rows, error), 'sales_quotation',
                                **_QUOTE_GATE_KWARGS)
    gate.discount_threshold = lambda _data: 5.0
    return gate.line_gate(1, {'status': 'draft'}, old_data)


def test_discount_gate_ignores_lines_within_threshold():
    assert _gate(rows=[{'max_discount': 5, 'override_count': 0}]) is None


def test_discount_gate_triggers_on_excess_discount():
    snapshot = _gate(rows=[{'max_discount': 8, 'override_count': 0}])
    assert snapshot['policy_code'] == 'SQ_LINE_DISCOUNT'
    assert snapshot['max_discount_percent'] == 8
    assert snapshot['threshold_percent'] == 5
    assert snapshot['steps'] == []


def test_discount_gate_triggers_on_price_override():
    snapshot = _gate(rows=[{'max_discount': 0, 'override_count': 2}])
    assert snapshot['override_count'] == 2
    assert snapshot['trigger'] == 'line_discount'


def test_discount_gate_query_failure_does_not_block():
    assert _gate(error=RuntimeError('db down')) is None


def _order_gate(rows=None):
    from meta.core.interceptors.sales_order_guard_interceptor import (
        _ORDER_GATE_KWARGS,
    )
    gate = DocumentApprovalGate(_FakeDataSource(rows), 'sales_order',
                                **_ORDER_GATE_KWARGS)
    gate.discount_threshold = lambda _data: 5.0
    return gate.line_gate(1, {'status': 'draft'})


def test_order_discount_gate_uses_order_policy():
    snapshot = _order_gate(rows=[{'max_discount': 9, 'override_count': 0}])
    assert snapshot['policy_code'] == 'SO_LINE_DISCOUNT'
    assert snapshot['order_id'] == 1
    assert snapshot['threshold_percent'] == 5


class TestDomainRules:
    """P0：manage_service（含 Excel 导入）与拦截器共用同一不变量。"""

    def test_create_rejects_end_not_after_start(self):
        from meta.core.domain_rules import validate_domain_record
        errors = validate_domain_record('equipment', {
            'service_start': '2026-01-01', 'service_end': '2026-01-01'})
        assert errors and errors[0]['rule'] == 'EQ_ERR_SERVICE_PERIOD'

    def test_update_merges_old_values(self):
        from meta.core.domain_rules import validate_domain_record
        errors = validate_domain_record(
            'equipment', {'service_end': '2025-12-31'},
            {'service_start': '2026-01-01', 'service_end': '2026-06-30'})
        assert errors and errors[0]['field_name'] == 'service_end'

    def test_valid_or_partial_data_passes(self):
        from meta.core.domain_rules import validate_domain_record
        assert validate_domain_record('equipment', {
            'service_start': '2026-01-01', 'service_end': '2027-01-01'}) == []
        assert validate_domain_record('equipment', {'service_end': '2027-01-01'}) == []
        assert validate_domain_record('item', {'service_start': 'x'}) == []

    def test_order_confirm_requires_approval(self):
        """C：确认跃迁的审批门槛在 manage/导入路径同样生效。"""
        from meta.core.domain_rules import validate_domain_record
        errors = validate_domain_record(
            'sales_order', {'status': 'confirmed'},
            {'status': 'submitted', 'approval_status': 'pending'})
        assert errors and errors[0]['rule'] == 'ORDER_APPROVAL_REQUIRED'
        assert errors[0]['field_name'] == 'approval_status'

    def test_order_confirm_allows_approved_or_not_required(self):
        from meta.core.domain_rules import validate_domain_record
        for approval in ('approved', 'not_required'):
            assert validate_domain_record(
                'sales_order', {'status': 'confirmed'},
                {'status': 'submitted', 'approval_status': approval}) == []

    def test_order_confirm_gate_skips_create_and_noop(self):
        from meta.core.domain_rules import validate_domain_record
        # 创建即 confirmed：与拦截器链一致，不在创建时拦
        assert validate_domain_record('sales_order', {'status': 'confirmed'}) == []
        # 已是 confirmed 的更新不重复判定
        assert validate_domain_record(
            'sales_order', {'status': 'confirmed'},
            {'status': 'confirmed', 'approval_status': 'pending'}) == []
        # 非确认跃迁不判定
        assert validate_domain_record(
            'sales_order', {'status': 'closed'},
            {'status': 'confirmed', 'approval_status': 'pending'}) == []