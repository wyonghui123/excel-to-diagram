# -*- coding: utf-8 -*-
"""权限码覆盖：purchase_contract 六码（create/read/update/delete/approve/reject）

依据: docs/specs/spec-purchase-contract-object-model-2026-11-16.md §5.2
口径: 四码来自对象元数据的标准 CRUD 派生（permission_sync），
      两码（approve/reject）来自 BO Action 注册契约 + v290 权限码播种，
      三者并集必须覆盖期望清单，避免出现「有 Action 无权限码」或反向漏码。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.bo_action_registry import bo_action_registry
from meta.core.models import registry
from meta.migrations.v290__purchase_contract_approval import PERMISSIONS
from meta.services.bo_action_registrations import register_all_bo_actions
from meta.services.permission_sync_service import (
    PermissionSyncService,
    _STANDARD_CRUD_SUFFIXES,
)

OBJECT = 'purchase_contract'
EXPECTED_CODES = {'%s:%s' % (OBJECT, suffix) for suffix in (
    'create', 'read', 'update', 'delete', 'approve', 'reject')}


def _ensure_registry():
    if not registry.get_all():
        from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
        register_from_directory(get_yaml_schema_dir())


def test_expected_permission_codes_complete():
    assert EXPECTED_CODES == {
        'purchase_contract:create', 'purchase_contract:read',
        'purchase_contract:update', 'purchase_contract:delete',
        'purchase_contract:approve', 'purchase_contract:reject'}


def test_crud_codes_derived_from_object_metadata():
    _ensure_registry()
    obj = registry.get(OBJECT)
    assert obj is not None
    derived = set(PermissionSyncService(None)._derive_from_object(obj))
    assert {'%s:%s' % (OBJECT, suffix)
            for suffix in _STANDARD_CRUD_SUFFIXES} <= derived


def test_approval_codes_registered_and_seeded():
    _ensure_registry()
    saved = dict(bo_action_registry._actions)
    try:
        bo_action_registry.clear()
        register_all_bo_actions(bo_action_registry)
        action_codes = {
            bo_action_registry.get('%s.approve' % OBJECT).permission_required,
            bo_action_registry.get('%s.reject' % OBJECT).permission_required,
        }
    finally:
        bo_action_registry._actions.clear()
        bo_action_registry._actions.update(saved)

    seeded_codes = {code for code, _name, _action in PERMISSIONS}
    assert action_codes == {'purchase_contract:approve',
                            'purchase_contract:reject'}
    assert seeded_codes == action_codes
    assert (set(PermissionSyncService(None)._derive_from_object(
                registry.get(OBJECT))) | action_codes) >= EXPECTED_CODES
