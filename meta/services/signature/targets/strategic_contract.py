# -*- coding: utf-8 -*-
"""战略合同签署回写适配器（business_object_type = ``contract``）。

口径（spec-strategic-contract §8.2 / D-ES-08）:
- ``can_start``：合同存在、租户一致、状态可签（pending 等未发布态）且
  ``is_signature_required`` 为真；
- ``on_completed``：仅回写签署事实 ``contract_versions.signed_at``
  （待发布版本），不写合同业务字段；签署件附件由
  ``signature.writeback`` 统一按 ``business_object_type=contract`` 回挂；
- ``on_cancelled``：不改合同状态，版本停留 pending，由业务决定重新发起。
"""

from datetime import datetime
from typing import Any, Dict

from meta.core.metadata_resolver import MetadataResolver

from .base import SignatureTarget

NAME = 'contract'
TABLE = MetadataResolver.table_name('contract', 'contracts')
VERSION_TABLE = MetadataResolver.table_name('contract_version', 'contract_versions')

#: 可发起签署的状态（未发布、未终结）
_SIGNABLE_STATUS = frozenset({'draft', 'pending', 'draft_amendment'})
_VERSION_PENDING = 'pending'


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'y')
    return bool(value)


class StrategicContractTarget(SignatureTarget):
    NAME = NAME

    def can_start(self, ds, bo_id: int, *, tenant_id: int) -> bool:
        # 隔离测试库 / 未部署合同表时不做前置校验（生产由战略域保证建表）
        if not ds.table_exists(TABLE):
            return True
        row = ds.find_by_id(TABLE, bo_id)
        if not row or row.get('tenant_id') != tenant_id:
            return False
        if str(row.get('status') or '') not in _SIGNABLE_STATUS:
            return False
        return _truthy(row.get('is_signature_required'))

    def on_completed(self, ds, bo_id: int, request: Dict[str, Any], *,
                     tenant_id: int) -> None:
        rows = ds.find(VERSION_TABLE,
                       {'contract_id': bo_id, 'status': _VERSION_PENDING},
                       order_by='version_no DESC', limit=1)
        if not rows:
            return
        ds.update(VERSION_TABLE, rows[0]['id'], {
            'signed_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        })

    def on_cancelled(self, ds, bo_id: int, request: Dict[str, Any], *,
                     tenant_id: int) -> None:
        return None