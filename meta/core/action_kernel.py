# -*- coding: utf-8 -*-
"""[P3-1 2026-11-23] 动作执行内核（最小件）。

只收拢四类机械样板，不承载任何领域判断：

1. 目标 ID 解析（`id` / `<object>_id` / `source_doc_id` 的优先级）；
2. 用户上下文注入（原先 29 个服务文件各自 `_set_user_context`）；
3. 统一回执（成功 / 失败同一形状，供 HTTP 层直接输出）；
4. 事务与异常映射（领域异常 → 业务失败，未捕获异常 → 记录 trace 后转失败）。

阶段顺序固定：prepare（解析）→ execute（业务）→ receipt（回执）。
声明只能在各阶段内挂载，**不得新增或重排阶段**（见 spec-action-kernel-p3 §4.2）。
"""
from __future__ import annotations

import logging
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

logger = logging.getLogger(__name__)

#: 失败时未指定错误码的兜底码（与既有 action 响应用法一致）
DEFAULT_ERROR_CODE = 'action_handler_error'


class ActionFailure(Exception):
    """业务函数内主动短路：由 Kernel 转成失败回执，不触发异常日志。"""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass(frozen=True)
class ActionSpec:
    """动作执行所需的静态声明（来自 `action_runtime:`，运行期不修改）。"""

    action_ref: str
    object_type: Optional[str] = None
    id_params: Tuple[str, ...] = ()
    ok_message: str = ''
    #: 无（或无法解析）目标 ID 时的错误码；为空表示该动作不要求 ID
    missing_id_code: str = ''
    #: [P3-1b 2026-11-23] 'required' 时强制校验并消费确认令牌（spec §15）
    confirmation: str = 'none'

    def id_candidates(self) -> Tuple[str, ...]:
        """ID 取值顺序：显式声明优先，否则 `<object>_id` → `id` → `source_doc_id`。"""
        if self.id_params:
            return tuple(self.id_params)
        keys = []
        if self.object_type and self.object_type != '*':
            keys.append('{0}_id'.format(self.object_type))
        keys.extend(('id', 'source_doc_id'))
        return tuple(keys)


def resolve_target_id(params: Dict[str, Any], spec: ActionSpec) -> Any:
    """按声明顺序取目标 ID；全部缺失返回 None（不猜、不拼 SQL）。"""
    for key in spec.id_candidates():
        value = (params or {}).get(key)
        if value not in (None, ''):
            return value
    return None


def success(data: Any = None, message: Optional[str] = None, **extra: Any) -> Dict[str, Any]:
    """成功回执：`{success, data, message?, ...}`（与既有动作回执同形）。"""
    payload: Dict[str, Any] = {'success': True, 'data': data}
    if message:
        payload['message'] = message
    payload.update(extra)
    return payload


def failure(message: str, code: Optional[str] = None, **extra: Any) -> Dict[str, Any]:
    """失败回执：`{success:false, data:None, message, code, ...}`。

    错误码原样透传（若需映射到平台码表，由 HTTP 层统一处理），
    避免改变既有动作的对外错误码。
    """
    payload: Dict[str, Any] = {
        'success': False,
        'data': None,
        'message': message,
        'code': code or DEFAULT_ERROR_CODE,
    }
    payload.update(extra)
    return payload


def failure_from_exception(exc: BaseException, fallback: str = DEFAULT_ERROR_CODE,
                           **extra: Any) -> Dict[str, Any]:
    """异常 → 失败回执：优先取异常文本首个大写片段作为错误码。

    约定（各领域服务的历史口径）：`str(exc)` 形如 `CODE: 详情` 时，首段全大写
    且不含空格则视为错误码，否则回退 `fallback`。收拢原 20+ 个服务文件各自
    复刻的 `_fail(exc)` 推导逻辑，避免兜底码散落。
    """
    text = str(exc) or exc.__class__.__name__
    head = text.split(':', 1)[0].strip()
    code = head if head.isupper() and ' ' not in head else fallback
    payload = failure(text, code, **extra)
    # 历史 `_fail(exc)` 口径只有 success/message/code 三键，保持逐字节等价
    payload.pop('data', None)
    return payload


def created_id(result: Any, error_cls: type, code: str,
               message: str = 'BO 框架未回传新记录 id') -> Any:
    """[P8-B1] 从新建回执取新记录 id；缺失时抛调用方域错误。

    文案与错误码由调用方注入（各域历史口径不一），本函数只单点化取数逻辑。
    """
    data = getattr(result, 'data', None) or {}
    new_id = data.get('id') if isinstance(data, dict) else None
    if new_id is None:
        raise error_cls(message, code)
    return new_id


def inject_user_context(request_obj: Any = None) -> bool:
    """把当前请求用户写入 BO 框架上下文；无上下文时静默跳过。

    返回是否注入成功。可重复调用（幂等）。
    """
    try:
        from flask import request as flask_request

        from meta.core.bo_framework import bo_framework
        from meta.core.user_context import current_user as get_current_user

        current = get_current_user()
        if not current:
            return False
        req = request_obj or flask_request
        bo_framework.set_user_context(
            user_id=current.get('user_id'),
            user_name=current.get('display_name') or current.get('username', 'unknown'),
            ip_address=getattr(req, 'remote_addr', None),
        )
        return True
    except Exception as exc:  # noqa: BLE001 - 无请求上下文/无 Flask app 时忽略
        logger.debug('[action-kernel] 用户上下文注入跳过: %s', exc)
        return False


def _error_code(exc: BaseException, fallback: str) -> str:
    """领域异常的错误码约定：`rule` 优先，其次 `code`，最后兜底。"""
    for attr in ('rule', 'code', 'error_code'):
        value = getattr(exc, attr, None)
        if value:
            return str(value)
    return fallback


def consume_confirmation(params: Dict[str, Any], action_ref: str,
                         object_type: Optional[str], target_id: Any,
                         *, skip_without_context: bool = False,
                         forced: bool = False):
    """确认门禁的唯一实现。

    Returns:
        - ``None``：该动作不需要确认（或受信内部调用豁免）
        - ``str``：已消费的令牌
        - ``dict``：失败回执（fail-closed，调用方直接返回）

    是否需要确认以 registry（BO YAML 声明）为唯一真源；``forced=True`` 仅供
    ActionSpec 收紧使用。``skip_without_context=True`` 时，无请求上下文视为
    受信内部调用（handler 直调 / 任务链）直接放行——HTTP 路径永远有上下文。
    """
    required = forced
    if not required:
        try:
            from meta.core.bo_action_registry import bo_action_registry
            meta = bo_action_registry.get(action_ref)
            required = bool(meta is not None and meta.confirmation == 'required')
        except Exception:  # noqa: BLE001 - 注册表不可用时不据此加门禁
            required = False
    if not required:
        return None

    from meta.core.user_context import current_user as get_current_user
    from meta.services.confirmation_token_service import (
        CODE_REQUIRED, CODE_UNAVAILABLE, ConfirmationError, consume,
    )

    # `current_user()` 在无上下文时返回 None（不再抛 RuntimeError），
    # 因此受信内部调用的判据必须是「无请求上下文」本身。
    if skip_without_context:
        try:
            from flask import has_request_context
            in_request = has_request_context()
        except Exception:  # noqa: BLE001 - flask 不可用视为无上下文
            in_request = False
        if not in_request:
            return None

    try:
        user = get_current_user() or {}
    except RuntimeError:
        if skip_without_context:
            return None
        user = {}
    user_id = user.get('user_id')
    if not user_id:
        return failure('未登录用户不能执行需要确认的动作', CODE_REQUIRED)

    digest_params = {k: v for k, v in params.items() if k != 'confirm_token'}
    try:
        consume(token=params.get('confirm_token'), action_ref=action_ref,
                user_id=user_id, target_type=object_type,
                target_id=target_id, params=digest_params)
    except ConfirmationError as exc:
        return failure(exc.message, exc.code)
    except Exception:  # noqa: BLE001 - 令牌库异常时拒绝执行，不放行
        logger.exception('[action-kernel] 确认令牌校验失败')
        return failure('确认校验暂不可用', CODE_UNAVAILABLE)
    return params.get('confirm_token')


def _consume_confirmation(params: Dict[str, Any], spec: ActionSpec, target_id: Any):
    """Kernel 内部包装：ActionSpec 可收紧（不能放宽）声明。"""
    return consume_confirmation(
        params, spec.action_ref, spec.object_type, target_id,
        forced=spec.confirmation == 'required')


def release_confirmation(token: Optional[str]) -> None:
    """业务未完成时释放令牌（补偿）；失败仅告警，令牌最迟随 TTL 失效。"""
    if not token:
        return
    try:
        from meta.core.user_context import current_user as get_current_user
        from meta.services.confirmation_token_service import release

        user = get_current_user() or {}
        release(token, user.get('user_id'))
    except Exception:  # noqa: BLE001 - 补偿失败不改变动作结果
        logger.warning('[action-kernel] 确认令牌释放失败，等待过期清理: %s', token)


def run(
    spec: ActionSpec,
    params: Dict[str, Any],
    business_fn: Callable[[Any], Any],
    *,
    transaction: Optional[Callable[[], Any]] = None,
    domain_errors: Iterable[type] = (),
    missing_id_message: str = '缺少目标对象 ID',
    unexpected_code: str = DEFAULT_ERROR_CODE,
    domain_code: str = DEFAULT_ERROR_CODE,
    ok_message_builder: Optional[Callable[[Any], str]] = None,
) -> Dict[str, Any]:
    """执行一个动作，返回统一回执。

    Args:
        spec: 动作静态声明（ID 声明 / 成功消息 / 缺 ID 错误码）。
        params: 入参；按 `spec.id_candidates()` 解析目标 ID。
        business_fn: 业务函数，接收解析后的目标 ID；ID 解析为空时接收 None。
        transaction: 事务上下文工厂（返回 contextmanager）；None 时不包事务，
            由业务函数自持（如红冲编排）。
        domain_errors: 需要映射为业务失败的异常类型；其 `rule`/`code` 作为错误码。
        missing_id_message: 目标 ID 缺失时的提示文案。

    Returns:
        `{success: bool, data, message?, code?}`，不抛异常（除 BaseException）。
    """
    params = params or {}
    target_id = resolve_target_id(params, spec)

    if spec.missing_id_code and target_id is None:
        return failure(missing_id_message, spec.missing_id_code)

    # 确认门禁：无需确认时返回 None；已消费则记下令牌用于失败补偿
    guard = _consume_confirmation(params, spec, target_id)
    if isinstance(guard, dict):
        return guard
    confirm_token = guard

    inject_user_context()

    try:
        with (transaction() if transaction else nullcontext()):
            data = business_fn(target_id)
    except ActionFailure as exc:
        release_confirmation(confirm_token)
        return failure(exc.message, exc.code)
    except tuple(domain_errors) as exc:  # type: ignore[misc]
        release_confirmation(confirm_token)
        return failure(str(exc) or '业务校验失败', _error_code(exc, domain_code))
    except Exception as exc:  # noqa: BLE001 - 未捕获异常统一转失败，避免 500
        logger.exception('[action-kernel] %s 执行失败', spec.action_ref)
        release_confirmation(confirm_token)
        return failure(str(exc), _error_code(exc, unexpected_code))

    # 业务返回失败回执（未抛异常）同样视为未完成，释放令牌
    if isinstance(data, dict) and data.get('success') is False:
        release_confirmation(confirm_token)
        return data

    message = spec.ok_message or None
    if ok_message_builder is not None:
        try:
            message = ok_message_builder(data) or message
        except Exception:  # noqa: BLE001 - 消息格式化失败不影响动作结果
            logger.debug('[action-kernel] ok_message_builder 失败', exc_info=True)
    return success(data, message)
