# -*- coding: utf-8 -*-
"""渠道异常/订单读模型兼容壳（deprecated）。

C3-T1 收口：订单投影与异常队列统一由 :class:`OmniReadModelService` 提供，
本模块仅保留旧公开签名委托调用，禁止在此另写 SQL 读源（G-GEN-6）。

deprecated: 旧读模型与异常队列入口。
下线计划：调用方改用全渠道读模型接口后，在下一 minor 版本移除本兼容壳与
旧 `/api/ecommerce/orders`、`/api/ecommerce/exceptions` 路由。
"""
from __future__ import annotations

from meta.services.omni_order_flow_service import OmniOrderFlowService
from meta.services.omni_read_model_service import OmniReadModelService


class ChannelExceptionService:
    """旧接口兼容壳：全部委托 omni_read_model_service / omni_order_flow_service。"""

    def __init__(self, data_source):
        self.ds = data_source
        self._read_model = OmniReadModelService(data_source)
        self._flow = OmniOrderFlowService(data_source)

    def orders(self, shop_id=None, limit=100, allowed_shop_ids=None):
        return self._read_model.orders(
            shop_id=shop_id, limit=limit, channel='ecommerce',
            allowed_shop_ids=allowed_shop_ids)

    def exceptions(self, shop_id=None, limit=100, allowed_shop_ids=None):
        return self._read_model.exceptions(
            shop_id=shop_id, limit=limit, allowed_shop_ids=allowed_shop_ids)

    # ------------------------------------------------------------ C4-T3 平台入口
    def agent_intake(self, sales_order_id, context=None, actor=None,
                     moment=None, operator_id=None):
        return self._flow.intake_order(
            sales_order_id, context=context, actor=actor, moment=moment,
            source='agent', operator_id=operator_id)

    def request_compensation(self, sales_order_id, **kwargs):
        return self._flow.request_compensation(sales_order_id, **kwargs)

    def case_360(self, sales_order_id=None, case_id=None,
                 allowed_shop_ids=None, event_limit=100):
        return self._read_model.case_360(
            sales_order_id=sales_order_id, case_id=case_id,
            allowed_shop_ids=allowed_shop_ids, event_limit=event_limit)
