# -*- coding: utf-8 -*-
"""B2C 电商 · 规则服务兼容薄壳（已迁移至 OmniOrderRuleService）。

deprecated: 具体实现（审单 / 拆合 / 赠品 / 预占释放 / 挂起释放 / 指标）已迁至
:mod:`meta.services.omni_order_rule_service`（O-C0）；本类只做签名转发，
不含任何 SQL 与业务逻辑，B2C 调用方保持零改动。

下线计划：禁止新增调用方；B2C 调用方全部改为直接依赖
:class:`OmniOrderRuleService` 后，在下一 minor 版本删除本兼容壳。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.omni_order_rule_service import OmniOrderRuleService


class ChannelRuleService:
    """B2C 兼容门面：全部方法转发到 :class:`OmniOrderRuleService`。"""

    def __init__(self, data_source, policy_service=None, atp_service=None):
        self._impl = OmniOrderRuleService(
            data_source, policy_service=policy_service,
            atp_service=atp_service)
        self.ds = data_source
        self.policy = self._impl.policy
        self.atp = self._impl.atp
        self.restrictions = self._impl.restrictions

    # helpers（私有辅助方法一并转发，兼容既有测试/调用）
    def _order(self, *args, **kwargs) -> Dict[str, Any]:
        return self._impl._order(*args, **kwargs)

    def _ext(self, *args, **kwargs) -> Dict[str, Any]:
        return self._impl._ext(*args, **kwargs)

    def _order_lines(self, *args, **kwargs) -> List[Dict[str, Any]]:
        return self._impl._order_lines(*args, **kwargs)

    def _shop(self, *args, **kwargs) -> Dict[str, Any]:
        return self._impl._shop(*args, **kwargs)

    def _task(self, *args, **kwargs) -> Optional[str]:
        return self._impl._task(*args, **kwargs)

    @staticmethod
    def _hours_until(value: Any, moment: str) -> Optional[float]:
        return OmniOrderRuleService._hours_until(value, moment)

    def _base_context(self, *args, **kwargs) -> Dict[str, Any]:
        return self._impl._base_context(*args, **kwargs)

    def review_order(self, sales_order_id: int,
                     context: Optional[Dict[str, Any]] = None,
                     actor: Any = None, moment: Optional[str] = None
                     ) -> Dict[str, Any]:
        return self._impl.review_order_with_validation(
            sales_order_id, context=context, actor=actor, moment=moment)

    def review_order_with_validation(self, *args, **kwargs) -> Dict[str, Any]:
        return self._impl.review_order_with_validation(*args, **kwargs)

    def validate_order(self, *args, **kwargs) -> Dict[str, Any]:
        return self._impl.validate_order(*args, **kwargs)

    def run_order_rules(self, *args, **kwargs) -> Dict[str, Any]:
        return self._impl.run_order_rules(*args, **kwargs)

    def _confirm_order(self, *args, **kwargs) -> Dict[str, Any]:
        return self._impl._confirm_order(*args, **kwargs)

    def _hold_order(self, *args, **kwargs) -> Dict[str, Any]:
        return self._impl._hold_order(*args, **kwargs)

    def _flag_risk(self, *args, **kwargs) -> Dict[str, Any]:
        return self._impl._flag_risk(*args, **kwargs)

    def _reject_order(self, *args, **kwargs) -> Dict[str, Any]:
        return self._impl._reject_order(*args, **kwargs)

    def release_order_locks(self, sales_order_id: int,
                            reason: str = 'cancelled') -> List[int]:
        return self._impl.release_order_locks(sales_order_id, reason=reason)

    def _release_order_locks(self, sales_order_id: int,
                             reason: str = 'cancelled') -> List[int]:
        return self._impl._release_order_locks(sales_order_id, reason=reason)

    def release_hold(self, sales_order_id: int, actor: Any = None,
                     moment: Optional[str] = None) -> Dict[str, Any]:
        return self._impl.release_hold(
            sales_order_id, actor=actor, moment=moment)

    def _columns(self, table: str) -> set:
        return self._impl._columns(table)

    def _ensure_fulfillment_order(self, *args, **kwargs):
        return self._impl._ensure_fulfillment_order(*args, **kwargs)

    def _insert_fulfillment_line(self, *args, **kwargs):
        return self._impl._insert_fulfillment_line(*args, **kwargs)

    def plan_fulfillment(self, sales_order_id: int,
                         context: Optional[Dict[str, Any]] = None,
                         actor: Any = None, moment: Optional[str] = None
                         ) -> Dict[str, Any]:
        return self._impl.plan_fulfillment(
            sales_order_id, context=context, actor=actor, moment=moment)

    def review_stats(self, shop_id: Optional[int] = None) -> Dict[str, Any]:
        return self._impl.review_stats(shop_id=shop_id)
