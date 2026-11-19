# ALLOW_RAW_SQL: 构造临时 permissions 表，验证 v301 播种与幂等
# -*- coding: utf-8 -*-
"""平台级（跨租户）权限码：命名契约 + 判定 + v301 播种。"""

import sqlite3

import pytest

from meta.api.auth_api import _can_switch_tenant
from meta.core import platform_permissions as pp
from meta.migrations import v301__platform_permissions as v301

pytestmark = pytest.mark.unit


def _perm_db(tmp_path):
    path = tmp_path / 'perm.db'
    conn = sqlite3.connect(str(path))
    conn.execute(
        'CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'code VARCHAR(200) UNIQUE NOT NULL, name VARCHAR(200) NOT NULL, '
        'resource_type VARCHAR(200), action VARCHAR(200))')
    conn.commit()
    conn.close()
    return path


def test_platform_permission_naming():
    assert pp.TENANT_SWITCH.startswith(pp.PLATFORM_PERMISSION_PREFIX)
    assert pp.is_platform_permission(pp.TENANT_SWITCH)
    assert not pp.is_platform_permission('migration:plan')
    # 每个平台码都必须能拆成 resource_type='platform' + 非空 action
    for code, _name in pp.PLATFORM_PERMISSIONS:
        resource_type, action = code.split('.', 1)
        assert resource_type == 'platform'
        assert action


def test_has_platform_permission():
    assert pp.has_platform_permission(['*'], pp.TENANT_SWITCH)
    assert pp.has_platform_permission([pp.TENANT_SWITCH], pp.TENANT_SWITCH)
    assert not pp.has_platform_permission(['migration:apply'], pp.TENANT_SWITCH)
    assert not pp.has_platform_permission([], pp.TENANT_SWITCH)


def test_can_switch_tenant_uses_platform_code():
    assert _can_switch_tenant(['*']) is True
    assert _can_switch_tenant([pp.TENANT_SWITCH]) is True
    assert _can_switch_tenant(['rule_center:read']) is False
    assert _can_switch_tenant(None) is False


def test_v301_seeds_permission_idempotently(tmp_path):
    db = _perm_db(tmp_path)

    assert v301.migrate(str(db)) is True
    assert v301.migrate(str(db)) is True
    assert v301.verify(str(db)) is True

    conn = sqlite3.connect(str(db))
    row = conn.execute(
        'SELECT name, resource_type, action FROM permissions WHERE code=?',
        [pp.TENANT_SWITCH]).fetchone()
    conn.close()
    assert row is not None
    assert row[1] == 'platform' and row[2] == 'tenant.switch'


def test_v301_verify_detects_missing(tmp_path):
    assert v301.verify(str(_perm_db(tmp_path))) is False
