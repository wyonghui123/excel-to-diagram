# -*- coding: utf-8 -*-
"""[P4-2 2026-11-23] transitions.effects 声明加载器（spec-bo-generalization-p4 §5 G4）。

唯一来源：``meta/config/effects.yaml``。加载后提供三件事：

  · ``load_effects()``        —— 全部 effect 定义（name → EffectDef）
  · ``declared_names()``      —— 合法取值域（transitions 声明期校验）
  · ``is_enforced(name)``     —— 声明为 enforced 却缺执行器时，执行期拒绝

禁止在 Python 里写死 effect 名称：新增 effect 只改 YAML。
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Dict, Optional

import yaml

#: 配置目录（与 meta/schemas 同级推导，避免依赖重模块导入）
CONFIG_PATH = Path(__file__).resolve().parents[1] / 'config' / 'effects.yaml'


class EffectDeclarationError(ValueError):
    """effects 配置非法（缺列 / 重复 / 取值非法）。"""


@dataclass(frozen=True)
class EffectDef:
    """一条 effect 声明。"""

    name: str
    implemented: bool = False
    enforced: bool = False
    description: str = ''


def _parse(path: Path) -> Dict[str, EffectDef]:
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    except OSError as exc:
        raise EffectDeclarationError('effects 配置不可读 {0}: {1}'.format(path, exc))
    if not isinstance(data, dict):
        raise EffectDeclarationError('effects 配置必须是映射: {0}'.format(path))

    result: Dict[str, EffectDef] = {}
    for index, item in enumerate(data.get('effects') or []):
        where = 'effects.yaml[{0}]'.format(index)
        if not isinstance(item, dict):
            raise EffectDeclarationError('{0}: 项必须是映射'.format(where))
        name = str(item.get('name') or '').strip()
        if not name:
            raise EffectDeclarationError('{0}: 缺少 name'.format(where))
        if name in result:
            raise EffectDeclarationError('{0}: effect {1} 重复声明'.format(where, name))
        for column in ('implemented', 'enforced'):
            if not isinstance(item.get(column), bool):
                raise EffectDeclarationError(
                    '{0}: {1} 必须是布尔值（声明必须区分已实现/已强制）'.format(where, column))
        result[name] = EffectDef(
            name=name,
            implemented=bool(item.get('implemented')),
            enforced=bool(item.get('enforced')),
            description=str(item.get('description') or ''),
        )
    return result


@lru_cache(maxsize=4)
def _cached(path_str: str) -> Dict[str, EffectDef]:
    return _parse(Path(path_str))


def load_effects(path: Optional[Path] = None) -> Dict[str, EffectDef]:
    """加载全部 effect 定义；缺文件返回空表（仅声明期校验会报错）。"""
    target = Path(path) if path else CONFIG_PATH
    return dict(_cached(str(target)))


def declared_names(path: Optional[Path] = None) -> frozenset:
    """合法 effect 取值域。"""
    return frozenset(load_effects(path))


def is_enforced(name: str, path: Optional[Path] = None) -> bool:
    """effect 是否强制要求执行器（声明为 enforced）。"""
    effect = load_effects(path).get(name)
    return bool(effect and effect.enforced)


def is_implemented(name: str, path: Optional[Path] = None) -> bool:
    effect = load_effects(path).get(name)
    return bool(effect and effect.implemented)


__all__ = [
    'CONFIG_PATH', 'EffectDeclarationError', 'EffectDef',
    'declared_names', 'is_enforced', 'is_implemented', 'load_effects',
]
