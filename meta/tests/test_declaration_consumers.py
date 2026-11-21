# -*- coding: utf-8 -*-
"""[C1 2026-11-21] 每个白名单声明键都必须有消费者（或显式登记为待落地）。"""
import pytest

pytestmark = pytest.mark.unit

from meta.core.declaration_consumers import (
    PLANNED,
    consumers_for,
    unconsumed_keys,
)


def test_only_planned_keys_lack_consumers():
    assert set(unconsumed_keys()) == set(PLANNED)


def test_planned_keys_carry_reason():
    reasons = unconsumed_keys()
    for path, reason in reasons.items():
        assert reason, '{0} 缺少原因说明'.format(path)


# [TP-21 2026-11-21] document 子键必须是「真实调用点」，不能只靠解析兜底

DOCUMENT_RUNTIME_KEYS = (
    'number_field', 'business_date_field', 'state_field', 'document_type_field',
)


def test_document_subkeys_have_runtime_consumers():
    for key in DOCUMENT_RUNTIME_KEYS:
        names = consumers_for('document', key)
        assert names, 'document.{0} 缺少显式消费者'.format(key)
        joined = ' '.join(names)
        assert 'parse_document_profile' not in joined
        assert 'parse_meta_object' not in joined
