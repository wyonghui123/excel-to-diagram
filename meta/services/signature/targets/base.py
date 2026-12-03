# -*- coding: utf-8 -*-
"""签署回写目标协议：一个 ``business_object_type`` 对应一个实现。

契约见 spec §4.6：发起前 ``can_start`` 预检；终态后 ``on_completed`` /
``on_cancelled`` 回写（幂等）。BO 主表只接收状态快照与签署件附件引用
（D-ES-08），不得把签署状态当作第二真源。
"""

from typing import Any, Dict


class SignatureTarget:
    """业务单据回写适配器最小契约。"""

    NAME = ''

    def can_start(self, ds, bo_id: int, *, tenant_id: int) -> bool:
        raise NotImplementedError

    def on_completed(self, ds, bo_id: int, request: Dict[str, Any], *,
                     tenant_id: int) -> None:
        raise NotImplementedError

    def on_cancelled(self, ds, bo_id: int, request: Dict[str, Any], *,
                     tenant_id: int) -> None:
        raise NotImplementedError