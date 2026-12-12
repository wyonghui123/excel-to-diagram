# -*- coding: utf-8 -*-
"""integration_route 载体加载（spec 2026-11-18 §6.5 #7 / P1-4）。

加载语义：全量替换 + 原子切换；坏文件必须保留旧版本。
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, ROOT)

from meta.core.integration_route_registry import (  # noqa: E402
    DEFAULT_ROUTE_PATH,
    IntegrationRouteConfigError,
    IntegrationRouteRegistry,
    load_integration_routes,
)

BAD_RULE_YAML = """\
version: 1
rules:
  - rule_key: INT-BAD-001
    type: trigger
    object_type: sales_order
    trigger:
      event_name: bo.status_changed
    target:
      endpoint: /api/bad
    payload:
      map:
        sales_order_id: new.id
    failure_policy:
      then: route
"""


def _write(tmp_path, text, name='routes.yaml'):
    path = tmp_path / name
    path.write_text(text, encoding='utf-8')
    return str(path)


def test_default_carrier_loads_two_rules():
    registry = IntegrationRouteRegistry()
    config = registry.load()
    assert config.version == 1
    assert config.path == DEFAULT_ROUTE_PATH
    assert [rule['rule_key'] for rule in config.rules] == [
        'INT-SO-001', 'INT-PO-001']
    assert isinstance(config.rules, tuple)
    assert registry.get() is config


def test_bad_carrier_keeps_previous_snapshot(tmp_path):
    registry = IntegrationRouteRegistry()
    good = registry.load()
    path = _write(tmp_path, BAD_RULE_YAML)
    with pytest.raises(IntegrationRouteConfigError) as excinfo:
        registry.load(path)
    assert 'INT_CONNECTION_MISSING' in [
        error.code for error in excinfo.value.errors]
    # 原子切换：失败不覆盖旧快照
    assert registry.current is good
    assert registry.get() is good


def test_malformed_shape_rejected(tmp_path):
    path = _write(tmp_path, 'version: 1\nrules: {}\n')
    with pytest.raises(IntegrationRouteConfigError) as excinfo:
        IntegrationRouteRegistry().load(path)
    assert 'rules 必须是列表' in str(excinfo.value)


def test_missing_file_rejected(tmp_path):
    with pytest.raises(IntegrationRouteConfigError):
        IntegrationRouteRegistry().load(str(tmp_path / 'missing.yaml'))


def test_module_level_load_uses_default_path():
    config = load_integration_routes()
    assert config.path == DEFAULT_ROUTE_PATH
    assert len(config.rules) == 2
