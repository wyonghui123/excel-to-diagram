# -*- coding: utf-8 -*-
"""平台适配 SPI 注册表（共享基础设施；B2C P0 / D-E16）。

业务服务（含全渠道 omni_order_flow_service）只通过注册表获取适配器，
禁止平台分支硬编码；已发布适配包在首次取用时按需加载，避免 omni_* 模块级
导入 channel_* 适配包。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

_ADAPTERS: Dict[str, Any] = {}
_BUILTINS_LOADED = False

#: 能力声明默认值（未声明的平台一律视为不具备该能力，服务层降级可见）
DEFAULT_CAPABILITIES: Dict[str, bool] = {
    'waybill': False,
    'shipment_feedback': False,
    'shipment_info_upload_required': False,
    'tracking': False,
    'privacy_number_refresh': False,
    'return_label': False,
    'pickup_feedback': False,
    'inventory_push': False,
    'cancel_feedback': False,
}


class ChannelAdapterBase:
    """平台适配 SPI 契约（一平台一实现）。"""

    channel_code = ''

    def capabilities(self) -> Dict[str, Any]:
        """平台能力声明（取号/回传/轨迹/隐私号续期/发货信息上传等）。"""
        return dict(DEFAULT_CAPABILITIES)

    def authorize_url(self, state: str) -> str:
        raise NotImplementedError

    def verify_signature(self, payload: bytes, headers: Dict[str, str],
                         secret: str = '') -> bool:
        raise NotImplementedError

    def get_shop_info(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError

    def parse_event(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError

    def parse_order(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError

    def decrypt_address(self, cipher_ref: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def pull_orders(self, config: Dict[str, Any]) -> list:
        return []

    def push_inventory(self, config: Dict[str, Any], items: list) -> Dict[str, Any]:
        return {'accepted': len(items), 'failed': 0}

    def get_waybill(self, config: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError

    def get_return_label(self, config: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError

    def submit_after_sale_evidence(self, config: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError

    def upload_invoice(self, config: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError

    def refresh_privacy_number(self, config: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError

    def notify_shipment(self, config: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        """发货回传（订单号/面单号/承运商/包裹明细），需按 shipment_no 幂等。"""
        raise NotImplementedError

    def notify_pickup_completed(self, config: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        """自提完成回传（核销码/提货点/时间），需按 pickup_id 幂等。"""
        raise NotImplementedError

    def upload_shipment_info(self, config: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        """需上传发货信息的平台（如微信）在发货前补充发货信息。"""
        raise NotImplementedError

    def query_tracking(self, config: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        """轨迹查询：返回 accepted / status / events / last_event_at。"""
        raise NotImplementedError

    def notify_order_cancel(self, config: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        """订单取消回传平台（需按 sales_order_id / external_order_no 幂等）。"""
        raise NotImplementedError


def _ensure_builtins() -> None:
    """首次取用时加载已发布适配包（P0: taobao），避免模块级循环依赖。"""
    global _BUILTINS_LOADED
    if _BUILTINS_LOADED:
        return
    _BUILTINS_LOADED = True
    try:
        from meta.services import channel_adapters as _channel_adapters  # noqa: F401
    except Exception:  # noqa: BLE001 - 适配包加载失败不阻断其它平台
        pass


def register_adapter(adapter: Any) -> None:
    code = str(getattr(adapter, 'channel_code', '') or '')
    if not code:
        raise ValueError('adapter.channel_code required')
    _ADAPTERS[code] = adapter


def unregister_adapter(code: str) -> None:
    _ADAPTERS.pop(code, None)


def get_adapter(channel_code: str) -> Any:
    _ensure_builtins()
    return _ADAPTERS.get(str(channel_code or ''))


def has_adapter(channel_code: str) -> bool:
    return bool(get_adapter(channel_code))


def registered_codes() -> list:
    _ensure_builtins()
    return sorted(_ADAPTERS.keys())


def clear_adapters() -> None:
    _ADAPTERS.clear()
