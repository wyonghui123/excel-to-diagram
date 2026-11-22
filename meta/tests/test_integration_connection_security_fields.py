# -*- coding: utf-8 -*-
"""[P1-4 2026-11-22] 集成连接：签名窗口与凭据轮换字段声明。

只守声明层：字段存在、类型与缺省值正确。签名窗口的实际校验在入站处理中，
不在此处重复实现。
"""
import pytest

from meta.core.models import registry

pytestmark = pytest.mark.unit


def _field(obj, field_id):
    for field in obj.fields:
        if field.id == field_id:
            return field
    return None


def test_security_fields_declared():
    obj = registry.get('integration_connection')
    assert obj is not None

    tolerance = _field(obj, 'signature_tolerance_seconds')
    assert tolerance is not None
    assert tolerance.declared_type == 'integer'
    assert tolerance.default == 300

    rotation = _field(obj, 'credential_rotation_days')
    assert rotation is not None
    assert rotation.declared_type == 'integer'
    assert rotation.default == 90
