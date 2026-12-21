# -*- coding: utf-8 -*-
"""L23 D 23.14：flag 消费方静态守卫测试。"""
from __future__ import annotations

from pathlib import Path

import pytest

from meta.tools import flag_consumer_guard as guard

pytestmark = pytest.mark.unit


def test_repository_has_no_legacy_flag_consumers():
    root = Path(__file__).resolve().parents[3]
    result = guard.scan(str(root))
    assert result['ok'] is True, result['violations']


def test_guard_detects_legacy_calls(tmp_path):
    target = tmp_path / 'meta' / 'services'
    target.mkdir(parents=True)
    (target / 'demo.py').write_text(
        "x = ReleaseFlagService().effective('ENABLE_FLEET_ROLLOUT')\n"
        "y = feature_flags.resolve_release_flag('ENABLE_FLEET_ROLLOUT')\n"
        "z = is_enabled('ENABLE_FLEET_ROLLOUT')\n",
        encoding='utf-8')
    result = guard.scan(str(tmp_path))
    kinds = sorted(item['kind'] for item in result['violations'])
    assert result['ok'] is False
    assert kinds == [
        'LEGACY_EFFECTIVE', 'LEGACY_RESOLVE', 'RELEASE_FLAG_VIA_IS_ENABLED']
