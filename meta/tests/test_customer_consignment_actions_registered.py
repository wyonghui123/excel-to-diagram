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
    ACTION_REVERSE,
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


def test_actions_bound_to_consumption_object_and_permissions():
    registry = _registry()
    for action_id in (ACTION_CREATE, ACTION_CONFIRM, ACTION_REVERSE):
        meta = registry.get(action_id)
        assert meta.object_type == 'customer_consignment_consumption'
        assert meta.permission_required.startswith(
            'customer_consignment_consumption:')
        assert meta.idempotent is True


def test_app_builder_with_bo_actions_registers_consignment_actions():
    ApplicationBuilder().with_bo_actions()
    ids = BoActionRegistry().list_ids()
    assert ACTION_CONFIRM in ids
    assert ACTION_REVERSE in ids
