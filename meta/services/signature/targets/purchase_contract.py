# -*- coding: utf-8 -*-
"""采购合同签署回写适配器。

P1 口径：
- ``can_start``：BO 存在、租户一致、未关闭/终止、审批状态可签。
- ``on_completed`` / ``on_cancelled``：按 D-ES-08 **不写 BO 主表业务字段**；
  签署件附件（``attachments`` + ``attachment_links``，``link_role='signed'``）
  由 ``signature.writeback`` 统一回挂，本适配器不重复建链接。
  状态快照随证据包一起在 P1 后续落地，这里保持空实现，避免把签署状态
  写成 BO 的第二真源。
"""

from typing import Any, Dict

from meta.core.metadata_resolver import MetadataResolver

from .base import SignatureTarget

NAME = 'purchase_contract'
TABLE = MetadataResolver.table_name('purchase_contract', 'purchase_contracts')

#: 不可发起签署的合同状态
_BLOCKING_STATUS = frozenset({'closed', 'terminated'})
#: 不可发起签署的审批状态
_BLOCKING_APPROVAL = frozenset({'pending', 'rejected'})


class PurchaseContractTarget(SignatureTarget):
    NAME = NAME

    def can_start(self, ds, bo_id: int, *, tenant_id: int) -> bool:
        # 隔离测试库 / 未部署该 BO 表时不做前置校验（生产由 BO 模块保证建表）
        if not ds.table_exists(TABLE):
            return True
        row = ds.find_by_id(TABLE, bo_id)
        if not row or row.get('tenant_id') != tenant_id:
            return False
        if row.get('status') in _BLOCKING_STATUS:
            return False
        if row.get('approval_status') in _BLOCKING_APPROVAL:
            return False
        return True

    def on_completed(self, ds, bo_id: int, request: Dict[str, Any], *,
                     tenant_id: int) -> None:
        # 见模块 docstring：附件回挂 / 状态快照留待 P1 证据包落地
        return None

    def on_cancelled(self, ds, bo_id: int, request: Dict[str, Any], *,
                     tenant_id: int) -> None:
        return None