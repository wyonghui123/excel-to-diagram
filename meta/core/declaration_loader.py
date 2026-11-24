# -*- coding: utf-8 -*-
"""BO 声明读取单一入口（P4-3 R3-4）。

registry 已加载时返回加载期声明快照（``MetaObject.raw_declaration``）；
未加载（脚本 / 单测直调）时读取 ``meta/schemas/{object_type}.yaml``。
调用方只取自己需要的键，不再各写「registry → YAML」两条分支。

缓存策略：只缓存 YAML 直读结果；registry 路径不缓存（registry 自身即缓存）。
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional

from meta.core import yaml_compat as yaml

logger = logging.getLogger(__name__)

_SCHEMA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'schemas')

_yaml_cache: Dict[str, Optional[Dict[str, Any]]] = {}


def _read_yaml(object_type: str) -> Optional[Dict[str, Any]]:
    if object_type in _yaml_cache:
        return _yaml_cache[object_type]
    path = os.path.join(_SCHEMA_DIR, '%s.yaml' % object_type)
    data: Optional[Dict[str, Any]] = None
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                loaded = yaml.safe_load(handle)
            data = loaded if isinstance(loaded, dict) else None
        except Exception as exc:  # noqa: BLE001 - 读取失败按未声明处理
            logger.warning('[declaration_loader] 读取 %s 失败: %s', path, exc)
    _yaml_cache[object_type] = data
    return data


def load_declaration(object_type: str) -> Optional[Dict[str, Any]]:
    """返回 BO 声明字典（registry 优先）；对象未注册且无 schema 时 None。"""
    from meta.core.models import registry

    meta_object = registry.get(object_type)
    if meta_object is not None:
        raw = getattr(meta_object, 'raw_declaration', None)
        if isinstance(raw, dict) and raw:
            return raw
    return _read_yaml(object_type)


def clear_cache() -> None:
    """清空 YAML 直读缓存（测试 / 热加载用）。"""
    _yaml_cache.clear()
