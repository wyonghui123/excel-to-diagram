# -*- coding: utf-8 -*-
"""草稿目标适配器协议：一个 doc_type 的 draft_target.adapter 对应一个实现。"""

from typing import Any, Dict, Optional


class DraftTargetAdapter:
    """建草稿目标的最小契约（预检 + 建单）。"""

    name = ''

    def precheck(self, ds, extraction_id: int, *, tenant_id: int):
        raise NotImplementedError

    def create(self, ds, extraction_id: int, *, tenant_id: int,
               user_name: Optional[str] = None) -> Dict[str, Any]:
        raise NotImplementedError