# -*- coding: utf-8 -*-
"""资产建卡事件钩子（P0-8a T10，进程内同步）。

订阅 `receipt.posted`：收货单过账后按 ASSET 行自动建卡。

边界：
  · 只处理正向收货；工单收货（组件/成品入库）不建资产卡，避免与领用链路
    重复建卡；
  · 红字单（`reversal_of_receipt_id` 非空）不回撤已建卡——建卡是既成事实，
    红冲只回退库存与金额，卡的生命周期由资产域动作收口；
  · 建卡失败只告警，不回滚已完成的收货过账（与承诺核销同口径）。
"""

import logging

logger = logging.getLogger(__name__)

#: 来源单据类型：工单完工收货（不建资产卡）
SOURCE_WORK_ORDER = 'WORK_ORDER'


def _handle_receipt_posted(payload):
    """收货过账 → 按 ASSET 行建卡（幂等可重跑）。"""
    if not payload.get('receipt_id'):
        return
    if str(payload.get('source_doc_type') or '').upper() == SOURCE_WORK_ORDER:
        return
    if payload.get('reversal_of_receipt_id'):
        return

    data_source = payload.get('data_source')
    if data_source is None:
        logger.warning('[asset] receipt.posted 缺少 data_source，跳过建卡')
        return

    from meta.services.asset_lifecycle_service import (
        AssetLifecycleError,
        AssetLifecycleService,
    )

    try:
        result = AssetLifecycleService(data_source).create_from_receipt(
            payload['receipt_id'], actor=payload.get('actor'))
        logger.info('[asset] 收货 %s 自动建卡：新增 %s 张（幂等命中 %s）',
                    payload['receipt_id'], result.get('created'),
                    result.get('existing'))
    except AssetLifecycleError as error:
        logger.warning('[asset] 收货 %s 自动建卡失败（不回滚过账）: %s',
                       payload['receipt_id'], error)
    except Exception as error:  # noqa: BLE001 - 建卡失败不阻断收货
        logger.warning('[asset] 收货 %s 自动建卡异常（不回滚过账）: %s',
                       payload['receipt_id'], error)


def register_handlers(register_func=None):
    """注册到事件分发器；供启动期或测试显式订阅。"""
    if register_func is None:
        from meta.services.commitment_handlers import register as register_func
    register_func('receipt.posted', _handle_receipt_posted)


register_handlers()
