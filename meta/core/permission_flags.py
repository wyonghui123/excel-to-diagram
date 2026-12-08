# -*- coding: utf-8 -*-
"""
Permission Feature Flags

控制统一权限架构的新旧系统切换。
所有 flag 默认关闭，确保零影响启动。

[Flags]
  effective_intents_enabled      — Phase 1: 启用 EffectiveIntentChecker
  derivation_pipeline_enabled    — Phase 2: 启用推导管道
  unified_permission_ui          — Phase 3: 启用新 UI
  condition_structured           — Phase 2: 结构化条件 (替代自由文本)
  action_independent             — Phase 2: action 独立性 (废弃 LEVEL_ORDER)
  permission_set_refactor_enabled — Spec16: 启用 permission_set/org 表名 (默认开启)
"""
import os
from typing import Dict

# 全局 flag 存储
_FLAGS: Dict[str, bool] = {
    'effective_intents_enabled': False,
    'derivation_pipeline_enabled': False,
    'unified_permission_ui': False,
    'condition_structured': False,
    'action_independent': False,
    # Spec16: 一次性合并方案 B - 默认开启. 关闭时回退到 role/user_group 旧表 (用于回滚验证).
    'permission_set_refactor_enabled': True,
}


def is_enabled(flag_name: str) -> bool:
    """检查 flag 是否启用

    支持环境变量覆盖: PERMISSION_FLAG_<NAME>=1
    """
    env_key = f'PERMISSION_FLAG_{flag_name.upper()}'
    if os.environ.get(env_key) == '1':
        return True
    return _FLAGS.get(flag_name, False)


def set_flag(flag_name: str, value: bool) -> None:
    """设置 flag 值 (运行时)"""
    _FLAGS[flag_name] = value


# 有效权限集解析器模式（规格 §11.7 / P0-2a）
#   legacy — 各入口保留原实现（默认，行为与改造前一致）
#   shadow — 原实现返回，同时调用解析器比对并记录差异
#   new    — 五个入口统一走 permission_grant_resolver
_RESOLVER_MODES = ('legacy', 'shadow', 'new')


def get_resolver_mode() -> str:
    """读取 PERMISSION_RESOLVER_MODE，非法值回退 legacy。"""
    mode = (os.environ.get('PERMISSION_RESOLVER_MODE') or 'legacy').strip().lower()
    return mode if mode in _RESOLVER_MODES else 'legacy'


def get_all_flags() -> Dict[str, bool]:
    """获取所有 flag 状态"""
    return {k: is_enabled(k) for k in _FLAGS}


def reset_flags() -> None:
    """重置所有 flag 为默认值 (False)"""
    for k in _FLAGS:
        _FLAGS[k] = False
