# -*- coding: utf-8 -*-
"""[P2-M1 2026-11-22] 动作运行期声明加载器。

BO YAML 顶层 ``action_runtime:`` 声明动作的运行期元数据，代码只保留 handler 逻辑：

    action_runtime:
      - action_ref: receipt.post
        handler: meta.services.receipt_actions:post_handler
        description: 收货单过账
        permission: receipt:post
        governance: audit
        idempotent: true
        input_schema: {...}

为什么不用 ``actions[]`` 的嵌套子块：``actions[]`` 是前端按钮的驱动源，
在其中补全未声明的动作会凭空生成按钮；``action_runtime`` 只服务后端注册表。

读取方式刻意用 ``yaml.safe_load`` 而非 ``yaml_loader``：后者产出 MetaObject 会
丢弃未建模的键，导致本声明的字段被静默忽略。解析器统一走 yaml_compat
（libyaml/CSafeLoader）：纯 Python SafeLoader 解析本目录实测约 6.5s，C 版约 0.5s。
"""
from __future__ import annotations

import functools
import importlib
import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from meta.core import yaml_compat as yaml

logger = logging.getLogger(__name__)

#: 声明目录（与 yaml_loader.get_yaml_schema_dir 同源，直接推导避免重依赖导入）
SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'

#: [DTBO-13] 平台级 Action 声明（不属于任何 BO 对象，object_type 缺省 '*'）
CONFIG_DIR = Path(__file__).resolve().parents[1] / 'config'
PLATFORM_ACTIONS_PATH = CONFIG_DIR / 'platform_actions.yaml'
PLATFORM_CONFIG_KEYS = frozenset({'version', 'spec', 'actions'})

#: 单个声明项允许的键；写错键在加载期即报错，而不是静默忽略。
ALLOWED_ITEM_KEYS = frozenset({
    'action_ref', 'handler', 'description', 'object_type', 'category',
    'permission', 'governance', 'org_scope', 'operation_type',
    'requires_auth', 'requires_admin', 'idempotent', 'async_supported',
    'visibility', 'cacheable', 'cache_ttl', 'preconditions',
    'input_schema', 'output_schema', 'input_schema_ref', 'output_schema_ref',
    # [P3-1 2026-11-23] 执行策略（见 spec-action-kernel-p3 §13.1）
    'side_effect', 'confirmation', 'rate_limit', 'timeout_ms', 'exposure',
    # [P4-2 2026-11-23] 带 handler 的动作必须说明为何不能通用执行（spec §4）
    'reason',
    # [P4-5a 2026-11-23] 前端刷新/提示声明（成功回执注入，见 _wrap_with_ui_hints）
    'ui_hints',
    # [G-A 2026-11-24] 审批推进声明（无 handler 时由 generic_action 承接）
    'approval_status', 'approval_only', 'approval_from',
    'approver_field', 'decided_at_field',
    # [G-B 2026-11-24] 字面入参映射 / 审批动作前置状态（承接 decision 模块）
    'copy_fields', 'require_status',
    # [G-B2 2026-11-24] 经 BO 框架推进状态（守卫在服务层的对象）
    'framework_update', 'bo_status',
    # [P4-6 2026-11-24] service 调用型动作（无 handler，由 service_action 承接）
    'service', 'method', 'arg_map', 'error_map', 'success_message',
})

#: 审批状态投影取值域（与 approval_status 列口径一致）
APPROVAL_STATUSES = frozenset({
    'not_required', 'pending', 'approved', 'rejected',
})

#: 审批推进相关键（只影响通用执行器，不进入 registry 元数据）
APPROVAL_KEYS = (
    'approval_status', 'approval_only', 'approval_from',
    'approver_field', 'decided_at_field',
    'copy_fields', 'require_status',
    'framework_update', 'bo_status',
)

#: service 调用型声明的键（只影响内置执行器，不进入 registry 元数据）
SERVICE_KEYS = (
    'service', 'method', 'arg_map', 'error_map', 'success_message',
)

#: arg_map 值中允许的占位符（其余占位符在加载期报错）
ARG_PLACEHOLDERS = frozenset({'id', 'actor', 'run_as'})
_ARG_PLACEHOLDER_RE = re.compile(r'\{([A-Za-z_][A-Za-z0-9_.]*)\}')


def _validate_service(item: Dict[str, Any], where: str,
                      handler_ref: str) -> None:
    """校验 service 调用型声明；非法组合在加载期报错而非运行期 500。"""
    service = item.get('service')
    method = item.get('method')
    if service is None and method is None:
        return
    if handler_ref:
        raise DeclarationError('{0}: handler 与 service 只能二选一'.format(where))
    if not isinstance(service, str) or ':' not in service:
        raise DeclarationError('{0}: service 必须写成 module:Class'.format(where))
    module_path, _, attr = service.partition(':')
    if not module_path.strip() or not attr.strip():
        raise DeclarationError('{0}: service 必须写成 module:Class'.format(where))
    if not isinstance(method, str) or not re.match(
            r'^[A-Za-z][A-Za-z0-9_]*$', method):
        raise DeclarationError('{0}: method 非法 {1!r}'.format(where, method))

    arg_map = item.get('arg_map')
    if arg_map is not None:
        if not isinstance(arg_map, dict) or not arg_map:
            raise DeclarationError('{0}: arg_map 必须是非空映射'.format(where))
        for param, template in arg_map.items():
            if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', str(param)):
                raise DeclarationError(
                    '{0}: arg_map 键必须是合法参数名 {1!r}'.format(where, param))
            if not isinstance(template, str):
                raise DeclarationError(
                    '{0}: arg_map[{1}] 必须是字符串占位符或字面量'.format(where, param))
            for token in _ARG_PLACEHOLDER_RE.findall(template):
                if token in ARG_PLACEHOLDERS:
                    continue
                if token.startswith('params.') and len(token) > len('params.'):
                    continue
                raise DeclarationError(
                    '{0}: arg_map[{1}] 含未支持占位符 {{{2}}}'.format(
                        where, param, token))

    error_map = item.get('error_map')
    if error_map is not None:
        if not isinstance(error_map, dict) or not error_map:
            raise DeclarationError('{0}: error_map 必须是非空映射'.format(where))
        for key, value in error_map.items():
            if (not isinstance(key, str) or not isinstance(value, str)
                    or not key.strip() or not value.strip()):
                raise DeclarationError(
                    '{0}: error_map 必须是「错误码 → 错误码」映射'.format(where))

    success_message = item.get('success_message')
    if success_message is not None and (
            not isinstance(success_message, str)
            or not success_message.strip()):
        raise DeclarationError(
            '{0}: success_message 必须是非空字符串'.format(where))


def _validate_approval(kwargs: Dict[str, Any], where: str) -> None:
    """校验审批推进声明（[G-A]）；非法声明在加载期报错。"""
    status = kwargs.get('approval_status')
    if status is not None and status not in APPROVAL_STATUSES:
        raise DeclarationError('{0}: approval_status 取值必须是 {1}'.format(
            where, '/'.join(sorted(APPROVAL_STATUSES))))

    approval_from = kwargs.get('approval_from')
    if approval_from is not None and approval_from not in APPROVAL_STATUSES:
        raise DeclarationError('{0}: approval_from 取值必须是 {1}'.format(
            where, '/'.join(sorted(APPROVAL_STATUSES))))

    approval_only = kwargs.get('approval_only')
    if approval_only is not None and not isinstance(approval_only, bool):
        raise DeclarationError('{0}: approval_only 必须是布尔值'.format(where))
    if approval_only and status is None:
        raise DeclarationError(
            '{0}: approval_only 必须同时声明 approval_status'.format(where))

    for key in ('approver_field', 'decided_at_field'):
        value = kwargs.get(key)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise DeclarationError('{0}: {1} 必须是非空字符串'.format(where, key))

    copy_fields = kwargs.get('copy_fields')
    if copy_fields is not None:
        if not isinstance(copy_fields, dict) or not copy_fields:
            raise DeclarationError(
                '{0}: copy_fields 必须是非空映射（列名 → 入参键）'.format(where))
        for target, source in copy_fields.items():
            if not isinstance(target, str) or not target.strip():
                raise DeclarationError(
                    '{0}: copy_fields 的列名必须是非空字符串'.format(where))
            if not isinstance(source, str) or not source.strip():
                raise DeclarationError(
                    '{0}: copy_fields[{1}] 的入参键必须是非空字符串'.format(
                        where, target))

    require_status = kwargs.get('require_status')
    if require_status is not None:
        values = [require_status] if isinstance(require_status, str) else require_status
        if (not isinstance(values, (list, tuple)) or not values
                or any(not isinstance(item, str) or not item.strip()
                       for item in values)):
            raise DeclarationError(
                '{0}: require_status 必须是非空字符串列表'.format(where))

    framework_update = kwargs.get('framework_update')
    if framework_update is not None and not isinstance(framework_update, bool):
        raise DeclarationError('{0}: framework_update 必须是布尔值'.format(where))
    bo_status = kwargs.get('bo_status')
    if bo_status is not None and (not isinstance(bo_status, str)
                                  or not bo_status.strip()):
        raise DeclarationError('{0}: bo_status 必须是非空字符串'.format(where))
    if framework_update and bo_status is None:
        raise DeclarationError(
            '{0}: framework_update 必须同时声明 bo_status'.format(where))
    if framework_update and approval_only:
        raise DeclarationError(
            '{0}: framework_update 与 approval_only 不能同时声明'.format(where))


#: ui_hints.refresh 允许的刷新面（前端统一术语，新增面须同步前端消费方）
UI_HINTS_REFRESH_TARGETS = frozenset({
    'header', 'lines', 'list', 'detail', 'tasks',
})

#: 执行策略字段的取值域（声明期校验，不依赖 handler）
SIDE_EFFECTS = frozenset({'read_only', 'write', 'destructive'})
CONFIRMATIONS = frozenset({'none', 'required'})
EXPOSURES = frozenset({'ui', 'agent', 'webhook'})
RATE_LIMIT_SCOPES = frozenset({'user', 'tenant', 'global'})


def _validate_policy(kwargs: Dict[str, Any], where: str) -> None:
    """校验执行策略字段的形状；非法值在加载期报错而非运行期静默失效。"""
    side_effect = kwargs.get('side_effect')
    if side_effect is not None and side_effect not in SIDE_EFFECTS:
        raise DeclarationError('{0}: side_effect 取值必须是 {1}'.format(
            where, '/'.join(sorted(SIDE_EFFECTS))))

    confirmation = kwargs.get('confirmation')
    if confirmation is not None and confirmation not in CONFIRMATIONS:
        raise DeclarationError('{0}: confirmation 取值必须是 {1}'.format(
            where, '/'.join(sorted(CONFIRMATIONS))))

    rate_limit = kwargs.get('rate_limit')
    if rate_limit is not None:
        if not isinstance(rate_limit, dict):
            raise DeclarationError('{0}: rate_limit 必须是映射'.format(where))
        per_minute = rate_limit.get('per_minute')
        if not isinstance(per_minute, int) or isinstance(per_minute, bool) or per_minute <= 0:
            raise DeclarationError('{0}: rate_limit.per_minute 必须是正整数'.format(where))
        scope = rate_limit.get('scope', 'user')
        if scope not in RATE_LIMIT_SCOPES:
            raise DeclarationError('{0}: rate_limit.scope 必须是 {1}'.format(
                where, '/'.join(sorted(RATE_LIMIT_SCOPES))))

    timeout_ms = kwargs.get('timeout_ms')
    if timeout_ms is not None and (
            not isinstance(timeout_ms, int) or isinstance(timeout_ms, bool) or timeout_ms <= 0):
        raise DeclarationError('{0}: timeout_ms 必须是正整数'.format(where))

    exposure = kwargs.get('exposure')
    if exposure is not None:
        if not isinstance(exposure, list) or not exposure:
            raise DeclarationError('{0}: exposure 必须是非空列表'.format(where))
        unknown = set(exposure) - EXPOSURES
        if unknown:
            raise DeclarationError('{0}: exposure 含未知面 {1}'.format(
                where, ', '.join(sorted(unknown))))


def _validate_ui_hints(kwargs: Dict[str, Any], where: str) -> None:
    """校验 ui_hints 形状（[P4-5a] T9）；非法声明在加载期报错。"""
    hints = kwargs.get('ui_hints')
    if hints is None:
        return
    if not isinstance(hints, dict):
        raise DeclarationError('{0}: ui_hints 必须是映射'.format(where))

    unknown = set(hints) - {'refresh', 'toast'}
    if unknown:
        raise DeclarationError('{0}: ui_hints 含未知键 {1}'.format(
            where, ', '.join(sorted(unknown))))

    refresh = hints.get('refresh')
    if refresh is not None:
        if not isinstance(refresh, list) or not refresh:
            raise DeclarationError('{0}: ui_hints.refresh 必须是非空列表'.format(where))
        invalid = [item for item in refresh if item not in UI_HINTS_REFRESH_TARGETS]
        if invalid:
            raise DeclarationError('{0}: ui_hints.refresh 含未知刷新面 {1}'.format(
                where, ', '.join(str(item) for item in invalid)))

    toast = hints.get('toast')
    if toast is not None:
        if not isinstance(toast, str) or not toast.strip():
            raise DeclarationError('{0}: ui_hints.toast 必须是非空字符串'.format(where))
        if len(toast) > 100:
            raise DeclarationError('{0}: ui_hints.toast 长度不得超过 100'.format(where))


def _wrap_with_ui_hints(handler, hints: Dict[str, Any]):
    """成功回执的 ``data`` 注入 ui_hints；失败回执保持原样。"""

    @functools.wraps(handler)
    def wrapped(params, context=None):
        result = handler(params, context)
        if not isinstance(result, dict) or not result.get('success'):
            return result
        data = result.get('data')
        if isinstance(data, dict):
            return dict(result, data=dict(data, ui_hints=hints))
        if data is None:
            return dict(result, data={'ui_hints': hints})
        return result

    return wrapped


class DeclarationError(ValueError):
    """动作运行期声明非法（缺键 / 重复 / 未知键 / handler 不可用）。"""


@dataclass(frozen=True)
class ActionRuntimeDeclaration:
    """一条动作运行期声明。

    `handler_ref` 为空 = 通用执行器接管（[P4-2] 无 handler 的纯声明动作）。
    """

    action_ref: str
    handler_ref: Optional[str]
    object_type: str
    kwargs: Dict[str, Any]
    source: str
    reason: str = ''

    @property
    def is_service(self) -> bool:
        """service 调用型声明（[P4-6] 无 handler，由 service_action 承接）。"""
        return not self.handler_ref and bool(self.kwargs.get('service'))

    @property
    def is_generic(self) -> bool:
        return not self.handler_ref and not self.is_service

    @property
    def ui_hints(self) -> Dict[str, Any]:
        """前端刷新/提示声明（[P4-5a] T9）；未声明返回空字典。"""
        return self.kwargs.get('ui_hints') or {}

    def generic_options(self) -> Dict[str, Any]:
        """通用执行器专用声明（[G-A] 审批推进）；未声明返回空字典。"""
        return {key: self.kwargs[key] for key in APPROVAL_KEYS
                if key in self.kwargs}

    def service_spec(self) -> Dict[str, Any]:
        """service 调用型声明（[P4-6]）；未声明返回空字典。"""
        return {key: self.kwargs[key] for key in SERVICE_KEYS
                if key in self.kwargs}

    def register_into(self, registry) -> None:
        """按声明注册到给定 registry（handler 此处才真正导入）。"""
        if self.is_service:
            from meta.core.service_action import make_handler

            handler = make_handler(self.object_type, self.action_ref,
                                   self.service_spec())
        elif self.is_generic:
            from meta.core.generic_action import make_handler

            handler = make_handler(self.object_type, self.action_name(),
                                   options=self.generic_options())
        else:
            handler = resolve_handler(self.handler_ref)
        hints = self.ui_hints
        if hints:
            handler = _wrap_with_ui_hints(handler, hints)
        kwargs = dict(self.kwargs)
        # ui_hints / 审批推进 / service 声明只影响回执与执行器，不进入注册表元数据
        kwargs.pop('ui_hints', None)
        for key in APPROVAL_KEYS:
            kwargs.pop(key, None)
        for key in SERVICE_KEYS:
            kwargs.pop(key, None)
        registry.register(
            self.action_ref,
            handler,
            object_type=self.object_type,
            **kwargs
        )

    def action_name(self) -> str:
        """action_ref 去掉对象前缀后的动作名（`delivery.release` → `release`）。"""
        prefix = self.object_type + '.'
        if self.action_ref.startswith(prefix):
            return self.action_ref[len(prefix):]
        return self.action_ref.rsplit('.', 1)[-1]


def _read_text_with_retry(path: Path) -> str:
    """读取 YAML 文本；Windows 上偶发占用（AV/索引）时重试，仍失败必须抛错。"""
    last_error: Optional[OSError] = None
    for attempt in range(3):
        try:
            return path.read_text(encoding='utf-8')
        except OSError as exc:  # noqa: PERF203 - 极少数重试
            last_error = exc
            if attempt < 2:
                time.sleep(0.02)
    raise last_error


def _iter_declarations(schema_dir: Path) -> Iterator[Tuple[str, str, list]]:
    """按文件名升序产出 (文件名, 对象 id, action_runtime 列表)。"""
    for path in sorted(schema_dir.glob('*.yaml'), key=lambda p: p.name):
        text = _read_text_with_retry(path)
        if not text:
            continue
        if 'action_runtime' not in text:
            continue
        data = yaml.safe_load(text) or {}
        if not isinstance(data, dict):
            continue
        object_id = data.get('id')
        items = data.get('action_runtime') or []
        if not object_id or not isinstance(items, list):
            # 缺 id 的文件不是对象定义（如 hierarchies.yaml / 模板），直接跳过
            continue
        yield path.name, str(object_id), items


def _load_schema_ref(base: Path, ref: str) -> Dict[str, Any]:
    """加载外置 schema（相对 schema 目录的 JSON），避免 YAML 内重复大块 schema。"""
    path = (base / ref).resolve()
    try:
        with path.open('r', encoding='utf-8') as handle:
            schema = json.load(handle)
    except (OSError, ValueError) as exc:
        raise DeclarationError('schema 引用加载失败 {0}: {1}'.format(ref, exc))
    if not isinstance(schema, dict):
        raise DeclarationError('schema 引用必须是 JSON 对象 {0}'.format(ref))
    return schema


def _declaration_from_item(
        item: Any, where: str, *, label: str, default_object_type: str,
        base: Path, seen: Dict[str, str]) -> ActionRuntimeDeclaration:
    """把单条声明映射校验并归一为 ActionRuntimeDeclaration。"""
    if not isinstance(item, dict):
        raise DeclarationError('{0}: {1}必须是映射'.format(where, label))

    unknown = set(item) - ALLOWED_ITEM_KEYS
    if unknown:
        raise DeclarationError('{0}: 未知键 {1}'.format(
            where, ', '.join(sorted(unknown))))

    action_ref = str(item.get('action_ref') or '')
    handler_ref = str(item.get('handler') or '')
    if not action_ref:
        raise DeclarationError('{0}: 缺少 action_ref'.format(where))
    if action_ref in seen:
        raise DeclarationError('动作 {0} 重复声明：{1} 与 {2}'.format(
            action_ref, seen[action_ref], where))
    seen[action_ref] = where
    _validate_service(item, where, handler_ref)

    kwargs = {
        key: value for key, value in item.items()
        if key not in ('action_ref', 'handler', 'object_type', 'reason')
    }
    if 'permission' in kwargs:
        kwargs['permission_required'] = kwargs.pop('permission')
    _validate_policy(kwargs, where)
    _validate_ui_hints(kwargs, where)
    _validate_approval(kwargs, where)
    for field in ('input_schema', 'output_schema'):
        ref_key = '{0}_ref'.format(field)
        if ref_key not in kwargs:
            continue
        if field in kwargs:
            raise DeclarationError('{0}: {1} 与 {2} 只能二选一'.format(
                where, field, ref_key))
        kwargs[field] = _load_schema_ref(base, str(kwargs.pop(ref_key)))

    return ActionRuntimeDeclaration(
        action_ref=action_ref,
        handler_ref=handler_ref or None,
        object_type=str(item.get('object_type') or default_object_type),
        kwargs=kwargs,
        source=where,
        reason=str(item.get('reason') or ''),
    )


def load_declarations(schema_dir: Optional[Path] = None) -> List[ActionRuntimeDeclaration]:
    """加载全部声明；重复 action_ref / 未知键 / 缺必填键一律抛 DeclarationError。

    顺序确定：文件名升序 + 文件内原序，避免「后注册覆盖前注册」的隐式顺序依赖。

    [TEST-EFF 2026-12-12] 解析结果按「目录 + YAML 签名(mtime/size)」缓存：
    216 条声明实测 0.6~0.9s/次，启动期与多处测试夹具会反复调用（注册是幂等的），
    缓存后命中约 1ms。签名含文件 mtime/size，YAML 一旦改动即失效重解析，
    因此临时目录造非法声明的负向用例行为不变；失败不缓存。
    """
    base = Path(schema_dir) if schema_dir else SCHEMA_DIR
    signature = (str(base.resolve()), _dir_signature(base))
    cached = _DECLARATION_CACHE.get(signature)
    if cached is not None:
        return list(cached)

    declarations: List[ActionRuntimeDeclaration] = []
    seen: Dict[str, str] = {}

    for filename, object_id, items in _iter_declarations(base):
        for index, item in enumerate(items):
            where = '{0}[{1}]'.format(filename, index)
            declarations.append(_declaration_from_item(
                item, where, label='action_runtime 项',
                default_object_type=object_id, base=base, seen=seen))

    if len(_DECLARATION_CACHE) > 16:  # 临时目录负向用例会不断产生新 key
        _DECLARATION_CACHE.clear()
    _DECLARATION_CACHE[signature] = list(declarations)
    return declarations


def load_platform_declarations(
        config_path: Optional[Path] = None) -> List[ActionRuntimeDeclaration]:
    """[DTBO-13] 加载平台级 Action 声明（meta/config/platform_actions.yaml）。

    与 YAML `action_runtime` 同构校验（键集 = ALLOWED_ITEM_KEYS），差异：
    声明文件不在 meta/schemas 下（无 BO 对象归属），`object_type` 缺省 `*`。
    """
    path = Path(config_path) if config_path else PLATFORM_ACTIONS_PATH
    if not path.exists():
        raise DeclarationError('平台动作声明文件不存在: {0}'.format(path))
    stat = _stat_with_retry(path)
    signature = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    cached = _PLATFORM_CACHE.get(signature)
    if cached is not None:
        return list(cached)

    try:
        data = yaml.safe_load(_read_text_with_retry(path)) or {}
    except DeclarationError:
        raise
    except Exception as exc:  # noqa: BLE001 - YAML 语法/重复键统一转 DeclarationError
        raise DeclarationError('platform_actions YAML 解析失败: {0}'.format(exc))
    if not isinstance(data, dict):
        raise DeclarationError('platform_actions 根节点必须是映射')
    unknown = set(data) - PLATFORM_CONFIG_KEYS
    if unknown:
        raise DeclarationError('platform_actions 未知顶层键 {0}'.format(
            ', '.join(sorted(unknown))))
    if data.get('version') != 1:
        raise DeclarationError('platform_actions version 必须为 1')
    items = data.get('actions')
    if not isinstance(items, list):
        raise DeclarationError('platform_actions.actions 必须是列表')

    declarations: List[ActionRuntimeDeclaration] = []
    seen: Dict[str, str] = {}
    base = path.parent
    for index, item in enumerate(items):
        where = '{0}[{1}]'.format(path.name, index)
        declarations.append(_declaration_from_item(
            item, where, label='actions 项', default_object_type='*',
            base=base, seen=seen))

    if len(_PLATFORM_CACHE) > 16:
        _PLATFORM_CACHE.clear()
    _PLATFORM_CACHE[signature] = list(declarations)
    return declarations


def declared_action_permission(action_ref: str,
                               schema_dir: Optional[Path] = None) -> Optional[str]:
    """从 YAML action_runtime 声明读取动作权限（设计期唯一真源）。"""
    for declaration in load_declarations(schema_dir):
        if declaration.action_ref == action_ref:
            return declaration.kwargs.get('permission_required')
    return None


#: 声明解析缓存：key = (目录, ((文件名, mtime_ns, size), ...))
_DECLARATION_CACHE: Dict[
    Tuple[str, Tuple[Tuple[str, int, int], ...]], List[ActionRuntimeDeclaration]
] = {}

#: [DTBO-13] 平台声明解析缓存：key = (文件路径, mtime_ns, size)
_PLATFORM_CACHE: Dict[
    Tuple[str, int, int], List[ActionRuntimeDeclaration]
] = {}


def _dir_signature(base: Path) -> Tuple[Tuple[str, int, int], ...]:
    """目录内 YAML 的 (文件名, mtime_ns, size) 签名；用于判定缓存是否失效。"""
    entries = []
    for path in sorted(base.glob('*.yaml'), key=lambda p: p.name):
        stat = _stat_with_retry(path)
        entries.append((path.name, stat.st_mtime_ns, stat.st_size))
    return tuple(entries)


def _stat_with_retry(path: Path):
    """取 stat；Windows 上偶发占用（AV/索引）时重试，仍失败必须抛错。

    静默 `continue` 会得到残缺签名，把「缺文件的声明集合」缓存下来，
    让注册期误报 FULFILLMENT_ACTION_UNDECLARED。
    """
    last_error: Optional[OSError] = None
    for attempt in range(3):
        try:
            return path.stat()
        except OSError as exc:  # noqa: PERF203 - 极少数重试
            last_error = exc
            if attempt < 2:
                time.sleep(0.02)
    raise last_error


def resolve_handler(handler_ref: str):
    """把 ``module:function`` 解析为可调用对象；失败抛 DeclarationError。"""
    module_path, sep, attr = handler_ref.partition(':')
    if not sep or not module_path or not attr:
        raise DeclarationError('handler 必须写成 module:function，实际 {0!r}'.format(
            handler_ref))
    try:
        module = importlib.import_module(module_path)
    except ImportError as exc:
        raise DeclarationError('handler 模块导入失败 {0}: {1}'.format(
            module_path, exc))
    handler = getattr(module, attr, None)
    if not callable(handler):
        raise DeclarationError('handler 不可调用 {0}'.format(handler_ref))
    return handler


def register_declared_actions(registry, schema_dir: Optional[Path] = None,
                              platform_path: Optional[Path] = None) -> int:
    """把声明注册到 registry，返回注册数量。

    [DTBO-13] 顺序确定：先 platform_actions，再 schema action_runtime
    （各自文件名升序 + 文件内原序）；同 action_ref 重复声明 → DeclarationError。
    """
    platform = load_platform_declarations(platform_path)
    schema = load_declarations(schema_dir)
    seen = {item.action_ref: item.source for item in platform}
    for item in schema:
        if item.action_ref in seen:
            raise DeclarationError('动作 {0} 重复声明：{1} 与 {2}'.format(
                item.action_ref, seen[item.action_ref], item.source))
        seen[item.action_ref] = item.source
    declarations = platform + schema
    for declaration in declarations:
        declaration.register_into(registry)
    if declarations:
        logger.info('[ActionRuntime] 声明注册 %d 个动作', len(declarations))
    return len(declarations)
