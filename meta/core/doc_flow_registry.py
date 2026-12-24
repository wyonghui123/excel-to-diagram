# -*- coding: utf-8 -*-
"""[C2 2026-11-21 / DTBO-06 2026-12-24] doc_flow 消耗池注册表。

唯一真源：BO YAML 顶层 ``doc_flow.pools``（由 ``yaml_loader`` 汇总后
``refresh(objects)`` 灌入）。运行期唯一读取入口 = ``get_pools()`` /
``all_pools()``；未声明对象返回空元组（fail-closed，不再回落 Python 默认表）。

- ``all_pools()`` = 常量池 ∪ 声明池，新池只写 YAML 即可被识别；
- ``refresh`` 采用**增量**语义（只覆盖本次传入声明的对象），因为平台 schemas
  与各应用 schemas 是分目录加载的，整体替换会让后一次加载抹掉前一次的声明。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, Tuple

#: source_bo → 声明池（仅含明确声明了 doc_flow.pools 的对象）。
_DECLARED: Dict[str, Tuple[str, ...]] = {}

#: 声明池的并集（避免每次 all_pools() 重算；随 refresh 更新）。
_DECLARED_POOLS: frozenset = frozenset()


def _pool_name(item: Any) -> str:
    """取池名：支持 ``{pool: name}`` 声明项与裸字符串两种写法。"""
    if isinstance(item, dict):
        return str(item.get('pool') or '').strip()
    return str(item or '').strip()


def _pools_of(obj: Any) -> Tuple[str, ...]:
    """从对象声明解析池元组（去重保序）；未声明返回空元组。"""
    raw = getattr(obj, 'doc_flow', None)
    if not isinstance(raw, dict):
        return ()
    names = []
    for item in (raw.get('pools') or []):
        name = _pool_name(item)
        if name and name not in names:
            names.append(name)
    return tuple(names)


def build(declarations: Iterable[Any]) -> Dict[str, Tuple[str, ...]]:
    """从声明对象汇总 ``{source_bo: (pool, ...)}``（不写全局状态）。"""
    built: Dict[str, Tuple[str, ...]] = {}
    for obj in (declarations or ()):
        object_id = str(getattr(obj, 'id', '') or '')
        pools = _pools_of(obj)
        if object_id and pools:
            built[object_id] = pools
    return built


def refresh(declarations: Iterable[Any]) -> Dict[str, Tuple[str, ...]]:
    """启动/加载期增量刷新：只更新本次声明覆盖到的对象。

    传入对象若不再声明 ``doc_flow.pools``，其旧声明被移除（回落默认表），
    因此删除 YAML 声明即可恢复默认行为。返回刷新后的全量声明快照。
    """
    global _DECLARED, _DECLARED_POOLS
    for obj in (declarations or ()):
        object_id = str(getattr(obj, 'id', '') or '')
        if not object_id:
            continue
        pools = _pools_of(obj)
        if pools:
            _DECLARED[object_id] = pools
        else:
            _DECLARED.pop(object_id, None)
    _DECLARED_POOLS = frozenset(
        pool for pools in _DECLARED.values() for pool in pools)
    return dict(_DECLARED)


def reset() -> None:
    """清空声明（测试隔离用；运行期不调用）。"""
    global _DECLARED, _DECLARED_POOLS
    _DECLARED = {}
    _DECLARED_POOLS = frozenset()


def declared() -> Dict[str, Tuple[str, ...]]:
    """当前已生效的声明快照（副本）。"""
    return dict(_DECLARED)


def get_pools(source_bo: str) -> Tuple[str, ...]:
    """该对象可用的消耗池：只读 BO YAML ``doc_flow.pools`` 声明（未声明返回空）。"""
    source_bo = str(source_bo or '')
    return tuple(_DECLARED.get(source_bo, ()))


def all_pools() -> frozenset:
    """全部已知池 = 常量池 ∪ 声明池（新池只写 YAML 即可被识别）。"""
    from meta.core.doc_flow_schema import ALL_POOLS
    return frozenset(ALL_POOLS) | _DECLARED_POOLS
