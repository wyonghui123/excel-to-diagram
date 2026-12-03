# -*- coding: utf-8 -*-
"""实例展示信息（唯一事实）。

``display_name`` 优先级（与 ``GET /api/v2/meta/instance`` 完全一致）：
  1. 环境变量 ``PLATFORM_DISPLAY_NAME``（部署层配置）—— source='env'
  2. 恰好加载 1 个 app → 该 app 的 ``app.yaml`` name —— source='app'
  3. 其余（0 个 / ≥2 个 app）→ 空串 —— source='default'

后端任何「品牌名」用途（登录页标题、签署页品牌、水印）都必须走这里，
禁止在业务层再写一份兜底名。
"""

import os
from typing import Tuple

#: 未配置实例名且 app 数不为 1 时的展示名（不猜品牌）。
DEFAULT_DISPLAY_NAME = ''


def get_instance_display_name() -> Tuple[str, str]:
    """返回 ``(display_name, source)``。"""
    from meta.core.app_registry import get_loaded_apps

    env_name = (os.environ.get('PLATFORM_DISPLAY_NAME') or '').strip()
    if env_name:
        return env_name, 'env'

    apps = get_loaded_apps()
    if len(apps) == 1:
        return apps[0]['name'], 'app'
    return DEFAULT_DISPLAY_NAME, 'default'