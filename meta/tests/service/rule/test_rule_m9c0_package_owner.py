# -*- coding: utf-8 -*-
"""M9c-0 rule_package owner 纯函数契约测试（无 DB/无发布事务）。"""
import pytest

from meta.core import rule_package as rp


def test_owner_constants_and_strict_mode(monkeypatch):
    assert rp.BASE_PACKAGE_PUBLISHERS == ('platform',)
    assert rp.PACKAGE_STRICT_ENV == 'RULE_PACKAGE_STRICT'
    assert rp.is_base_publisher('platform') is True
    assert rp.is_base_publisher('partner_a') is False

    monkeypatch.delenv(rp.PACKAGE_STRICT_ENV, raising=False)
    assert rp.package_strict_mode_enabled() is False
    monkeypatch.setenv(rp.PACKAGE_STRICT_ENV, '1')
    assert rp.package_strict_mode_enabled() is True
    assert rp.package_strict_mode_enabled('TRUE') is True
    assert rp.package_strict_mode_enabled('0') is False


def test_package_code_build_and_validate():
    code = rp.build_package_code('acme', 'finance', '1.2.3')
    assert code == 'acme.finance.1.2.3'
    assert rp.validate_package_code(code) == code

    with pytest.raises(ValueError, match=rp.RULE_PACKAGE_INVALID):
        rp.build_package_code('Acme', 'finance', '1.2.3')
    with pytest.raises(ValueError, match=rp.RULE_PACKAGE_INVALID):
        rp.build_package_code('acme', 'finance', '1.2')
    with pytest.raises(ValueError, match=rp.RULE_PACKAGE_INVALID):
        rp.validate_package_code('INVALID')


def test_base_publisher_whitelist():
    rp.validate_base_publisher('base', 'platform')
    rp.validate_base_publisher('partner', 'acme')
    rp.validate_base_publisher('tenant', 'tenant_self')

    with pytest.raises(ValueError, match=rp.RULE_PACKAGE_BASE_LOCKED):
        rp.validate_base_publisher('base', 'acme')
    with pytest.raises(ValueError, match=rp.RULE_PACKAGE_INVALID):
        rp.validate_base_publisher('unknown', 'platform')


def test_partner_namespace_prefix_and_validation():
    assert rp.package_namespace_prefix('acme', 'finance') == 'acme_finance_'
    valid_keys = ('acme_finance_rule_a', 'acme_finance_rule_b')
    assert rp.missing_namespace_keys(
        'partner', 'acme', 'finance', valid_keys) == ()
    rp.validate_package_namespace(
        'partner', 'acme', 'finance', valid_keys)

    assert rp.missing_namespace_keys(
        'partner', 'acme', 'finance', valid_keys + ('other_rule',)
    ) == ('other_rule',)
    with pytest.raises(ValueError, match=rp.RULE_PACKAGE_NAMESPACE_INVALID):
        rp.validate_package_namespace(
            'partner', 'acme', 'finance', valid_keys + ('other_rule',))

    assert rp.missing_namespace_keys(
        'base', 'platform', 'core', ('base_rule',)) == ()
    assert rp.missing_namespace_keys(
        'tenant', 'tenant_a', 'pkg', ('any_rule',)) == ()
    with pytest.raises(ValueError, match=rp.RULE_PACKAGE_NAMESPACE_INVALID):
        rp.package_namespace_prefix('Bad', 'finance')


def test_dependency_cycle_detection():
    dag = {
        'a': ('b', 'c'),
        'b': ('c',),
        'c': (),
        'd': ('a',),
    }
    assert rp.find_dependency_cycle(dag) is None
    rp.validate_dependency_graph(dag)

    cycle = {'a': ('b',), 'b': ('c',), 'c': ('a',)}
    assert rp.find_dependency_cycle(cycle) == ('a', 'b', 'c', 'a')
    with pytest.raises(ValueError, match=rp.RULE_PACKAGE_DEP_CYCLE):
        rp.validate_dependency_graph(cycle)

    assert rp.find_dependency_cycle({'a': ('a',)}) == ('a', 'a')
