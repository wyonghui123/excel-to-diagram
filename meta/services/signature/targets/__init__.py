# -*- coding: utf-8 -*-
"""签署回写目标注册表（与 ``providers`` / ``document_extraction/targets`` 同构）。

口径：
- 适配器以 ``NAME`` 为键注册；新增 BO 只需新增一个文件并加入 ``_TARGETS``。
- ``validate_profiles()`` 校验每个场景 profile 的 ``business_object``
  都有对应适配器（spec §5.1 的 fail-fast 项）。
"""

from typing import Dict, Optional, Tuple

from meta.services.signature.targets import purchase_contract
from meta.services.signature.targets import strategic_contract
from meta.services.signature.targets.base import SignatureTarget

_TARGETS: Dict[str, SignatureTarget] = {
    purchase_contract.NAME: purchase_contract.PurchaseContractTarget(),
    strategic_contract.NAME: strategic_contract.StrategicContractTarget(),
}

_cache: Dict[str, SignatureTarget] = {}


def available() -> Tuple[str, ...]:
    """已注册的目标 BO 类型（稳定排序）。"""
    return tuple(sorted(_TARGETS))


def get_target(name: str) -> SignatureTarget:
    """按 BO 类型取适配器单例；未知类型抛 ``ValueError``（fail-fast）。"""
    if name not in _TARGETS:
        raise ValueError('未注册的签署回写目标: %r（可用: %s）'
                         % (name, ', '.join(available())))
    return _TARGETS[name]


def find_target(name: str) -> Optional[SignatureTarget]:
    """宽松查找：未注册返回 ``None``（调用方可跳过回写）。"""
    return _TARGETS.get(name)


def validate_profiles() -> None:
    """校验所有场景 profile 的 ``business_object`` 均有回写适配器。"""
    from meta.services.signature import profile

    for prof in profile.iter_profiles():
        if prof.business_object not in _TARGETS:
            raise ValueError(
                'profile %s 的 business_object 未注册回写适配器: %s'
                % (prof.scene, prof.business_object))


__all__ = [
    'SignatureTarget',
    'available',
    'find_target',
    'get_target',
    'validate_profiles',
]