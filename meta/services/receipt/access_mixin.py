# -*- coding: utf-8 -*-
"""ReceiptAccessMixin —— 由 receipt_service.py 拆分；方法体原样搬迁。"""

from meta.core.line_items import LineItems
from meta.core.tenant_sql_guard import apply_tenant_scope

class ReceiptAccessMixin:
    """ReceiptAccessMixin。"""

    @property
    def lines(self) -> LineItems:
        """行明细读取（表名 / 父键 / 序号来自 BO YAML）。"""
        if self._line_items is None:
            self._line_items = LineItems(self.ds, 'receipt')
        return self._line_items

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    def _scoped_query(self, table: str, sql: str, params=None):
        """单表只读查询追加租户谓词（列探针 fail-open）。"""
        sql, params = apply_tenant_scope(
            sql, list(params or []), table, data_source=self.ds)
        return self.ds.query(sql, params)

    @property
    def platform_ds(self):
        """平台库（doc_flow_rule）；未配置时回落应用库（单库部署）。"""
        if self._platform_ds is None:
            try:
                from meta.core.datasource import get_platform_data_source
                self._platform_ds = get_platform_data_source() or self.ds
            except Exception:  # noqa: BLE001 - 未配置平台库
                self._platform_ds = self.ds
        return self._platform_ds
