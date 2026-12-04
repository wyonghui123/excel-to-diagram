# -*- coding: utf-8 -*-
"""质量契约（X3 ↔ D02 的唯一通道）。

质检判定需要回写委外收货来源单据；该实现属采购与委外域 D02。
本契约以运行时解析隔离静态依赖，保持 X3 不 import 业务域（T8）。
"""
from importlib import import_module

SUBCONTRACT = 'meta.services.subcontract_service'


def apply_subcontract_quality_decision(conn, inspection_id, code,
                                       defect_type=None) -> None:
    """把质检判定回写到委外收货（D02 实现）。"""
    service_cls = getattr(import_module(SUBCONTRACT), 'SubcontractService')
    service_cls(conn).apply_quality_decision(
        inspection_id, code, defect_type=defect_type)