# -*- coding: utf-8 -*-
"""[P4-3 R3-4] 声明读取单一入口（L0：纯读取逻辑，不碰数据库）。"""
import pytest

pytestmark = pytest.mark.unit

from meta.core import declaration_loader as dl


def test_yaml_fallback_when_unregistered(monkeypatch):
    class _EmptyRegistry:
        def get(self, object_type):
            return None

    monkeypatch.setattr('meta.core.models.registry', _EmptyRegistry())
    data = dl.load_declaration('purchase_order')
    assert isinstance(data, dict)
    assert 'fields' in data


def test_unknown_object_returns_none(monkeypatch):
    class _EmptyRegistry:
        def get(self, object_type):
            return None

    monkeypatch.setattr('meta.core.models.registry', _EmptyRegistry())
    assert dl.load_declaration('__not_an_object__') is None


def test_registry_snapshot_preferred(monkeypatch):
    snapshot = {'id': 'demo', 'fields': []}

    class _MetaObject:
        raw_declaration = snapshot

    class _Registry:
        def get(self, object_type):
            return _MetaObject()

    monkeypatch.setattr('meta.core.models.registry', _Registry())
    assert dl.load_declaration('demo') is snapshot
