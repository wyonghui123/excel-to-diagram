# -*- coding: utf-8 -*-
"""运输域组织维度解析 —— 规则参数分档的单一入口（spec-tm-rule-model §5）。

与生产域 ``work_order_dims.dims_for_work_order`` 同构：只产出 ``org_id``，
解析失败一律返回 ``{}`` 并 WARNING 日志，绝不阻断运输作业。

解析链（首个命中即停）:
  - 预约 ``transport_appointments``：直取 ``org_id``
  - 发运 ``shipment``：``ship_from_location_id → locations.org_id``
    → ``order_id → sales_orders.org_id``
  - 调拨发运 ``transfer_shipment``：``transfer_order_id → transfer_orders.from_org_id``
  - 交接 ``transport_handovers``：``appointment_id → transport_appointments.org_id``
    → ``actual_dock_resource_id → resources.org_id``

不做 ``carrier_id`` / ``lane_id`` 维度（参数模型未支持，读全局值即可）。
注：carrier_id/lane_id 维度已在 ``factor_catalogs``（运价键）存在，但不进入
``control_parameter_value`` 规则参数维度；规则侧承运商维度校验走
``TransportMasterdataService.get_carrier_eligibility`` 与既有规则服务。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


def _as_int(value: Any) -> int:
    if value is None or value == '':
        return 0
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _row_id(row: Any) -> int:
    """行对象或裸主键 → int 主键（0 表示缺失）。"""
    if isinstance(row, dict):
        return _as_int(row.get('id'))
    return _as_int(row)


def _query_org(ds: Any, sql: str, params: list) -> int:
    """执行单行查询并取 ``org_id``；任何异常只记日志返回 0。"""
    try:
        rows = ds.query(sql, params)
    except Exception as error:  # noqa: BLE001 - 解析失败不阻断作业
        logger.warning('[transport_dims] 组织查询失败: %s', error)
        return 0
    if not rows:
        return 0
    return _as_int(rows[0].get('org_id'))


def _org_from_location(ds: Any, location_id: Any) -> int:
    location_id = _as_int(location_id)
    if not location_id:
        return 0
    return _query_org(ds, 'SELECT org_id FROM locations WHERE id = ?',
                      [location_id])


def _org_from_sales_order(ds: Any, order_id: Any) -> int:
    order_id = _as_int(order_id)
    if not order_id:
        return 0
    return _query_org(ds, 'SELECT org_id FROM sales_orders WHERE id = ?',
                      [order_id])


def _org_from_transfer_order(ds: Any, transfer_order_id: Any) -> int:
    transfer_order_id = _as_int(transfer_order_id)
    if not transfer_order_id:
        return 0
    return _query_org(
        ds, 'SELECT from_org_id AS org_id FROM transfer_orders WHERE id = ?',
        [transfer_order_id])


def _org_from_resource(ds: Any, resource_id: Any) -> int:
    resource_id = _as_int(resource_id)
    if not resource_id:
        return 0
    return _query_org(ds, 'SELECT org_id FROM resources WHERE id = ?',
                      [resource_id])


def _appointment_org(ds: Any, appointment: Any) -> int:
    if isinstance(appointment, dict):
        org_id = _as_int(appointment.get('org_id'))
        if org_id:
            return org_id
        appointment_id = _as_int(appointment.get('id'))
    else:
        appointment_id = _as_int(appointment)
    if not appointment_id:
        return 0
    return _query_org(ds, 'SELECT org_id FROM transport_appointments WHERE id = ?',
                      [appointment_id])


def dims_for_shipment(ds: Any, *, appointment: Any = None,
                      shipment: Any = None, transfer_shipment: Any = None,
                      handover: Any = None) -> Dict[str, Any]:
    """按运输对象解析规则参数维度；解析失败返回 ``{}``，不抛错。

    Args:
        ds: 数据源（需提供 ``query(sql, params) -> list[dict]``）。
        appointment: 预约行 dict 或预约 id。
        shipment: 发运行 dict（需含 ``ship_from_location_id`` / ``order_id``）或 id。
        transfer_shipment: 调拨发运行（需含 ``transfer_order_id``）或 id。
        handover: 交接行（需含 ``appointment_id`` / ``actual_dock_resource_id``）或 id。
    """
    org_id = 0

    if org_id == 0 and appointment is not None:
        org_id = _appointment_org(ds, appointment)

    if org_id == 0 and shipment is not None:
        if isinstance(shipment, dict):
            org_id = _org_from_location(ds, shipment.get('ship_from_location_id'))
            if org_id == 0:
                org_id = _org_from_sales_order(ds, shipment.get('order_id'))
        else:
            shipment_id = _as_int(shipment)
            if shipment_id:
                try:
                    rows = ds.query(
                        'SELECT ship_from_location_id, order_id FROM shipment '
                        'WHERE id = ?', [shipment_id])
                except Exception as error:  # noqa: BLE001
                    logger.warning('[transport_dims] 发运单查询失败: %s', error)
                    rows = []
                if rows:
                    org_id = _org_from_location(
                        ds, rows[0].get('ship_from_location_id'))
                    if org_id == 0:
                        org_id = _org_from_sales_order(
                            ds, rows[0].get('order_id'))

    if org_id == 0 and transfer_shipment is not None:
        if isinstance(transfer_shipment, dict):
            org_id = _org_from_transfer_order(
                ds, transfer_shipment.get('transfer_order_id'))
        else:
            shipment_id = _as_int(transfer_shipment)
            if shipment_id:
                try:
                    rows = ds.query(
                        'SELECT transfer_order_id FROM transfer_shipment '
                        'WHERE id = ?', [shipment_id])
                except Exception as error:  # noqa: BLE001
                    logger.warning('[transport_dims] 调拨发运查询失败: %s', error)
                    rows = []
                if rows:
                    org_id = _org_from_transfer_order(
                        ds, rows[0].get('transfer_order_id'))

    if org_id == 0 and handover is not None:
        if isinstance(handover, dict):
            appointment_id = handover.get('appointment_id')
            resource_id = handover.get('actual_dock_resource_id')
        else:
            try:
                rows = ds.query(
                    'SELECT appointment_id, actual_dock_resource_id '
                    'FROM transport_handovers WHERE id = ?',
                    [_as_int(handover)])
            except Exception as error:  # noqa: BLE001
                logger.warning('[transport_dims] 交接单查询失败: %s', error)
                rows = []
            appointment_id = rows[0].get('appointment_id') if rows else None
            resource_id = (
                rows[0].get('actual_dock_resource_id') if rows else None)
        org_id = _appointment_org(ds, appointment_id)
        if org_id == 0:
            org_id = _org_from_resource(ds, resource_id)

    return {'org_id': org_id} if org_id else {}


__all__ = ['dims_for_shipment']
