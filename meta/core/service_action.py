# -*- coding: utf-8 -*-
"""[P4-6 2026-11-24] service 调用型动作执行器（spec-bo-generalization §16.2.2）。

把「取 id → 实例化服务 → 调方法 → 翻译异常 → 回执」的 handler 样板收敛为声明：

    action_runtime:
      - action_ref: inventory_issue.submit
        service: "meta.services.inventory_issue_service:InventoryIssueService"
        method: submit
        arg_map: {issue_id: "{id}", actor: "{actor}"}
        error_map: {ISSUE_STATE_INVALID: ISSUE_STATE_INVALID}
        success_message: "领料出库单 {issue_no} 已提交"

纪律：
- 只做机械转发，不承载领域判断、不开事务、不做补偿；
- 参数只按 ``arg_map`` 白名单映射，不透传整个 params；
- 领域异常按 ``rule``/``code``/``error_code`` 透传，未命中映射则原样抛出
  （由 registry 统一兜底，避免静默吞错）。
"""
from __future__ import annotations

import importlib
import inspect
import re
from typing import Any, Callable, Dict, Optional, Tuple

from meta.core.action_kernel import (
    ActionSpec,
    failure,
    inject_user_context,
    resolve_target_id,
    success,
)

_PLACEHOLDER_RE = re.compile(r'\{([A-Za-z_][A-Za-z0-9_.]*)\}')
_ACTOR_KEYS = ('actor', 'user_id', 'operator', 'created_by')
_RESULT_KEY_RE = re.compile(r'\{([A-Za-z_][A-Za-z0-9_]*)\}')


def make_handler(object_type: Optional[str], action_ref: str,
                 spec: Dict[str, Any]) -> Callable[..., Dict[str, Any]]:
    """把声明编译成 ``(params, context) -> dict`` 的 handler（供注册表使用）。"""

    def handler(params: Dict[str, Any],
                context: Any = None) -> Dict[str, Any]:
        return invoke(params, context, action_ref=action_ref,
                      object_type=object_type, spec=spec)

    handler.__name__ = 'service_action_{0}'.format(
        (action_ref or 'anonymous').replace('.', '_'))
    return handler


def invoke(params: Dict[str, Any], context: Any = None, *,
           action_ref: str = '', object_type: Optional[str] = None,
           spec: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """执行一次 service 调用型动作。"""
    spec = spec or {}
    params = params if isinstance(params, dict) else {}

    inject_user_context()

    action_spec = ActionSpec(action_ref=action_ref,
                             object_type=object_type or '')
    target_id = resolve_target_id(params, action_spec)

    args, missing = _build_args(spec.get('arg_map') or {}, params,
                                context, target_id)
    if missing:
        return failure('缺少目标 ID', 'INVALID_ARGUMENT')

    try:
        service = _instantiate(str(spec.get('service') or ''))
        result = getattr(service, str(spec.get('method') or ''))(**args)
    except Exception as exc:  # noqa: BLE001 - 按领域码翻译，未命中重抛
        code = _mapped_code(exc, spec.get('error_map') or {})
        if not code:
            raise
        return failure(str(exc), code)

    message = _render_message(spec.get('success_message'), result)
    return success(result, message=message)


def _instantiate(service_ref: str) -> Any:
    """``module:Class`` → 实例；构造器需要数据源时自动注入。"""
    module_path, sep, attr = service_ref.partition(':')
    if not sep or not module_path or not attr:
        raise ValueError('service 必须写成 module:Class，实际 {0!r}'.format(service_ref))
    module = importlib.import_module(module_path)
    factory = getattr(module, attr)
    if not callable(factory):
        raise TypeError('service 不可调用 {0}'.format(service_ref))

    if _requires_data_source(factory):
        from meta.services.action_audit import resolve_action_data_source

        data_source = resolve_action_data_source()
        if data_source is None:
            raise RuntimeError('service 需要数据源，但当前无可用数据源')
        return factory(data_source)
    return factory()


def _requires_data_source(factory: Any) -> bool:
    try:
        signature = inspect.signature(factory)
    except (TypeError, ValueError):
        return False
    for parameter in signature.parameters.values():
        if parameter.kind not in (parameter.POSITIONAL_ONLY,
                                  parameter.POSITIONAL_OR_KEYWORD):
            continue
        if parameter.default is parameter.empty:
            return True
    return False


def _build_args(arg_map: Dict[str, Any], params: Dict[str, Any],
                context: Any, target_id: Any) -> Tuple[Dict[str, Any], bool]:
    """按白名单组装 kwargs；``{id}`` 无值时返回 missing=True。"""
    ctx = context if isinstance(context, dict) else {}
    user = ctx.get('user') if isinstance(ctx.get('user'), dict) else {}
    actor = _first(params, _ACTOR_KEYS)
    if actor in (None, ''):
        actor = _first(user, ('user_id', 'id', 'username'))
    if actor in (None, ''):
        actor = ctx.get('user_id') or ctx.get('user_name')

    built: Dict[str, Any] = {}
    for name, template in arg_map.items():
        value, found = _resolve(template, params, ctx, actor, target_id)
        if not found:
            return {}, True
        built[str(name)] = value
    return built, False


def _resolve(template: Any, params: Dict[str, Any], ctx: Dict[str, Any],
             actor: Any, target_id: Any) -> Tuple[Any, bool]:
    if not isinstance(template, str):
        return template, True
    match = _PLACEHOLDER_RE.fullmatch(template.strip())
    if not match:
        return template, True
    token = match.group(1)
    if token == 'id':
        return target_id, target_id not in (None, '')
    if token == 'actor':
        return actor, True
    if token == 'run_as':
        return ctx.get('user_id') or actor, True
    if token.startswith('params.'):
        return params.get(token[len('params.'):]), True
    raise ValueError('未支持的占位符 {{{0}}}'.format(token))


def _first(source: Dict[str, Any], keys) -> Any:
    if not isinstance(source, dict):
        return None
    for key in keys:
        value = source.get(key)
        if value not in (None, ''):
            return value
    return None


def _mapped_code(exc: BaseException, error_map: Dict[str, Any]) -> str:
    for attr in ('rule', 'code', 'error_code'):
        raw = getattr(exc, attr, None)
        if not raw:
            continue
        code = str(raw)
        mapped = error_map.get(code)
        return str(mapped) if mapped else code
    return ''


def _render_message(template: Any, result: Any) -> Optional[str]:
    if not isinstance(template, str) or not template.strip():
        return None
    if not isinstance(result, dict):
        return template

    def replace(match):
        return str(result.get(match.group(1), ''))

    return _RESULT_KEY_RE.sub(replace, template)
