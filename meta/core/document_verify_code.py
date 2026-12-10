# -*- coding: utf-8 -*-
"""核验码（通用 L0）：Crockford Base32，16 位。

口径（spec §6.1）:
- 字母表 ``0123456789ABCDEFGHJKMNPQRSTVWXYZ``（32 字符，排除 I/L/O/U）；
- 16 位 → 80 bit，``secrets.choice`` 生成；
- ``normalize`` 去空白/连字符、转大写，并把易混字符 I/L→1、O→0；
- 纯函数，不含任何领域语义，可被任意域复用。
"""

from __future__ import annotations

import re
import secrets
from typing import Optional

CODE_LENGTH = 16
ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'
_ALPHABET_SET = frozenset(ALPHABET)

_CONFUSABLE = str.maketrans({'I': '1', 'L': '1', 'O': '0'})
_SEPARATORS = re.compile(r'[\s\-_]')


def new_code(length: int = CODE_LENGTH) -> str:
    """生成核验码（默认 16 位）。"""
    size = max(1, int(length))
    return ''.join(secrets.choice(ALPHABET) for _ in range(size))


def normalize(code: Optional[str]) -> str:
    """归一化用户输入：去分隔符、转大写、易混字符映射（长度不变）。"""
    if not code:
        return ''
    text = _SEPARATORS.sub('', str(code)).upper()
    return text.translate(_CONFUSABLE)


def is_valid(code: Optional[str]) -> bool:
    """是否为合法核验码（归一化后 16 位且全部在字母表内）。"""
    text = normalize(code)
    return len(text) == CODE_LENGTH and all(char in _ALPHABET_SET for char in text)


__all__ = ['ALPHABET', 'CODE_LENGTH', 'new_code', 'normalize', 'is_valid']