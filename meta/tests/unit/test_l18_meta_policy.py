# -*- coding: utf-8 -*-
"""L18 18.8/18.9 策略守卫：对象继承仅 aspects；规则型对象菜单暴露由显式 UI 元数据决定。"""
import pytest

pytestmark = pytest.mark.unit

from meta import get_meta_object, registry
from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
from meta.services.menu_auto_generator import MenuAutoGenerator, menu_eligibility
from meta.tools import schema_lint


def _load_registry():
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())


def test_extends_inherits_declaration_forbidden():
    bad = {'id': 'foo', 'extends': 'bar'}
    issues = schema_lint._lint_extends_inherits(bad)
    assert [item['rule'] for item in issues] == ['LINT-10']

    bad2 = {'id': 'foo', 'inherits': 'bar'}
    assert [item['rule'] for item in schema_lint._lint_extends_inherits(bad2)] == ['LINT-10']

    schemas = list(schema_lint._iter_schemas())
    assert all(
        item['rule'] != 'LINT-10'
        for schema in schemas
        for item in schema_lint._lint_extends_inherits(schema)
    )


def test_rule_object_menu_exposure_is_metadata_driven():
    """菜单暴露不按命名/概念推断：仅由 ui_view_config(skip/list.columns) + menu_eligibility 决定。"""
    _load_registry()
    auto_codes = {m.get('menu_code') for m in MenuAutoGenerator().generate_all()}
    for obj_id in ('permission_rule', 'rate_type', 'allocation_rule'):
        obj = get_meta_object(obj_id)
        assert obj is not None
        cfg = obj.ui_view_config
        should_auto = bool(
            cfg
            and not getattr(cfg, 'skip_auto_menu', False)
            and menu_eligibility(obj)
            and cfg.list
            and cfg.list.columns
        )
        assert (f'{obj_id}-list' in auto_codes) == should_auto
    # permission_rule 无独立列表配置（权限集内管理），不得凭命名自动生成菜单
    assert 'permission_rule-list' not in auto_codes


def test_ddl_authority_uses_guarded_sync_only(tmp_path):
    """18.6：启动 DDL 权威只允许走 guarded_sync_schema（声明哈希守卫），不允许裸 sync。"""
    import inspect
    from pathlib import Path
    from meta.api import manage_api
    from meta.core.datasource import get_data_source
    from meta.core.schema_sync_guard import guarded_sync_schema

    _load_registry()
    source = Path(manage_api.__file__).read_text(encoding='utf-8')
    assert 'guarded_sync_schema(' in source
    assert 'sync_schema_from_meta(' not in source

    obj = get_meta_object('item')
    assert obj is not None
    ds = get_data_source('sqlite', database=str(tmp_path / 'guard.db'))
    first = guarded_sync_schema(ds, [obj])
    assert first is not None
    second = guarded_sync_schema(ds, [obj])
    assert second == []


# --- P2 PG 兼容（批 63）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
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
