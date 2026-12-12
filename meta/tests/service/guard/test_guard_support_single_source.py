# -*- coding: utf-8 -*-
"""守卫公共辅助的唯一实现约束 [GUARD-P1 2026-11-22]

背景：各守卫过去各自实现 `_blank / _is_blank / _status / _dec / _to_decimal`，
同名不同义（严格空 vs 宽松空），迁移时只能按原语义逐个替换。

本文件守两件事：
  1. `meta.core.guard_support` 的两种空值语义必须保持区分（防止被合并成一种）；
  2. 服务层重复定义的辅助函数数量**只减不增**（棘轮）。
"""
import re
from pathlib import Path

import pytest

from meta.core.guard_support import as_decimal, as_status, is_blank, is_empty

pytestmark = pytest.mark.unit

SERVICES_DIR = Path(__file__).resolve().parents[3] / 'services'

#: 迁移后实测基线（2026-11-22 建立，2026-12-11 收敛后下调）；只允许减少
_FROZEN = {
    'def _blank': 0,
    'def _is_blank': 0,
    'def _status': 2,
    'def _dec': 14,
    'def _to_decimal': 9,
}


class TestHelperSemantics:

    def test_is_empty_is_strict(self):
        assert is_empty(None)
        assert is_empty('')
        assert not is_empty(' ')

    def test_is_blank_includes_whitespace(self):
        assert is_blank(None)
        assert is_blank('')
        assert is_blank('   ')
        assert not is_blank('x')

    def test_as_status_normalizes(self):
        assert as_status(' Confirmed ') == 'confirmed'
        assert as_status(None) == ''

    def test_as_decimal_parses_and_defaults(self):
        from decimal import Decimal

        assert as_decimal('1.5') == Decimal('1.5')
        assert as_decimal(None) == Decimal('0')
        assert as_decimal('', default=Decimal('7')) == Decimal('7')
        with pytest.raises(ValueError):
            as_decimal('abc')


class TestDuplicationRatchet:

    @pytest.mark.parametrize('pattern', sorted(_FROZEN))
    def test_duplicate_helper_count_never_grows(self, pattern):
        count = 0
        for path in SERVICES_DIR.glob('*.py'):
            text = path.read_text(encoding='utf-8', errors='ignore')
            count += len(re.findall(r'^\s*' + re.escape(pattern) + r'\(', text,
                                    flags=re.MULTILINE))
        assert count <= _FROZEN[pattern], (
            f'{pattern} 重复定义 {count} 处，超过基线 {_FROZEN[pattern]}；'
            '新守卫请改用 meta.core.guard_support')
