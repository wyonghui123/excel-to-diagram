# -*- coding: utf-8 -*-
"""规则档位读取 / 归一（U2 契约测试）。

依据: docs/specs/plan-asset-rule-model-hardening-2026-11-28.md §10 U2

覆盖:
  1. 取值域唯一真源 ``MODE_VALUES``；
  2. 合法值归一（大小写 / 空白）；
  3. 非法值 → warning + 回退（配置错误不得扩大拦截面）；
  4. None / 空串 → 静默回退（参数缺失不是配置错误）；
  5. ``allowed`` 可收窄（预算域两档）；
  6. ``read_mode`` 透传 ``dims`` 并复用归一。
"""

import logging

import pytest

pytestmark = pytest.mark.unit

from meta.core import rule_mode
from meta.core.asset_rule_params import (
    MODE_VALUES, PARAM_WMS_DG_SEGREGATION_MODE)
from meta.core.rule_mode import MODE_OFF, normalize_mode, read_mode


def test_mode_values_single_source():
    """档位取值域只此一份；服务层不得再写字面量。"""
    assert MODE_VALUES == ('off', 'warn', 'block')


def test_normalize_mode_accepts_legal_values():
    assert normalize_mode('WARN ') == 'warn'
    assert normalize_mode('block') == 'block'
    assert normalize_mode('off') == MODE_OFF


def test_normalize_mode_invalid_falls_back_with_warning(caplog):
    with caplog.at_level(logging.WARNING, logger='meta.core.rule_mode'):
        assert normalize_mode('explode', code='x_mode') == MODE_OFF
    assert '非法档位' in caplog.text
    assert 'x_mode' in caplog.text


def test_normalize_mode_blank_falls_back_silently(caplog):
    with caplog.at_level(logging.WARNING, logger='meta.core.rule_mode'):
        assert normalize_mode(None) == MODE_OFF
        assert normalize_mode('') == MODE_OFF
    assert caplog.text == ''


def test_normalize_mode_narrows_allowed():
    """``allowed`` 只可收窄：预算域取值域外一律回退。"""
    allowed = ('warn', 'block')
    assert normalize_mode('warn', allowed=allowed) == 'warn'
    assert normalize_mode('explode', allowed=allowed, fallback='warn') == 'warn'


def test_read_mode_passes_dims_and_normalizes(monkeypatch):
    seen = {}

    def fake_read_parameter(ds, code, default, dims=None):
        seen.update(ds=ds, code=code, default=default, dims=dims)
        return 'BLOCK'

    monkeypatch.setattr(rule_mode, 'read_parameter', fake_read_parameter)
    ds = object()
    code = PARAM_WMS_DG_SEGREGATION_MODE
    assert read_mode(ds, code, dims={'org_id': 3}) == 'block'
    assert seen['ds'] is ds
    assert seen['code'] == code
    assert seen['dims'] == {'org_id': 3}