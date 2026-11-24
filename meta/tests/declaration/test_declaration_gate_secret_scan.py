# -*- coding: utf-8 -*-
"""[P1-4 2026-11-22] 声明闸门：明文密钥扫描。

只守一件事：YAML 里不允许出现明文密钥，必须用 *_ref 引用（env:/vault:/kms:）。
"""
import pytest

from meta.tools.declaration_gate import scan_plaintext_secrets

pytestmark = pytest.mark.unit


def test_plaintext_secret_flagged():
    issues = scan_plaintext_secrets(
        {'connection': {'api_key': 'sk_live_0123456789abcdef'}})
    assert len(issues) == 1
    assert issues[0][1] == 'connection.api_key'
    assert '明文密钥' in issues[0][2]


def test_ref_style_allowed():
    assert scan_plaintext_secrets({'secret_ref': 'env:INTEGRATION_SECRET_X'}) == []
    for value in ('env:INTEGRATION_SECRET_X', '${SECRET_X}',
                  'vault:secret/data/x', 'kms:alias/x'):
        assert scan_plaintext_secrets({'secret': value}) == []


def test_short_value_ignored():
    assert scan_plaintext_secrets({'password': 'short'}) == []


def test_nested_list_scanned():
    data = {'channels': [{'name': 'a', 'token': 'abcdefghijklmnopqrst'}]}
    issues = scan_plaintext_secrets(data)
    assert len(issues) == 1
    assert issues[0][1] == 'channels[0].token'


def test_non_secret_key_ignored():
    assert scan_plaintext_secrets({'description': 'x' * 40}) == []
