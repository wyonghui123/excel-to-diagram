# -*- coding: utf-8 -*-
"""规则参数真源治理测试（spec 2026-11-28 S3）。

覆盖:
  - PARAM_* 常量与 PARAMETERS 一一对应，无重复、无遗漏
  - typed_default 按 value_type 返回正确类型
  - 未知参数码 / 未知类型 fail fast
"""

import pytest

from meta.core import asset_rule_params as mod


def _param_constants():
    return {name: value for name, value in vars(mod).items()
            if name.startswith('PARAM_') and isinstance(value, str)}


def test_each_param_constant_registered_once():
    registered = [item[0] for item in mod.PARAMETERS]
    assert len(registered) == len(set(registered))
    missing = sorted(set(_param_constants().values()) - set(registered))
    assert not missing, '常量未登记到 PARAMETERS: %s' % missing


def test_typed_default_matches_value_type():
    for code, _name, _domain, value_type, default_value, _desc in mod.PARAMETERS:
        typed = mod.typed_default(code)
        if value_type == 'int':
            assert typed == int(default_value), code
        elif value_type == 'decimal':
            assert typed == pytest.approx(float(default_value)), code
        elif value_type == 'bool':
            assert isinstance(typed, bool), code
        elif value_type == 'string':
            assert typed == str(default_value).strip(), code
        else:
            pytest.fail('未知 value_type %r: %s' % (value_type, code))


def test_typed_default_rejects_unknown_code():
    with pytest.raises(KeyError):
        mod.typed_default('asset.not_registered')


def test_typed_default_rejects_unknown_value_type(monkeypatch):
    monkeypatch.setattr(
        mod, 'PARAMETERS',
        (('asset.fake', '假参数', 'platform', 'money', '1', ''),))
    with pytest.raises(ValueError):
        mod.typed_default('asset.fake')
