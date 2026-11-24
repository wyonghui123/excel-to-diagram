# -*- coding: utf-8 -*-
"""[G-D 2026-11-24] 字段冻结策略读取。

声明唯一真源 = 对象 YAML 的 `guards:` 中 `name: state_field_immutability` 条目；
框架守卫（`guard_registry.state_field_immutability`）与领域 guard 服务共用同一份参数，
避免「常量写在代码、声明又写一遍」的双源。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Dict

import yaml

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'
GUARD_NAME = 'state_field_immutability'


@lru_cache(maxsize=None)
def field_policy(object_id: str) -> Dict[str, Any]:
    """返回该对象 `state_field_immutability` 的 params；未声明返回空字典。"""
    path = SCHEMA_DIR / '{0}.yaml'.format(object_id)
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    for item in raw.get('guards') or ():
        if isinstance(item, dict) and item.get('name') == GUARD_NAME:
            return dict(item.get('params') or {})
    return {}


__all__ = ['field_policy', 'GUARD_NAME']
