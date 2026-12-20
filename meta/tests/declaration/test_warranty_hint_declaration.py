# -*- coding: utf-8 -*-
"""P2-16 在保提示 YAML 声明测试（UT-19）。"""

from dataclasses import asdict

from meta.core.models import registry
from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory

TARGETS = ('equipment', 'case', 'work_order')


def _ensure_registry():
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())


def test_ut19_target_bo_declares_warranty_hint_and_serializes():
    _ensure_registry()
    for object_id in TARGETS:
        obj = registry.get(object_id)
        assert obj is not None, object_id
        detail = obj.ui_view_config.detail
        hint = detail.warranty_hint
        assert hint.get('enabled') is True, object_id
        assert hint.get('label') == '在保信息', object_id
        assert hint.get('icon') == 'info', object_id
        payload = asdict(obj.ui_view_config)['detail']['warranty_hint']
        assert payload == hint
        assert payload.get('enabled') is True


def test_ut19_non_target_bo_not_enabled():
    _ensure_registry()
    for object_id in registry.list_objects():
        if object_id in TARGETS:
            continue
        obj = registry.get(object_id)
        hint = obj.ui_view_config.detail.warranty_hint
        assert hint.get('enabled') is not True, object_id
