# -*- coding: utf-8 -*-
"""质量契约（X3 ↔ D02 的唯一通道）。

质检判定需要回写委外收货来源单据；该实现属采购与委外域 D02。
本契约以运行时解析隔离静态依赖，保持 X3 不 import 业务域（T8）。
"""
from importlib import import_module

SUBCONTRACT = 'meta.services.subcontract_service'
EQUIPMENT_CALIBRATION = 'meta.services.equipment_calibration_service'


def apply_subcontract_quality_decision(conn, inspection_id, code,
                                       defect_type=None) -> None:
    """把质检判定回写到委外收货（D02 实现）。"""
    service_cls = getattr(import_module(SUBCONTRACT), 'SubcontractService')
    service_cls(conn).apply_quality_decision(
        inspection_id, code, defect_type=defect_type)


def enforce_inspection_calibration_gate(conn, data, *, at_date=None, actor=None,
                                        inspection_id=None):
    """建检阶段设备校准门禁（D05 实现，运行期解析避免 X3→L3 静态依赖）。"""
    module = import_module(EQUIPMENT_CALIBRATION)
    return module.enforce_inspection_calibration_gate(
        conn, data, at_date=at_date, actor=actor, inspection_id=inspection_id)


def validate_plan_calibration_gate(conn, data, *, at_date=None):
    """计划批准阶段设备校准门禁（D05 实现）。"""
    module = import_module(EQUIPMENT_CALIBRATION)
    return module.validate_plan_calibration_gate(
        conn, data, at_date=at_date)