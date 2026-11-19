# -*- coding: utf-8 -*-
"""控制参数租户隔离（P0-D）。

覆盖：
  · 本租户定义覆盖租户 1 模板；
  · 本租户无定义时继承租户 1 模板；
  · 同一 resolver 实例在两个 tenant_scope 下解析互不污染（缓存按租户重装）。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.tenant_context import tenant_scope
from meta.core.tenant_sql_guard import reset_tenant_column_cache
from meta.services.control_parameter_service import ControlParameterResolver
from meta.tests.inventory_test_doubles import MemDS, build_db


def _ds():
    conn = build_db()
    for table in ('control_parameter_defs', 'control_parameter_values'):
        conn.execute('ALTER TABLE %s '
                     'ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1' % table)
    conn.execute(
        'INSERT INTO control_parameter_defs '
        '(id, code, name, domain, value_type, default_value, status, tenant_id) '
        "VALUES (101, 'allow_partial_delivery', '允许部分发货', 'sales', 'bool', "
        "'true', 'active', 1)")
    conn.execute(
        'INSERT INTO control_parameter_defs '
        '(id, code, name, domain, value_type, default_value, status, tenant_id) '
        "VALUES (102, 'allow_partial_delivery', '允许部分发货', 'sales', 'bool', "
        "'false', 'active', 2)")
    conn.execute(
        'INSERT INTO control_parameter_defs '
        '(id, code, name, domain, value_type, default_value, status, tenant_id) '
        "VALUES (103, 'max_lines', '最大行数', 'sales', 'int', '50', "
        "'active', 1)")
    conn.commit()
    reset_tenant_column_cache()
    return MemDS(conn)


def test_tenant_definition_overrides_tenant_one_template():
    resolver = ControlParameterResolver(_ds())

    with tenant_scope(1):
        assert resolver.resolve('allow_partial_delivery', {}) is True

    with tenant_scope(2):
        assert resolver.resolve('allow_partial_delivery', {}) is False


def test_missing_tenant_definition_inherits_template():
    resolver = ControlParameterResolver(_ds())

    with tenant_scope(2):
        assert resolver.resolve('max_lines', {}) == 50


def test_tenant_value_overrides_tenant_one_template_value():
    """同一维度下，本租户取值必须胜过租户 1 模板取值（即使模板行 id 更小）。"""
    conn = build_db()
    for table in ('control_parameter_defs', 'control_parameter_values'):
        conn.execute('ALTER TABLE %s '
                     'ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1' % table)
    conn.execute(
        'INSERT INTO control_parameter_defs '
        '(id, code, name, domain, value_type, default_value, status, tenant_id) '
        "VALUES (103, 'max_lines', '最大行数', 'sales', 'int', '50', 'active', 1)")
    conn.execute(
        'INSERT INTO control_parameter_values '
        '(id, control_parameter_id, value, specificity_rank, status, tenant_id) '
        "VALUES (201, 103, '50', 100, 'active', 1)")
    conn.execute(
        'INSERT INTO control_parameter_values '
        '(id, control_parameter_id, value, specificity_rank, status, tenant_id) '
        "VALUES (202, 103, '80', 100, 'active', 2)")
    conn.commit()
    reset_tenant_column_cache()
    resolver = ControlParameterResolver(MemDS(conn))

    with tenant_scope(2):
        assert resolver.resolve('max_lines', {}) == 80
    with tenant_scope(1):
        assert resolver.resolve('max_lines', {}) == 50


def test_same_resolver_switches_tenant_without_pollution():
    resolver = ControlParameterResolver(_ds())

    with tenant_scope(2):
        assert resolver.resolve('allow_partial_delivery', {}) is False
    with tenant_scope(1):
        assert resolver.resolve('allow_partial_delivery', {}) is True
    with tenant_scope(2):
        assert resolver.resolve('allow_partial_delivery', {}) is False
