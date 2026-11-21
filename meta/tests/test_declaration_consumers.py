# -*- coding: utf-8 -*-
"""[C1 2026-11-21] 每个白名单声明键都必须有消费者（或显式登记为待落地）。"""
import pytest

pytestmark = pytest.mark.unit

from meta.core.declaration_consumers import PLANNED, unconsumed_keys


def test_only_planned_keys_lack_consumers():
    assert set(unconsumed_keys()) == set(PLANNED)


def test_planned_keys_carry_reason():
    reasons = unconsumed_keys()
    for path, reason in reasons.items():
        assert reason, '{0} 缺少原因说明'.format(path)
