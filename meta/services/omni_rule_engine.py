# -*- coding: utf-8 -*-
"""全渠道 O2 规则引擎门面（DSL 白名单/动作注册/命中日志）。

底层求值复用 omni_policy_service.OmniPolicyService.evaluate_rules（§4.6 唯一实现），
本模块提供动作执行器注册表与"评估并执行"编排，供 O2/O3/B2C 复用。
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from meta.core.omni_rules_dsl import ACTION_WHITELIST
from meta.services.omni_common import OmniError, as_int
from meta.services.omni_policy_service import OmniPolicyService

_DEFAULT_HANDLERS: Dict[str, Callable[..., Any]] = {}


def register_action_handler(action_type: str,
                            handler: Callable[..., Any]) -> None:
    if not action_type:
        raise ValueError('action_type required')
    _DEFAULT_HANDLERS[action_type] = handler


def get_action_handler(action_type: str) -> Optional[Callable[..., Any]]:
    return _DEFAULT_HANDLERS.get(action_type)


def registered_actions() -> List[str]:
    return sorted(_DEFAULT_HANDLERS.keys())


def _noop_handler(params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    return {'handled': True, 'params': params}


for _rule_type, _actions in ACTION_WHITELIST.items():
    for _action_type in _actions:
        _DEFAULT_HANDLERS.setdefault(_action_type, _noop_handler)


class OmniRuleEngine:
    """规则评估 + 动作执行 + 命中留痕（幂等）。"""

    def __init__(self, data_source):
        self.ds = data_source
        self.policy = OmniPolicyService(data_source)

    def validate_rule(self, rule_type: str, condition: Any, action: Any) -> None:
        self.policy.validate_rule_payload(rule_type, condition, action)

    def evaluate(self, rule_type: str, context: Dict[str, Any],
                 channel: str = 'all', shop_id: Optional[int] = None,
                 biz_object_type: str = 'sales_order',
                 biz_object_id: Any = 0, biz_line_id: Any = None,
                 trace_key: str = None, persist: bool = True,
                 at: Any = None) -> Dict[str, Any]:
        return self.policy.evaluate_rules(
            rule_type=rule_type, context=context, channel=channel,
            shop_id=shop_id, biz_object_type=biz_object_type,
            biz_object_id=biz_object_id, biz_line_id=biz_line_id,
            trace_key=trace_key, persist=persist, at=at)

    def evaluate_and_execute(self, rule_type: str, context: Dict[str, Any],
                             **kwargs) -> Dict[str, Any]:
        result = self.evaluate(rule_type, context, **kwargs)
        executed: List[Dict[str, Any]] = []
        for hit in result.get('hits', []):
            action = hit.get('action') or {}
            action_type = str(action.get('type') or '')
            handler = get_action_handler(action_type)
            if handler is None:
                raise OmniError('RULE_ACTION_HANDLER_MISSING',
                                '动作执行器未注册: %s' % action_type,
                                {'action_type': action_type})
            params = action.get('params') or {}
            output = handler(params, context)
            executed.append({
                'rule_id': hit.get('rule_id'),
                'rule_version': hit.get('rule_version'),
                'action_type': action_type,
                'params': params,
                'output': output,
            })
        result['executed_actions'] = executed
        return result
