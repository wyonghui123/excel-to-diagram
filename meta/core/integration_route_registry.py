# -*- coding: utf-8 -*-
"""集成出站路由载体加载（spec-rule-model-platform-expansion §6.5 #7 / P1-4）。

唯一真源：``meta/integrations/integration_routes.yaml``。

加载语义：
    · 全量替换：文件是完整规则集，不做增量合并；
    · 原子切换：先解析 + 声明校验（与发布共用同一校验器，G-6），全部通过后
      才替换进程内快照；任何一步失败都保留旧版本并抛
      :class:`IntegrationRouteConfigError`；
    · 热更新：调用 :meth:`IntegrationRouteRegistry.load` 即生效，无需重启。

本模块只读文件与元数据注册表，不查库、不写库。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional, Tuple

from meta.core import yaml_compat as yaml
from meta.core.rule_declaration_validator import (
    DeclarationError,
    validate_integration_route_rules,
)

#: 默认载体路径（meta/core/ → meta/integrations/）
DEFAULT_ROUTE_PATH = os.path.normpath(os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'integrations', 'integration_routes.yaml'))


class IntegrationRouteConfigError(ValueError):
    """载体不可用：文件缺失 / YAML 非法 / 声明校验失败。

    ``errors`` 保留逐条 :class:`DeclarationError`，便于日志与 CI 定位。
    """

    def __init__(self, message: str,
                 errors: Optional[Iterable[DeclarationError]] = None):
        self.errors: Tuple[DeclarationError, ...] = tuple(errors or ())
        super().__init__(message)


@dataclass(frozen=True)
class IntegrationRouteConfig:
    """一次成功加载后的不可变快照。"""

    version: int
    rules: Tuple[Dict[str, Any], ...]
    path: str


class IntegrationRouteRegistry:
    """进程内载体快照；``load`` 成功才替换，失败保留旧版本。"""

    def __init__(self, path: str = DEFAULT_ROUTE_PATH,
                 objects: Optional[Iterable[Any]] = None):
        self.path = path
        self._objects = objects
        self._current: Optional[IntegrationRouteConfig] = None

    @property
    def current(self) -> Optional[IntegrationRouteConfig]:
        """当前生效快照；尚未成功加载过时为 ``None``。"""
        return self._current

    def get(self) -> IntegrationRouteConfig:
        """返回快照；未加载时按默认路径懒加载一次。"""
        if self._current is None:
            return self.load()
        return self._current

    def load(self, path: Optional[str] = None) -> IntegrationRouteConfig:
        """解析 + 校验 + 原子替换；失败抛错且不动旧快照。"""
        target = path or self.path
        if not os.path.exists(target):
            raise IntegrationRouteConfigError(
                '集成路由载体不存在: %s' % target)
        try:
            with open(target, 'r', encoding='utf-8') as handle:
                raw = yaml.safe_load(handle) or {}
        except Exception as exc:  # noqa: BLE001 - 统一转载体错误
            raise IntegrationRouteConfigError(
                '集成路由载体 YAML 解析失败: %s (%s)' % (target, exc))

        if not isinstance(raw, dict):
            raise IntegrationRouteConfigError(
                '集成路由载体顶层必须是映射: %s' % target)
        version = raw.get('version')
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise IntegrationRouteConfigError(
                '集成路由载体 version 必须是正整数: %r' % (version,))
        rules = raw.get('rules')
        if not isinstance(rules, list):
            raise IntegrationRouteConfigError(
                '集成路由载体 rules 必须是列表: %s' % target)

        errors = validate_integration_route_rules(rules, objects=self._objects)
        if errors:
            raise IntegrationRouteConfigError(
                '集成路由载体声明校验失败（%d 条）: %s'
                % (len(errors), target), errors)

        config = IntegrationRouteConfig(
            version=version,
            rules=tuple(dict(rule) for rule in rules),
            path=target,
        )
        # 原子切换：上述步骤全部成功后才替换快照。
        self._current = config
        return config


_DEFAULT_REGISTRY = IntegrationRouteRegistry()


def load_integration_routes(
        path: Optional[str] = None) -> IntegrationRouteConfig:
    """加载默认载体（启动 / 热更新入口）。"""
    return _DEFAULT_REGISTRY.load(path)


def get_integration_routes() -> IntegrationRouteConfig:
    """读取当前快照；未加载时懒加载默认载体。"""
    return _DEFAULT_REGISTRY.get()
