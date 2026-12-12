# -*- coding: utf-8 -*-
"""[TP-22 2026-11-21] 菜单资格策略。

覆盖：
  · 行对象（父单据的 document.line_object）不生成独立菜单；
  · 有 list 列的表头可生成；无 list 列沿用既有「不生成」条件；
  · ui_view_config.skip_auto_menu 声明真正生效且优先级最高；
  · generate_all 连续执行两次菜单集合不变。
"""
import pytest

pytestmark = pytest.mark.unit

from meta.core.models import MetaObject, registry
from meta.core.yaml_loader import load_yaml_file
from meta.services.menu_auto_generator import MenuAutoGenerator, menu_eligibility

SCHEMA_DIR = 'meta/schemas'


@pytest.fixture(scope='module')
def order_header():
    obj = load_yaml_file('{0}/sales_order.yaml'.format(SCHEMA_DIR))
    assert obj is not None
    return obj


@pytest.fixture(scope='module')
def order_line():
    obj = load_yaml_file('{0}/sales_order_line.yaml'.format(SCHEMA_DIR))
    assert obj is not None
    return obj


@pytest.fixture(scope='module')
def invoice_header():
    obj = load_yaml_file('{0}/customer_invoice.yaml'.format(SCHEMA_DIR))
    assert obj is not None
    return obj


def _codes(menus):
    return [menu.get('menu_code') for menu in menus]


def test_line_object_is_not_eligible(order_header, order_line, monkeypatch):
    monkeypatch.setattr(
        registry, 'get',
        lambda obj_id: order_header if obj_id == order_header.id else None)
    assert menu_eligibility(order_line) is False


def test_header_with_list_is_eligible(order_header):
    assert menu_eligibility(order_header) is True


def test_header_without_list_keeps_existing_condition(monkeypatch):
    obj = MetaObject(id='demo_header', name='示例表头', table_name='demo_header')
    monkeypatch.setattr(registry, 'get_all', lambda: {'demo_header': obj})

    assert menu_eligibility(obj) is True
    assert MenuAutoGenerator().generate_all() == []


def test_skip_auto_menu_is_parsed_and_has_priority(order_header, monkeypatch):
    assert order_header.ui_view_config.skip_auto_menu is True
    monkeypatch.setattr(registry, 'get_all', lambda: {'sales_order': order_header})
    assert MenuAutoGenerator().generate_all() == []


def test_generate_all_is_stable_across_two_runs(invoice_header, monkeypatch):
    monkeypatch.setattr(
        registry, 'get_all', lambda: {'customer_invoice': invoice_header})
    generator = MenuAutoGenerator()

    first = _codes(generator.generate_all())
    second = _codes(generator.generate_all())
    assert first
    assert first == second
