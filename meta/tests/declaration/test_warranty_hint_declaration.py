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


# --- P2 PG 兼容（批 57）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
