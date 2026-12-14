# -*- coding: utf-8 -*-
"""descendant_path EXISTS 子查询构建器（SPR-06）契约测试。

该模块此前 0% 覆盖：只被 ``persistence_interceptor`` 的层级过滤分支延迟导入。
层级过滤写错会静默返回空集，因此这里断言 SQL 形状而不是"能不能跑"。
"""
import pytest

from meta.core import _descendant_subquery as mod

pytestmark = pytest.mark.unit


def test_registered_object_types_have_path():
    # domain / sub_domain 有真实 JOIN 链；service_module 注册为空链（顶层即起点）
    assert mod.get_descendant_path('domain')
    assert mod.get_descendant_path('sub_domain')
    assert mod.get_descendant_path('service_module') == []


def test_unregistered_object_type_returns_none():
    assert mod.get_descendant_path('no_such_object') is None
    assert mod.build_descendant_exists_sql('no_such_object') is None


def test_build_sql_follows_registered_path():
    path = mod.get_descendant_path('domain')
    sql = mod.build_descendant_exists_sql('domain', target_alias='d')

    assert sql is not None
    assert sql.startswith('EXISTS (SELECT 1 FROM business_objects bo')
    for right_table, left_fk in path:
        assert f'JOIN {right_table} ' in sql
        assert f'.{left_fk} = ' in sql
    # 顶层别名必须出现在末步过滤上，否则退化成「对每行都成立」
    assert '= d.id' in sql
    assert 'r.source_bo_id = bo.id OR r.target_bo_id = bo.id' in sql


def test_target_alias_defaults_to_top_table():
    sql_default = mod.build_descendant_exists_sql('domain')
    sql_explicit = mod.build_descendant_exists_sql('domain', target_alias='wrapped')

    assert sql_default is not None and sql_explicit is not None
    assert '= domains.id' in sql_default
    assert '= wrapped.id' in sql_explicit


def test_register_custom_path_is_used_by_builder(monkeypatch):
    # 给自定义类型补上顶层表声明，才能走到「有完整路径」的构建分支
    monkeypatch.setitem(mod._TABLE_MAP, 'ghost_type', 'ghost_table')
    monkeypatch.setitem(mod._FK_OF_TABLE, 'sub_domains', 'ghost_type_id')
    mod.register_descendant_path('ghost_type', [('sub_domains', 'sub_domain_id')])

    try:
        sql = mod.build_descendant_exists_sql('ghost_type')
        assert sql is not None
        assert 'JOIN sub_domains sd ON bo.sub_domain_id = sd.id' in sql
        assert 'sd.ghost_type_id = ghost_table.id' in sql
    finally:
        mod._DESCENDANT_PATH_REGISTRY.pop('ghost_type', None)


def test_custom_path_without_table_map_returns_none():
    """顶层对象未在 hierarchies.yaml 声明时跳过匹配（返回 None 而非拼错表名）。"""
    mod.register_descendant_path('unmapped_type', [('sub_domains', 'sub_domain_id')])
    try:
        assert mod.build_descendant_exists_sql('unmapped_type') is None
    finally:
        mod._DESCENDANT_PATH_REGISTRY.pop('unmapped_type', None)


def test_missing_parent_fk_returns_none(monkeypatch):
    """末步表未在层级链里声明父外键时返回 None（避免生成 sd.<None>.id）。"""
    monkeypatch.setitem(mod._TABLE_MAP, 'ghost_type', 'ghost_table')
    mod.register_descendant_path('ghost_type', [('mystery_table', 'foo_id')])
    try:
        assert mod.build_descendant_exists_sql('ghost_type') is None
    finally:
        mod._DESCENDANT_PATH_REGISTRY.pop('ghost_type', None)


def test_alias_falls_back_to_first_two_chars():
    assert mod._alias_of('business_objects') == 'bo'
    assert mod._alias_of('mystery_table') == 'my'
