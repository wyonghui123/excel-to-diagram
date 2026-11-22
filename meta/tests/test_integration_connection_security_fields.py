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


def test_mapping_ref_fields_declared():
    """映射复用 doc_flow 链：连接只声明引用与版本，不新建映射对象。"""
    obj = registry.get('integration_connection')
    mapping_ref = _field(obj, 'mapping_ref')
    mapping_version = _field(obj, 'mapping_version')
    assert mapping_ref is not None and mapping_ref.declared_type == 'string'
    assert mapping_version is not None
    assert mapping_version.declared_type == 'string'
    # 均为可选：留空表示不校验映射版本
    assert not mapping_ref.required
    assert not mapping_version.required
