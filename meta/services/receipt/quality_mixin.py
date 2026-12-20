# -*- coding: utf-8 -*-
"""ReceiptQualityMixin —— 由 receipt_service.py 拆分；方法体原样搬迁。"""

import logging
from typing import (
    Any,
    Dict,
    List,
)

from meta.services.receipt.constants import (
    INSPECTION_MODE_PARAM,
    SCHEDULE_KIND_SERVICE,
)
from meta.services.receipt.common import (
    ReceiptError,
)

logger = logging.getLogger('meta.services.receipt_service')

INSPECTION_MODE_DEFAULT = 'inherit'
INSPECTION_MODE_FORCE_ON = 'force_on'
INSPECTION_MODE_FORCE_OFF = 'force_off'


def resolve_inspection_required(ds: Any, item_id: Any,
                                header: Dict[str, Any], *,
                                query=None) -> bool:
    """T-Q10/§17.11.5 三值解析（采购收货 / 委外收货共用）：
    force_on / force_off / inherit→items.inspection_required。

    query 为可选的作用域查询回调(table, sql, params)；未提供时走平台 scoped_query。
    """
    if query is None:
        from meta.core.data_access import scoped_query

        def query(table, sql, params):
            return scoped_query(ds, table, sql, params)
    try:
        rows = query(
            'items',
            'SELECT inspection_required, item_group_id FROM items WHERE id = ?',
            [item_id])
    except Exception as exc:  # noqa: BLE001 - v344a 前无该列
        logger.debug('[receipt] 读取物料检验开关失败: %s', exc)
        return False
    if not rows:
        return False
    item = rows[0]
    mode = INSPECTION_MODE_DEFAULT
    try:
        from meta.services.control_parameter_service import (
            ControlParameterResolver)
        mode = ControlParameterResolver(ds).resolve(
            INSPECTION_MODE_PARAM,
            {'org_id': (header or {}).get('inventory_org_id')
             or (header or {}).get('org_id'),
             'document_type_id': (header or {}).get('document_type_id'),
             'item_group_id': item.get('item_group_id')})
    except Exception as exc:  # noqa: BLE001 - 参数表缺失时按物料默认值
        logger.debug('[receipt] 读取检验模式失败，回落 inherit: %s', exc)
    mode = str(mode or INSPECTION_MODE_DEFAULT).strip().lower()
    if mode == INSPECTION_MODE_FORCE_ON:
        return True
    if mode == INSPECTION_MODE_FORCE_OFF:
        return False
    return bool(item.get('inspection_required'))


class ReceiptQualityMixin:
    """ReceiptQualityMixin。"""

    def _quality_tables_ready(self) -> bool:
        """质量表未部署（老库 / 精简测试库）时静默跳过建检。"""
        try:
            rows = self.ds.query(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                "('items', 'inspections', 'inspection_lines')", [])
        except Exception as exc:  # noqa: BLE001
            logger.debug('[receipt] 质量表探测失败: %s', exc)
            return False
        return len(rows) >= 3

    def _resolve_inspection_required(self, item_id: Any,
                                     header: Dict[str, Any]) -> bool:
        """三值解析（§17.11.5）：force_on / force_off / inherit→items 列。"""
        scoped = getattr(self, '_scoped_query', None)
        return resolve_inspection_required(
            self.ds, item_id, header, query=(scoped if callable(scoped) else None))

    def _create_quality_inspections(self, header: Dict[str, Any],
                                    checked: List[Dict[str, Any]]) -> None:
        """收货过账内建检（同事务；服务行 / 零净收 / 无落点均跳过）。"""
        from meta.services.quality_inspection_service import (
            QualityInspectionService)
        from meta.services.quality_decision import QualityError

        if not self._quality_tables_ready():
            return
        org_id = header.get('inventory_org_id') or header.get('org_id')
        service_item_ids = self._service_item_ids(
            [(item.get('line') or {}).get('item_id') for item in checked])
        rows = []
        for item in checked:
            line = item.get('line') or {}
            net = float(item.get('net') or 0)
            if net <= 0:
                continue
            if str(line.get('item_id')) in service_item_ids:
                continue
            if (item.get('schedule') or {}).get('schedule_kind') == \
                    SCHEDULE_KIND_SERVICE:
                continue
            if not self._resolve_inspection_required(line.get('item_id'), header):
                continue
            batch_id = self._resolve_batch_id(
                org_id, line.get('item_id'), line.get('lot_no'), qty=net,
                produced_at=line.get('production_date')
                or line.get('produced_at'))
            serial_id = self._resolve_serial_id(
                org_id, line.get('item_id'), line.get('serial_no'))
            if batch_id is None and serial_id is None and line.get('id') is None:
                # T0-25：无库存落点（批次 / 序列 / 来源行）不建单
                continue
            rows.append({
                'line_id': line.get('id'), 'org_id': org_id,
                'item_id': line.get('item_id'), 'batch_id': batch_id,
                'serial_id': serial_id, 'uom_id': line.get('uom_id'),
                'net_qty': net, 'supplier_id': header.get('supplier_id'),
                'supplier_site_id': header.get('supplier_site_id'),
                'inspection_required': True,
                'receipt_no': header.get('receipt_no'),
            })
        if not rows:
            return
        try:
            QualityInspectionService(self.ds).create_from_receipt(
                header['id'], user_id=header.get('created_by'), lines=rows)
        except QualityError as error:
            # no_plan_policy=block / 重复未完结 → 抛业务错误，整单回滚
            raise ReceiptError(str(error), field_name='quality',
                               rule=error.code) from error
