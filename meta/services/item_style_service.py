# -*- coding: utf-8 -*-
"""款式聚合只读查询（`style_code` 等值分组）

依据: docs/specs/spec-item-master-data-2026-12-13.md
  §4.9 SKU / 款式层判定
  §5.2 I-40：`style_code` 是标签而非实体——不建 style 主数据表、
       不把款式建成 item_group 子节点、不建立到款式的任何外键；
       同款聚合只允许「按等值分组查询」，禁止写入派生的款式父行。
  §12.2 T15

硬口径:
  - 本服务只读：不写商品、不写库存、不建父行、不建任何表；
  - `style_code` 为空不参与聚合（抛错，避免把空标签当成一个款式）；
  - 返回值只是 `items` 行的投影，款式不是持久实体。
"""

from typing import Any, Dict, List

from meta.core.tenant_sql_guard import apply_tenant_scope

_TABLE = 'items'


class ItemStyleError(Exception):
    """款式查询被拒绝。`code` 为对外错误码。"""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


class ItemStyleService:
    """按 `style_code` 聚合商品变体的只读查询。"""

    #: 同款列表投影列（不含派生列 items.barcode，I-35）
    _COLUMNS = (
        'id', 'code', 'name', 'status', 'item_type', 'item_group_id',
        'base_uom', 'sales_uom', 'is_weighted', 'style_code',
    )

    def __init__(self, data_source):
        self.ds = data_source

    def list_variants(self, style_code: Any) -> Dict[str, Any]:
        """返回同一 `style_code` 下的全部商品变体（只读，不产生父行）。

        返回 ``{style_code, variants, variant_count}``；未命中返回空列表。
        变体按 `code, id` 稳定排序，便于前端同款对比。
        """
        code = str(style_code or '').strip()
        if not code:
            raise ItemStyleError('款式编码不能为空', 'STYLE_CODE_REQUIRED')

        sql, params = apply_tenant_scope(
            'SELECT {0} FROM {1} WHERE style_code = ? ORDER BY code, id'.format(
                ', '.join(self._COLUMNS), _TABLE),
            [code], _TABLE, data_source=self.ds)
        rows: List[Dict[str, Any]] = [dict(row) for row in self.ds.query(sql, params)]
        return {
            'style_code': code,
            'variants': rows,
            'variant_count': len(rows),
        }