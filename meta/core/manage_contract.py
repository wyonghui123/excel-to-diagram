# -*- coding: utf-8 -*-
"""[P8-B5b-4] 写入口契约：请求 DTO + ManageService 端口。

背景:
  core 的协同接收端（`meta.core.collab_receiver`）只经 ManageService 写入业务表，
  但 ManageService 实现在 meta.services（域层）；core → services 的反向 import
  违反分层契约（L0/L1 不得依赖 L3–L4）。

做法:
  1. 请求 DTO（值对象，仅依赖标准库）下沉本模块；`meta.services.manage_service`
     从本模块导入并在原位置继续对外暴露同名类，既有 import 点零改动。
  2. 写入口本体由组合根 `meta/api/wiring.py` 登记到 hook `manage.service`；
     core 只调 `get_manage_service(data_source)` 延迟解析。未登记时 fail-fast
     抛 HookNotRegistered（中文说明），不静默回退。
"""
from dataclasses import dataclass
from typing import Any, Dict

from meta.core.hook_registry import get_hook

#: 端口名（`<domain>.<capability>`，与 hook_registry 约定一致）。
MANAGE_SERVICE_HOOK = 'manage.service'


@dataclass
class CreateRequest:
    object_type: str
    data: Dict[str, Any]
    skip_validation: bool = False
    skip_audit: bool = False


@dataclass
class UpdateRequest:
    object_type: str
    id: Any
    data: Dict[str, Any]
    skip_validation: bool = False
    skip_audit: bool = False


@dataclass
class DeleteRequest:
    object_type: str
    id: Any
    force: bool = False
    cascade: bool = False


def get_manage_service(data_source: Any) -> Any:
    """按数据源取写入口（组合根登记）；未登记时抛 HookNotRegistered。"""
    return get_hook(MANAGE_SERVICE_HOOK)(data_source)


__all__ = [
    'MANAGE_SERVICE_HOOK', 'CreateRequest', 'UpdateRequest', 'DeleteRequest',
    'get_manage_service',
]