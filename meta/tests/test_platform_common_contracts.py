# -*- coding: utf-8 -*-
"""M1-02 / M1-03 / M1-04 平台通用件契约单测。

覆盖：
  1. 事件名词表：格式校验 + 保留事件登记（§6.5.3）
  2. 关联角色词表：存量业务值不可删 + 平台通用值 + 历史值归一（§6.5.4）
  3. 附件目标声明式白名单：BO YAML `attachment.enabled` 解析（§6.5.5）
"""

import pytest

pytestmark = pytest.mark.unit

from meta.core.event_names import (
    ALL_EVENTS,
    BO_STATUS_CHANGED,
    EventNameError,
    is_known_event,
    validate_event_name,
)
from meta.core.link_roles import (
    BUSINESS_ROLES,
    DEFAULT_ROLE,
    FALLBACK_ROLE,
    GENERIC_ROLES,
    LINK_ROLES,
    LinkRoleError,
    normalize_link_role,
    validate_link_role,
)


# ─────────────────────────────────────────────── M1-02 事件词表

def test_event_name_accepts_snake_and_dotted():
    assert validate_event_name('outbound_completed') == 'outbound_completed'
    assert validate_event_name('bo.status_changed') == 'bo.status_changed'


@pytest.mark.parametrize('bad', ['', None, 'Bad Name', 'Upper', 'a' * 65,
                                 'with-dash', '1leading'])
def test_event_name_rejects_malformed(bad):
    with pytest.raises(EventNameError):
        validate_event_name(bad)


def test_reserved_event_registered():
    assert BO_STATUS_CHANGED == 'bo.status_changed'
    assert is_known_event(BO_STATUS_CHANGED)
    assert BO_STATUS_CHANGED in ALL_EVENTS


# ─────────────────────────────────────────────── M1-03 关联角色词表

def test_business_roles_preserved():
    # 存量 6 值不可删：历史行 + attachment_link.yaml UI 选项依赖
    for role in ('primary', 'supporting', 'signed', 'invoice_image',
                 'contract', 'other'):
        assert role in BUSINESS_ROLES
        assert role in LINK_ROLES


def test_generic_roles_available():
    for role in ('attachment', 'reference', 'evidence', 'generated',
                 'related'):
        assert role in GENERIC_ROLES
    assert DEFAULT_ROLE in LINK_ROLES
    assert FALLBACK_ROLE in LINK_ROLES


def test_validate_link_role():
    assert validate_link_role('primary') == 'primary'
    assert validate_link_role('generated') == 'generated'
    with pytest.raises(LinkRoleError):
        validate_link_role('unknown_role')
    with pytest.raises(LinkRoleError):
        validate_link_role('')


def test_normalize_link_role_falls_back():
    assert normalize_link_role('primary') == 'primary'
    assert normalize_link_role('legacy_unknown') == FALLBACK_ROLE
    assert normalize_link_role(None) == FALLBACK_ROLE


# ─────────────────────────────────────────────── M1-04 附件目标白名单

def _load(schema_name):
    from meta.core.yaml_loader import (
        get_yaml_schema_dir,
        load_yaml_file,
        parse_aspects_yaml,
        parse_shared_properties,
    )
    import os

    schema_dir = get_yaml_schema_dir()
    return load_yaml_file(
        os.path.join(schema_dir, schema_name),
        parse_shared_properties(schema_dir),
        parse_aspects_yaml(schema_dir),
    )


@pytest.mark.parametrize('schema,max_mb', [
    ('purchase_order.yaml', 20),
    ('transfer_order.yaml', 20),
    ('work_order.yaml', 20),
    ('print_run.yaml', 50),  # D-PC-06 打印归档
])
def test_attachment_declared(schema, max_mb):
    obj = _load(schema)
    assert obj is not None, schema
    assert obj.attachment_enabled is True
    assert obj.attachment_max_size_mb == max_mb


def test_attachment_undeclared_defaults_false():
    obj = _load('user.yaml')
    assert obj is not None
    assert obj.attachment_enabled is False
    assert obj.attachment_max_size_mb is None
    assert obj.attachment_allowed_mime == []
