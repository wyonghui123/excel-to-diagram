# -*- coding: utf-8 -*-
"""批次 C：客户寄售消耗 BO Action 注册断言（只读 registry.list_ids）。"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.bo_action_registry import BoActionRegistry
from meta.core.app_builder import ApplicationBuilder
from meta.services.customer_consignment_actions import (
    ACTION_CONFIRM,
    ACTION_CREATE,
    ACTION_GENERATE_INVOICE,
    ACTION_REVERSE,
    generate_invoice_handler,
    register_customer_consignment_actions,
)


def _registry():
    registry = BoActionRegistry()
    register_customer_consignment_actions(registry)
    return registry


def test_create_confirm_reverse_registered():
    ids = _registry().list_ids()
    assert ACTION_CREATE in ids
    assert ACTION_CONFIRM in ids
    assert ACTION_REVERSE in ids
    assert ACTION_GENERATE_INVOICE in ids


def test_actions_bound_to_consumption_object_and_permissions():
    registry = _registry()
    for action_id in (ACTION_CREATE, ACTION_CONFIRM, ACTION_REVERSE):
        meta = registry.get(action_id)
        assert meta.object_type == 'customer_consignment_consumption'
        assert meta.permission_required.startswith(
            'customer_consignment_consumption:')
        assert meta.idempotent is True


def test_generate_invoice_action_contract():
    meta = _registry().get(ACTION_GENERATE_INVOICE)
    assert meta.object_type == 'customer_consignment_consumption'
    assert meta.permission_required == 'customer_invoice:create'
    assert meta.idempotent is False


def test_generate_invoice_handler_delegates(monkeypatch):
    calls = {}

    class _Stub:
        def create_from_consumption(self, payload):
            calls.update(payload)
            return {'invoice_no': 'SI-001', 'status': 'draft'}

    monkeypatch.setattr(
        'meta.services.customer_consignment_actions._invoice_service',
        lambda: _Stub())
    result = generate_invoice_handler({'id': 77, 'lines': [{'line_id': 1}]})
    assert result['success'] is True
    assert result['data']['invoice_no'] == 'SI-001'
    assert calls['consumption_id'] == 77
    assert calls['lines'] == [{'line_id': 1}]
    assert 'id' not in calls


def test_generate_invoice_handler_requires_id():
    result = generate_invoice_handler({})
    assert result['success'] is False
    assert result['code'] == 'INVALID_ARGUMENT'


def test_generate_invoice_handler_passes_invoice_rule(monkeypatch):
    from meta.services.customer_invoice_service import CustomerInvoiceError

    class _Stub:
        def create_from_consumption(self, payload):
            raise CustomerInvoiceError('不可开票', rule='INVOICE_SOURCE_NOT_BILLABLE')

    monkeypatch.setattr(
        'meta.services.customer_consignment_actions._invoice_service',
        lambda: _Stub())
    result = generate_invoice_handler({'consumption_id': 77})
    assert result['success'] is False
    assert result['code'] == 'INVOICE_SOURCE_NOT_BILLABLE'


def test_app_builder_with_bo_actions_registers_consignment_actions():
    ApplicationBuilder().with_bo_actions()
    ids = BoActionRegistry().list_ids()
    assert ACTION_CONFIRM in ids
    assert ACTION_REVERSE in ids
    assert ACTION_GENERATE_INVOICE in ids
