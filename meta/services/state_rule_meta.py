"""R1 状态迁移收敛：装载 YAML 声明的 state_transition 元对象。

`meta.schemas/<object_id>.yaml` 是状态边的唯一事实源（spec §5.1）。本模块按
文件 mtime 缓存解析结果；装载失败时返回 None，由
`meta.core.state_machine_guard.check_declared_state_transition` 按“无规则”放行
（与 guard 自身 fail-open 语义一致），不改变调用方的错误码。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict

from meta.core.yaml_loader import get_yaml_schema_dir, load_yaml_file

logger = logging.getLogger(__name__)

_cache: Dict[str, Any] = {}
_mtimes: Dict[str, float] = {}


def get_meta_object(object_id: str):
    """返回声明了 state_transition 的元对象；缺失/装载失败返回 None。

    优先取注册表（应用启动与测试共享同一份已加载模型）；仅当注册表尚未
    初始化（单测直接调用服务）时回退读取同一 YAML 文件。两条路径读的是
    同一个文件，不构成第二真源。
    """
    from meta import get_meta_object as registry_get

    try:
        meta_object = registry_get(object_id)
    except Exception:  # noqa: BLE001 - 注册表未初始化时走文件回退
        meta_object = None
    if meta_object is not None:
        return meta_object

    schema_dir = get_yaml_schema_dir()
    if not schema_dir:
        return None
    path = Path(schema_dir) / ('%s.yaml' % object_id)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        logger.warning('[state-rule] 元数据缺失: %s', path)
        return None
    if _mtimes.get(object_id) == mtime:
        return _cache.get(object_id)
    try:
        obj = load_yaml_file(str(path))
    except Exception as error:  # noqa: BLE001 - 声明异常不应中断业务写入
        logger.warning('[state-rule] 装载 %s 失败: %s', path, error)
        obj = None
    _cache[object_id] = obj
    _mtimes[object_id] = mtime
    return obj
