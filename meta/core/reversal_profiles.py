# -*- coding: utf-8 -*-
"""单据冲销档位词表与兼容 facade（[DTBO-05 2026-12-24] 档位数据已迁入 schema）。

唯一真源 = 各 BO YAML 声明（``doc_effect.reversal`` 的档位字段，或
``doc_effect.reversal_profile``）。本模块仅保留：

- 档位枚举词表（``MODE_*`` / ``VALID_MODES`` / ``VALID_COMMITMENTS`` 及别名）；
- 兼容 facade：``get_profile`` / ``validate_profiles`` / 惰性
  ``REVERSAL_PROFILES``（经 ``reversal_contract`` 读取 schema 声明）。

禁止在本模块再定义档位字典字面量（DTBO-05 门禁会阻断）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from meta.core import reversal_contract

MODE_RED_REVERSE = reversal_contract.MODE_RED_REVERSE
MODE_RED_INK = reversal_contract.MODE_RED_INK
MODE_COUNTER = reversal_contract.MODE_COUNTER

VALID_MODES = reversal_contract.VALID_MODES
VALID_COMMITMENTS = reversal_contract.VALID_COMMITMENTS

#: 规格命名别名（REVERSAL_MODES 等）
REVERSAL_MODES = VALID_MODES
REVERSAL_COMMITMENTS = VALID_COMMITMENTS


def __getattr__(name: str) -> Any:
    """惰性导出 ``REVERSAL_PROFILES``：schema 声明视图（兼容旧导入名）。"""
    if name == 'REVERSAL_PROFILES':
        return reversal_contract.get_all_profiles()
    raise AttributeError(
        'module {0!r} has no attribute {1!r}'.format(__name__, name))


def get_profile(document_type: str) -> Dict[str, Any]:
    """返回单据的冲销档位；未声明即 KeyError（不做隐式兜底）。"""
    profile = reversal_contract.get_profile(document_type)
    if profile is None:
        raise KeyError(
            '未声明冲销档位的单据类型: {0}'.format(document_type))
    return profile


def validate_profiles(profiles: Optional[Mapping[str, Any]] = None) -> List[str]:
    """自检档位表结构；返回问题描述列表（空列表 = 通过）。"""
    return reversal_contract.validate_all_profiles(profiles)
