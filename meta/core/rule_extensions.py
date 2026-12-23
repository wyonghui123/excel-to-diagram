# -*- coding: utf-8 -*-
"""受控扩展注册表（M10a / spec-rule-model-evolution §15.4）。

唯一 owner:
  · ``EXTENSION_KINDS``：fact_provider / metric / action_handler /
    doc_flow_hook（CD-3：单据流规则 hook 引用注册项）；
  · 扩展 manifest 词表与契约校验；
  · 租户白名单、禁用/未知/异常错误码与失败隔离；
  · explain/audit trace 所需的 extension_id/version/kind。

硬约束:
  · 只注册代码/配置白名单中的 manifest + callable，**不存储/求值 DB/bundle 中的
    可执行代码字符串**，不提供任意表达式/脚本评估器；租户不可上传脚本
    （SCRIPT_PAYLOAD_KEYS 载荷直接契约拒绝）；
  · 版本兼容矩阵：`hook_version` 必须命中 HOOK_CONTRACT_VERSIONS，
    `platform_compat` 为当前平台版本范围约束（不兼容注册/装载 fail-closed）；
  · 来源复用 ``rule_fact_catalog.FACT_SOURCE_SPECS``，字段类型复用
    ``rule_predicate`` 类型能力矩阵，动作复用 ``rule_action_matrix.RULE_ACTIONS``，
    决策类型复用 ``rule_decisions.DECISION_TYPE_NAMES``，禁止第二套词表/动作矩阵；
  · 扩展异常/超时捕获转 ``RULE_EXTENSION_ERROR``，不产生部分业务写入。
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

RULE_EXTENSION_UNKNOWN = 'RULE_EXTENSION_UNKNOWN'
RULE_EXTENSION_KIND_INVALID = 'RULE_EXTENSION_KIND_INVALID'
RULE_EXTENSION_CONTRACT_INVALID = 'RULE_EXTENSION_CONTRACT_INVALID'
RULE_EXTENSION_DISABLED = 'RULE_EXTENSION_DISABLED'
RULE_EXTENSION_TENANT_DENIED = 'RULE_EXTENSION_TENANT_DENIED'
RULE_EXTENSION_ERROR = 'RULE_EXTENSION_ERROR'
RULE_EXTENSION_INCOMPATIBLE = 'RULE_EXTENSION_INCOMPATIBLE'

EXTENSION_ERROR_CODES: Tuple[str, ...] = (
    RULE_EXTENSION_UNKNOWN,
    RULE_EXTENSION_KIND_INVALID,
    RULE_EXTENSION_CONTRACT_INVALID,
    RULE_EXTENSION_DISABLED,
    RULE_EXTENSION_TENANT_DENIED,
    RULE_EXTENSION_ERROR,
    RULE_EXTENSION_INCOMPATIBLE,
)

#: 扩展类别 owner 词表（禁止消费者私造 kind）
#: [L25 S5] 单据流 code hook 细分为 check/map/create 三类明确 kind（兼容旧 doc_flow_hook）
EXTENSION_KINDS: Tuple[str, ...] = (
    'fact_provider', 'metric', 'action_handler', 'doc_flow_hook',
    'doc_flow_check_hook', 'doc_flow_map_hook', 'doc_flow_create_hook')

#: 单据流 hook 三类明确 kind → 阶段（owner：doc_flow_runtime_hooks）
_DOC_FLOW_HOOK_STAGES: Dict[str, str] = {
    'doc_flow_check_hook': 'check',
    'doc_flow_map_hook': 'map',
    'doc_flow_create_hook': 'create',
}

#: hook 契约版本兼容矩阵（扩展 manifest.hook_version 必须命中；新版本需显式登记）
HOOK_CONTRACT_VERSIONS: Tuple[str, ...] = ('v1',)

#: 扩展契约中禁止携带的可执行脚本/代码载荷键（租户不得上传脚本）
SCRIPT_PAYLOAD_KEYS = frozenset({
    'script', 'script_body', 'source_code', 'python_code',
    'javascript', 'js_code', 'shell', 'exec', 'eval',
})

_PLATFORM_CONSTRAINT_TOKEN_RE = re.compile(
    r'^\s*(<=|>=|==|=|<|>)?\s*(\d+(?:\.\d+){0,2})\s*$')

#: manifest id：小写字母/数字/下划线/点/短横线
EXTENSION_ID_PATTERN = re.compile(r'^[a-z][a-z0-9_.-]{1,79}$')
_WILDCARD_TENANTS = {'*', 'all'}


class RuleExtensionError(ValueError):
    """带 owner 错误码与扩展上下文的异常。"""

    def __init__(
            self,
            code: str,
            message: str,
            *,
            extension_id: Optional[str] = None,
            kind: Optional[str] = None,
            version: Optional[str] = None,
    ):
        self.code = code
        self.extension_id = extension_id
        self.kind = kind
        self.version = version
        super().__init__('[%s] %s' % (code, message))

    def context(self) -> Dict[str, Any]:
        return {
            'code': self.code,
            'extension_id': self.extension_id,
            'kind': self.kind,
            'version': self.version,
        }


def current_platform_version() -> str:
    """当前平台版本（唯一来源 app_dependency.get_platform_version）。"""
    from meta.core.app_dependency import get_platform_version
    return str(get_platform_version())


def _parse_platform_version(raw: Any) -> Optional[Tuple[int, int, int]]:
    text = str(raw or '').strip()
    if not text:
        return None
    parts = text.split('.')
    if not 1 <= len(parts) <= 3 or not all(part.isdigit() for part in parts):
        return None
    nums = tuple(int(part) for part in parts)
    return nums + (0,) * (3 - len(nums))


def parse_platform_compat(raw: Any) -> Optional[Tuple[Tuple[str, Tuple[int, int, int]], ...]]:
    """解析 platform_compat 约束（支持空格/逗号分隔的多条件 AND）。"""
    text = str(raw or '').strip()
    if not text:
        return None
    constraints = []
    for token in [item for item in re.split(r'[\s,]+', text) if item]:
        match = _PLATFORM_CONSTRAINT_TOKEN_RE.match(token)
        if not match:
            raise ValueError('platform_compat 约束非法: %r' % (token,))
        version = _parse_platform_version(match.group(2))
        if version is None:
            raise ValueError('platform_compat 版本非法: %r' % (token,))
        constraints.append((match.group(1) or '==', version))
    if not constraints:
        raise ValueError('platform_compat 不能为空')
    return tuple(constraints)


def platform_compatible(constraint: Any,
                        platform_version: Optional[str] = None) -> bool:
    """判定 platform_compat 是否兼容当前平台版本（未声明/版本不可解析时放行）。"""
    parsed = parse_platform_compat(constraint)
    if not parsed:
        return True
    current = _parse_platform_version(
        platform_version if platform_version is not None
        else current_platform_version())
    if current is None:
        return True
    for operator, expected in parsed:
        cmp = (current > expected) - (current < expected)
        if operator == '>=' and cmp < 0:
            return False
        if operator == '>' and cmp <= 0:
            return False
        if operator == '<=' and cmp > 0:
            return False
        if operator == '<' and cmp >= 0:
            return False
        if operator in ('==', '=') and cmp != 0:
            return False
    return True


def compat_matrix(specs: Iterable[Any], *,
                  platform_version: Optional[str] = None) -> List[Dict[str, Any]]:
    """扩展 manifest/hook 版本兼容矩阵（供 bootstrap/健康页/发布校验）。"""
    rows: List[Dict[str, Any]] = []
    for raw in specs or []:
        spec = raw if isinstance(raw, ExtensionSpec) else ExtensionSpec(**raw)
        rows.append({
            'extension_id': spec.extension_id,
            'kind': spec.kind,
            'version': spec.version,
            'hook_version': spec.hook_version,
            'platform_compat': spec.platform_compat or '',
            'compatible': platform_compatible(
                spec.platform_compat, platform_version),
        })
    return rows


def _normalize_tenant_scope(value: Any) -> Any:
    if value is None:
        return '*'
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _WILDCARD_TENANTS:
            return '*'
        if not text:
            raise ValueError('tenant_scope 不能为空')
        parts = [part.strip() for part in text.split(',') if part.strip()]
        if not parts:
            raise ValueError('tenant_scope 不能为空')
        result = []
        for part in parts:
            if part in _WILDCARD_TENANTS:
                return '*'
            if not str(part).isdigit():
                raise ValueError('tenant_scope 租户 id 非法: %r' % (part,))
            result.append(int(part))
        return tuple(sorted(set(result)))
    if isinstance(value, (list, tuple, set, frozenset)):
        normalized = []
        for item in value:
            if str(item).strip() in _WILDCARD_TENANTS:
                return '*'
            if isinstance(item, bool) or not str(item).isdigit():
                raise ValueError('tenant_scope 租户 id 非法: %r' % (item,))
            normalized.append(int(item))
        if not normalized:
            raise ValueError('tenant_scope 不能为空')
        return tuple(sorted(set(normalized)))
    raise ValueError('tenant_scope 必须为 * / 租户 id 列表')


@dataclass(frozen=True)
class ExtensionSpec:
    """扩展 manifest + 契约载体（代码/配置白名单，不序列化到 DB/bundle）。"""

    extension_id: str
    kind: str
    version: str
    owner: str
    capabilities: Tuple[str, ...] = ()
    tenant_scope: Any = '*'
    enabled: bool = True
    priority: int = 0
    timeout_seconds: Optional[float] = None
    platform_compat: Optional[str] = None
    hook_version: str = 'v1'
    contract: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, 'extension_id', str(self.extension_id or '').strip())
        object.__setattr__(self, 'kind', str(self.kind or '').strip())
        object.__setattr__(self, 'version', str(self.version or '').strip())
        object.__setattr__(self, 'owner', str(self.owner or '').strip())
        compat = self.platform_compat
        compat_text = str(compat).strip() if compat not in (None, '') else None
        if compat_text is not None:
            try:
                parse_platform_compat(compat_text)
            except ValueError as exc:
                raise RuleExtensionError(
                    RULE_EXTENSION_CONTRACT_INVALID, str(exc),
                    extension_id=self.extension_id, kind=self.kind,
                    version=self.version) from exc
        object.__setattr__(self, 'platform_compat', compat_text)
        object.__setattr__(
            self, 'hook_version', str(self.hook_version or 'v1').strip())
        caps = self.capabilities or ()
        if isinstance(caps, str):
            caps = (caps,)
        object.__setattr__(
            self, 'capabilities', tuple(str(c).strip() for c in caps if str(c).strip()))
        try:
            scope = _normalize_tenant_scope(self.tenant_scope)
        except ValueError as exc:
            raise RuleExtensionError(
                RULE_EXTENSION_CONTRACT_INVALID,
                str(exc), extension_id=self.extension_id,
                kind=self.kind, version=self.version) from exc
        object.__setattr__(self, 'tenant_scope', scope)
        object.__setattr__(self, 'enabled', bool(self.enabled))
        if isinstance(self.priority, bool) or not isinstance(self.priority, int):
            raise RuleExtensionError(
                RULE_EXTENSION_CONTRACT_INVALID, 'priority 必须为整数',
                extension_id=self.extension_id, kind=self.kind,
                version=self.version)
        if self.timeout_seconds is not None:
            try:
                timeout = float(self.timeout_seconds)
            except (TypeError, ValueError):
                timeout = -1.0
            if timeout <= 0:
                raise RuleExtensionError(
                    RULE_EXTENSION_CONTRACT_INVALID,
                    'timeout_seconds 必须为正数',
                    extension_id=self.extension_id, kind=self.kind,
                    version=self.version)
            object.__setattr__(self, 'timeout_seconds', timeout)
        if not isinstance(self.contract, Mapping):
            raise RuleExtensionError(
                RULE_EXTENSION_CONTRACT_INVALID, 'contract 必须为对象',
                extension_id=self.extension_id, kind=self.kind,
                version=self.version)
        object.__setattr__(self, 'contract', dict(self.contract))


def _manifest_meta(spec: ExtensionSpec) -> Dict[str, Any]:
    return {
        'extension_id': spec.extension_id,
        'kind': spec.kind,
        'version': spec.version,
        'owner': spec.owner,
        'capabilities': list(spec.capabilities),
        'tenant_scope': (
            '*' if spec.tenant_scope == '*'
            else list(spec.tenant_scope)),
        'enabled': spec.enabled,
        'priority': spec.priority,
        'hook_version': spec.hook_version,
        'platform_compat': spec.platform_compat or '',
    }


def _contract_summary(spec: ExtensionSpec) -> Dict[str, Any]:
    """只暴露可序列化摘要（不含 callable），供 explain/审计展示。"""
    contract = spec.contract
    if spec.kind == 'fact_provider':
        return {
            'source': contract.get('source'),
            'fields': [
                {
                    'field_id': item.get('field_id'),
                    'data_type': item.get('data_type'),
                    'label': item.get('label'),
                }
                for item in (contract.get('fields') or [])
                if isinstance(item, Mapping)
            ],
        }
    if spec.kind == 'metric':
        return {
            'metrics': [
                {
                    'code': item.get('code'),
                    'value_type': item.get('value_type'),
                    'label': item.get('label'),
                    'formula': item.get('formula'),
                    'inputs': list(item.get('inputs') or []),
                    'unit': item.get('unit'),
                    'precision': item.get('precision'),
                    'object_type': item.get('object_type'),
                }
                for item in (contract.get('metrics') or [])
                if isinstance(item, Mapping)
            ],
        }
    if spec.kind in _DOC_FLOW_HOOK_STAGES:
        return {
            'stage': _DOC_FLOW_HOOK_STAGES[spec.kind],
            'purpose': str(contract.get('purpose') or ''),
        }
    return {
        'decision_type': contract.get('decision_type'),
        'action': contract.get('action'),
    }


def _validate_version(version_value: str, err_cls, **ctx) -> None:
    from meta.core.rule_package import parse_version

    if not version_value:
        raise err_cls(RULE_EXTENSION_CONTRACT_INVALID, 'version 不能为空', **ctx)
    try:
        parse_version(version_value)
    except Exception as exc:  # noqa: BLE001
        raise err_cls(
            RULE_EXTENSION_CONTRACT_INVALID,
            'version 非法: %r' % (version_value,), **ctx) from exc


def _validate_fact_contract(spec: ExtensionSpec, err_cls) -> None:
    from meta.core.rule_fact_catalog import (
        EXTENSIBLE_FACT_SOURCES,
        FACT_SOURCE_IDS,
        _provider_fact,
    )

    ctx = dict(extension_id=spec.extension_id, kind=spec.kind, version=spec.version)
    contract = spec.contract
    source = str(contract.get('source') or '').strip()
    if not source or source not in FACT_SOURCE_IDS:
        raise err_cls(
            RULE_EXTENSION_CONTRACT_INVALID,
            'fact_provider.source 未在 FACT_SOURCE_SPECS 登记: %r' % (source,), **ctx)
    if source not in EXTENSIBLE_FACT_SOURCES:
        raise err_cls(
            RULE_EXTENSION_CONTRACT_INVALID,
            'fact_provider.source 非 extensible 来源: %r' % (source,), **ctx)
    resolver = contract.get('resolver')
    if not callable(resolver):
        raise err_cls(
            RULE_EXTENSION_CONTRACT_INVALID,
            'fact_provider 需要可调用 resolver', **ctx)
    fields = contract.get('fields')
    if not isinstance(fields, (list, tuple)) or not fields:
        raise err_cls(
            RULE_EXTENSION_CONTRACT_INVALID,
            'fact_provider 需要非空 fields 元数据列表', **ctx)
    seen = set()
    for item in fields:
        if not isinstance(item, Mapping):
            raise err_cls(
                RULE_EXTENSION_CONTRACT_INVALID, 'fact_provider.fields 项必须为对象', **ctx)
        field_id = str(item.get('field_id') or '').strip()
        if not field_id or field_id in seen:
            raise err_cls(
                RULE_EXTENSION_CONTRACT_INVALID,
                'fact_provider.fields 含空/重复 field_id: %r' % (field_id,), **ctx)
        seen.add(field_id)
        try:
            fact = _provider_fact(source, item)
        except ValueError as exc:
            raise err_cls(
                RULE_EXTENSION_CONTRACT_INVALID, str(exc), **ctx) from exc
        if fact is None:
            raise err_cls(
                RULE_EXTENSION_CONTRACT_INVALID,
                'fact_provider.fields 项缺字段契约: %s' % field_id, **ctx)


def _validate_metric_contract(spec: ExtensionSpec, err_cls) -> None:
    from meta.core.rule_metrics import MetricDefinition, MetricError, MetricRegistry
    from meta.core.rule_custom_fields import is_supported_data_type

    ctx = dict(extension_id=spec.extension_id, kind=spec.kind, version=spec.version)
    metrics = spec.contract.get('metrics')
    if not isinstance(metrics, (list, tuple)) or not metrics:
        raise err_cls(
            RULE_EXTENSION_CONTRACT_INVALID,
            'metric 扩展需要非空 metrics 列表', **ctx)
    registry = MetricRegistry()
    seen = set()
    for item in metrics:
        if not isinstance(item, Mapping):
            raise err_cls(RULE_EXTENSION_CONTRACT_INVALID, 'metric 项必须为对象', **ctx)
        code = str(item.get('code') or '').strip()
        if not code or code in seen:
            raise err_cls(
                RULE_EXTENSION_CONTRACT_INVALID,
                'metric code 为空或重复: %r' % (code,), **ctx)
        seen.add(code)
        data_type = str(item.get('value_type') or '').strip().lower()
        if not is_supported_data_type(data_type):
            raise err_cls(
                RULE_EXTENSION_CONTRACT_INVALID,
                'metric value_type 不受支持: %r' % (data_type,), **ctx)
        if not str(item.get('label') or '').strip():
            raise err_cls(
                RULE_EXTENSION_CONTRACT_INVALID,
                'metric 缺少 label: %s' % code, **ctx)
        try:
            definition = MetricDefinition(
                code=code,
                formula=str(item.get('formula') or ''),
                inputs=item.get('inputs') or (),
                unit=str(item.get('unit') or ''),
                precision=item.get('precision', 2),
                object_type=str(item.get('object_type') or '*'))
        except MetricError as exc:
            raise err_cls(
                RULE_EXTENSION_CONTRACT_INVALID, str(exc), **ctx) from exc
        try:
            registry.register(definition)
        except MetricError as exc:
            raise err_cls(
                RULE_EXTENSION_CONTRACT_INVALID, str(exc), **ctx) from exc
    known_fields = spec.contract.get('known_fields')
    errors = registry.validate(known_fields=known_fields)
    if errors:
        raise err_cls(
            RULE_EXTENSION_CONTRACT_INVALID,
            'metric 公式/引用事实校验失败: %s' % '; '.join(errors), **ctx)


def _validate_action_contract(spec: ExtensionSpec, err_cls) -> None:
    from meta.core.rule_action_matrix import RULE_ACTIONS
    from meta.core.rule_decisions import DECISION_TYPE_NAMES

    ctx = dict(extension_id=spec.extension_id, kind=spec.kind, version=spec.version)
    contract = spec.contract
    for forbidden in ('action_matrix', 'allowed_actions', 'rule_action_matrix'):
        if forbidden in contract:
            raise err_cls(
                RULE_EXTENSION_CONTRACT_INVALID,
                'action_handler 不得声明第二动作矩阵字段: %s' % forbidden, **ctx)
    decision_type = str(contract.get('decision_type') or '').strip()
    action = str(contract.get('action') or '').strip()
    handler = contract.get('handler')
    if decision_type not in DECISION_TYPE_NAMES:
        raise err_cls(
            RULE_EXTENSION_CONTRACT_INVALID,
            'decision_type 未在 rule_decisions.DECISION_TYPES 登记: %r'
            % (decision_type,), **ctx)
    if action not in RULE_ACTIONS:
        raise err_cls(
            RULE_EXTENSION_CONTRACT_INVALID,
            'action 未在 rule_action_matrix.RULE_ACTIONS 登记: %r' % (action,), **ctx)
    if not callable(handler):
        raise err_cls(
            RULE_EXTENSION_CONTRACT_INVALID,
            'action_handler 需要可调用 handler', **ctx)


def _reject_script_payload(payload: Any, ctx: Dict[str, Any]) -> None:
    """递归拒绝扩展契约中的可执行脚本/代码载荷（租户不可上传脚本）。"""
    if isinstance(payload, Mapping):
        for key, value in payload.items():
            lowered = str(key).strip().lower()
            if lowered in SCRIPT_PAYLOAD_KEYS and value not in (None, '', (), [], {}):
                raise RuleExtensionError(
                    RULE_EXTENSION_CONTRACT_INVALID,
                    '扩展契约禁止携带可执行脚本/代码载荷字段: %s' % key,
                    **ctx)
            _reject_script_payload(value, ctx)
    elif isinstance(payload, (list, tuple)):
        for item in payload:
            _reject_script_payload(item, ctx)


def _validate_contract(spec: ExtensionSpec) -> None:
    err_cls = RuleExtensionError

    def _invalid(message: str, **ctx):
        return err_cls(RULE_EXTENSION_CONTRACT_INVALID, message, **ctx)

    ctx = dict(extension_id=spec.extension_id, kind=spec.kind, version=spec.version)
    if not EXTENSION_ID_PATTERN.match(spec.extension_id):
        raise _invalid('extension_id 非法: %r' % (spec.extension_id,), **ctx)
    if spec.kind not in EXTENSION_KINDS:
        raise err_cls(
            RULE_EXTENSION_KIND_INVALID,
            '扩展类别非法: %r' % (spec.kind,), **ctx)
    if not spec.owner:
        raise _invalid('owner 不能为空', **ctx)
    if spec.hook_version not in HOOK_CONTRACT_VERSIONS:
        raise _invalid(
            'hook_version 不在兼容矩阵 %r 中: %r'
            % (HOOK_CONTRACT_VERSIONS, spec.hook_version), **ctx)
    _validate_version(spec.version, err_cls, **ctx)
    _reject_script_payload(spec.contract, ctx)
    if spec.kind == 'fact_provider':
        _validate_fact_contract(spec, err_cls)
    elif spec.kind == 'metric':
        _validate_metric_contract(spec, err_cls)
    elif spec.kind == 'action_handler':
        _validate_action_contract(spec, err_cls)
    elif spec.kind == 'doc_flow_hook':
        # CD-3：单据流 hook 只允许引用注册项（名称由契约声明，不接受任意脚本）
        hook_name = str(spec.contract.get('hook') or '').strip()
        if not hook_name:
            raise _invalid('doc_flow_hook 契约缺 hook 名称', **ctx)
    elif spec.kind in _DOC_FLOW_HOOK_STAGES:
        # [L25 S5] 三类 hook 必须携带可调用实现；租户包不得上传代码
        hook_fn = spec.contract.get('callable')
        if not callable(hook_fn):
            raise _invalid(
                '%s 契约缺可调用 callable（仅允许平台注册代码扩展）'
                % spec.kind, **ctx)
        expected_stage = _DOC_FLOW_HOOK_STAGES[spec.kind]
        stage = str(spec.contract.get('stage') or '').strip()
        if stage and stage != expected_stage:
            raise _invalid(
                '%s 契约 stage=%r 与 kind 阶段 %r 不一致'
                % (spec.kind, stage, expected_stage), **ctx)


class ExtensionRegistry:
    """代码/配置白名单扩展注册表（启动期 fail-fast 或记录健康错误）。"""

    def __init__(self, *, audit_limit: int = 200) -> None:
        self._items: Dict[str, ExtensionSpec] = {}
        self._health_errors: List[Dict[str, Any]] = []
        self._action_handlers: List[ExtensionSpec] = []
        self._audit_log: List[Dict[str, Any]] = []
        self._audit_limit = int(audit_limit)

    # ------------------------------------------------------------------
    # 注册/清单
    # ------------------------------------------------------------------
    def register(self, spec: Any) -> ExtensionSpec:
        if isinstance(spec, Mapping) and not isinstance(spec, ExtensionSpec):
            spec = ExtensionSpec(**spec)
        if not isinstance(spec, ExtensionSpec):
            raise RuleExtensionError(
                RULE_EXTENSION_CONTRACT_INVALID,
                '扩展注册项必须为 ExtensionSpec')
        _validate_contract(spec)
        if not platform_compatible(spec.platform_compat):
            raise RuleExtensionError(
                RULE_EXTENSION_INCOMPATIBLE,
                '扩展 %s 的 platform_compat=%r 不兼容当前平台 %s'
                % (spec.extension_id, spec.platform_compat,
                   current_platform_version()),
                extension_id=spec.extension_id, kind=spec.kind,
                version=spec.version)
        if spec.extension_id in self._items:
            raise RuleExtensionError(
                RULE_EXTENSION_CONTRACT_INVALID,
                'extension_id 重复: %s' % spec.extension_id,
                extension_id=spec.extension_id, kind=spec.kind,
                version=spec.version)
        if spec.kind == 'action_handler' and spec.enabled:
            conflict = self._conflicting_action_spec(spec)
            if conflict is not None and conflict.priority == spec.priority:
                raise RuleExtensionError(
                    RULE_EXTENSION_CONTRACT_INVALID,
                    'action_handler 契约冲突需显式优先级: %s × %s'
                    % (spec.contract.get('decision_type'),
                       spec.contract.get('action')),
                    extension_id=spec.extension_id, kind=spec.kind,
                    version=spec.version)
        self._items[spec.extension_id] = spec
        if spec.kind == 'action_handler':
            self._action_handlers.append(spec)
        return spec

    def load(self, specs: Iterable[Any], *, fail_fast: bool = False) -> List[Dict[str, Any]]:
        """批量加载：fail_fast=False 时非法项禁用并记健康错误。"""
        errors: List[Dict[str, Any]] = []
        for raw in specs or []:
            try:
                self.register(raw)
            except RuleExtensionError as exc:
                if fail_fast:
                    raise
                ctx = {
                    'code': exc.code,
                    'error': str(exc),
                    'extension_id': exc.extension_id,
                    'kind': exc.kind,
                    'version': exc.version,
                }
                errors.append(ctx)
                self._health_errors.append(ctx)
        return errors

    def _conflicting_action_spec(self, spec: ExtensionSpec) -> Optional[ExtensionSpec]:
        decision_type = spec.contract.get('decision_type')
        action = spec.contract.get('action')
        candidates = [
            item for item in self._action_handlers
            if item.extension_id != spec.extension_id
            and item.enabled
            and item.contract.get('decision_type') == decision_type
            and item.contract.get('action') == action
        ]
        return candidates[0] if candidates else None

    def remove(self, extension_id: str) -> bool:
        """注销扩展（测试清理/热卸载）；返回是否移除。"""
        key = str(extension_id or '').strip()
        spec = self._items.pop(key, None)
        if spec is None:
            return False
        if spec.kind == 'action_handler':
            self._action_handlers = [
                item for item in self._action_handlers
                if item.extension_id != key
            ]
        return True

    def get(self, extension_id: str) -> Optional[ExtensionSpec]:
        return self._items.get(str(extension_id or '').strip())

    def require(self, extension_id: str) -> ExtensionSpec:
        spec = self.get(extension_id)
        if spec is None:
            raise RuleExtensionError(
                RULE_EXTENSION_UNKNOWN,
                '未知扩展: %r' % (extension_id,),
                extension_id=str(extension_id or ''))
        return spec

    def manifests(self, kind: Optional[str] = None) -> List[Dict[str, Any]]:
        result = []
        for spec in sorted(self._items.values(), key=lambda item: item.extension_id):
            if kind and spec.kind != kind:
                continue
            item = _manifest_meta(spec)
            item['contract'] = _contract_summary(spec)
            result.append(item)
        return result

    def health_errors(self) -> List[Dict[str, Any]]:
        return list(self._health_errors)

    def health_summary(self) -> Dict[str, Any]:
        """启动/健康检查消费摘要：已注册 manifest 数与非致命加载错误。"""
        errors = self.health_errors()
        return {
            'ok': not errors,
            'total': len(self._items),
            'platform_version': current_platform_version(),
            'errors': errors,
            'extensions': self.manifests(),
        }

    def compat_matrix(self,
                      platform_version: Optional[str] = None) -> List[Dict[str, Any]]:
        """当前已注册扩展的版本兼容矩阵（hook/platform 约束）。"""
        return compat_matrix(
            sorted(self._items.values(),
                   key=lambda item: item.extension_id),
            platform_version=platform_version)

    def audit_events(self) -> List[Dict[str, Any]]:
        return list(self._audit_log)

    # ------------------------------------------------------------------
    # 租户白名单 / 失败隔离
    # ------------------------------------------------------------------
    @staticmethod
    def is_tenant_allowed(spec: ExtensionSpec, tenant_id: Any) -> bool:
        if spec.tenant_scope == '*':
            return True
        if tenant_id is None or isinstance(tenant_id, bool):
            return False
        try:
            tenant = int(tenant_id)
        except (TypeError, ValueError):
            return False
        return tenant in tuple(spec.tenant_scope)

    def _check_callable(self, spec: ExtensionSpec, tenant_id: Any) -> None:
        if not spec.enabled:
            raise RuleExtensionError(
                RULE_EXTENSION_DISABLED,
                '扩展已禁用: %s' % spec.extension_id,
                extension_id=spec.extension_id, kind=spec.kind,
                version=spec.version)
        if not self.is_tenant_allowed(spec, tenant_id):
            raise RuleExtensionError(
                RULE_EXTENSION_TENANT_DENIED,
                '租户 %r 不在扩展 %s 白名单' % (tenant_id, spec.extension_id),
                extension_id=spec.extension_id, kind=spec.kind,
                version=spec.version)

    def _call_isolated(
            self,
            spec: ExtensionSpec,
            fn: Callable[..., Any],
            *args: Any,
            **kwargs: Any,
    ) -> Any:
        """捕获扩展异常/超时，统一转 RULE_EXTENSION_ERROR。"""
        def _invoke() -> Any:
            return fn(*args, **kwargs)

        try:
            if spec.timeout_seconds:
                executor = ThreadPoolExecutor(max_workers=1)
                future = executor.submit(_invoke)
                try:
                    return future.result(timeout=spec.timeout_seconds)
                except FutureTimeout as exc:
                    executor.shutdown(wait=False, cancel_futures=True)
                    raise RuleExtensionError(
                        RULE_EXTENSION_ERROR,
                        '扩展执行超时: %s' % spec.extension_id,
                        extension_id=spec.extension_id, kind=spec.kind,
                        version=spec.version) from exc
                finally:
                    if not future.done():
                        executor.shutdown(wait=False, cancel_futures=True)
                    else:
                        executor.shutdown(wait=False)
            return _invoke()
        except RuleExtensionError:
            raise
        except Exception as exc:  # noqa: BLE001 - 扩展失败隔离
            raise RuleExtensionError(
                RULE_EXTENSION_ERROR,
                '扩展执行失败: %s: %s' % (spec.extension_id, exc),
                extension_id=spec.extension_id, kind=spec.kind,
                version=spec.version) from exc

    def _trace(self, spec: ExtensionSpec, **extra: Any) -> Dict[str, Any]:
        trace = {
            'extension_id': spec.extension_id,
            'version': spec.version,
            'kind': spec.kind,
        }
        trace.update(extra)
        return trace

    def _audit(self, event: Dict[str, Any], audit_sink: Optional[Callable[[Dict[str, Any]], Any]] = None) -> None:
        record = dict(event)
        self._audit_log.append(record)
        if len(self._audit_log) > self._audit_limit:
            del self._audit_log[:-self._audit_limit]
        if callable(audit_sink):
            try:
                audit_sink(record)
            except Exception:  # noqa: BLE001 - 审计回调失败不影响主流程
                pass

    # ------------------------------------------------------------------
    # fact_provider
    # ------------------------------------------------------------------
    def call_fact_provider(
            self,
            extension_id: str,
            object_id: str,
            *,
            tenant_id: Any,
            audit_sink: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> Dict[str, Any]:
        from meta.core.rule_fact_catalog import _provider_fact

        spec = self.require(extension_id)
        if spec.kind != 'fact_provider':
            raise RuleExtensionError(
                RULE_EXTENSION_KIND_INVALID,
                '扩展 %s 不是 fact_provider' % spec.extension_id,
                extension_id=spec.extension_id, kind=spec.kind,
                version=spec.version)
        self._check_callable(spec, tenant_id)
        resolver = spec.contract['resolver']
        source = spec.contract['source']
        raw_facts = self._call_isolated(spec, resolver, object_id)
        if raw_facts is None:
            raw_facts = []
        if not isinstance(raw_facts, (list, tuple)):
            raise RuleExtensionError(
                RULE_EXTENSION_ERROR,
                'fact_provider 返回必须是事实列表',
                extension_id=spec.extension_id, kind=spec.kind,
                version=spec.version)
        facts: List[Dict[str, Any]] = []
        for raw in raw_facts:
            try:
                fact = _provider_fact(source, raw)
            except ValueError as exc:
                raise RuleExtensionError(
                    RULE_EXTENSION_ERROR, str(exc),
                    extension_id=spec.extension_id, kind=spec.kind,
                    version=spec.version) from exc
            if fact is None:
                raise RuleExtensionError(
                    RULE_EXTENSION_ERROR,
                    'fact_provider 返回了非法事实项',
                    extension_id=spec.extension_id, kind=spec.kind,
                    version=spec.version)
            fact['extension_id'] = spec.extension_id
            fact['extension_version'] = spec.version
            facts.append(fact)
        trace = self._trace(spec, source=source, object_id=object_id)
        self._audit({
            'event': 'rule_extension.fact_provider',
            'success': True,
            **trace,
            'tenant_id': tenant_id,
            'fact_count': len(facts),
        }, audit_sink)
        return {'facts': facts, 'trace': trace}

    def install_fact_provider(
            self,
            extension_id: str,
            *,
            tenant_id: Any,
            audit_sink: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> Callable[[str], List[Dict[str, Any]]]:
        """接入 rule_fact_catalog 的扩展 provider（source 归一为 extensible 来源）。"""
        from meta.core import rule_fact_catalog as rfc

        spec = self.require(extension_id)
        if spec.kind != 'fact_provider':
            raise RuleExtensionError(
                RULE_EXTENSION_KIND_INVALID,
                '扩展 %s 不是 fact_provider' % spec.extension_id,
                extension_id=spec.extension_id, kind=spec.kind,
                version=spec.version)
        self._check_callable(spec, tenant_id)
        source = spec.contract['source']

        def provider(object_id: str) -> List[Dict[str, Any]]:
            result = self.call_fact_provider(
                extension_id, object_id, tenant_id=tenant_id,
                audit_sink=audit_sink)
            return [
                {**fact, 'source': source} for fact in result['facts']
            ]

        rfc.register_fact_provider(source, provider)
        return provider

    def uninstall_fact_provider(
            self,
            extension_id: str,
            *,
            tenant_id: Any = None,
    ) -> None:
        from meta.core import rule_fact_catalog as rfc
        spec = self.get(extension_id)
        if spec is None or spec.kind != 'fact_provider':
            return
        rfc.unregister_fact_provider(spec.contract.get('source'))

    # ------------------------------------------------------------------
    # metric
    # ------------------------------------------------------------------
    def metric_specs(self, extension_id: str, *, tenant_id: Any) -> List[Dict[str, Any]]:
        spec = self.require(extension_id)
        if spec.kind != 'metric':
            raise RuleExtensionError(
                RULE_EXTENSION_KIND_INVALID,
                '扩展 %s 不是 metric' % spec.extension_id,
                extension_id=spec.extension_id, kind=spec.kind,
                version=spec.version)
        self._check_callable(spec, tenant_id)
        return [
            {
                'code': item.get('code'),
                'formula': item.get('formula'),
                'inputs': tuple(item.get('inputs') or ()),
                'unit': str(item.get('unit') or ''),
                'precision': item.get('precision', 2),
                'object_type': str(item.get('object_type') or '*'),
                'value_type': item.get('value_type'),
                'label': item.get('label'),
                'description': item.get('description') or '',
            }
            for item in spec.contract.get('metrics') or []
            if isinstance(item, Mapping)
        ]

    def install_metrics(
            self,
            extension_id: str,
            metric_registry: Any,
            *,
            tenant_id: Any,
            audit_sink: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> List[Any]:
        from meta.core.rule_metrics import MetricDefinition, MetricError

        spec = self.require(extension_id)
        specs = self.metric_specs(extension_id, tenant_id=tenant_id)
        registered = []
        try:
            for item in specs:
                definition = MetricDefinition(
                    code=item['code'], formula=item['formula'],
                    inputs=item['inputs'], unit=item['unit'],
                    precision=item['precision'],
                    object_type=item['object_type'])
                metric_registry.register(definition)
                registered.append(definition)
        except MetricError as exc:
            raise RuleExtensionError(
                RULE_EXTENSION_ERROR, str(exc),
                extension_id=spec.extension_id, kind=spec.kind,
                version=spec.version) from exc
        trace = self._trace(spec, metric_codes=[item['code'] for item in specs])
        self._audit({
            'event': 'rule_extension.metric',
            'success': True,
            **trace,
            'tenant_id': tenant_id,
            'metric_codes': trace['metric_codes'],
        }, audit_sink)
        return registered

    # ------------------------------------------------------------------
    # action_handler
    # ------------------------------------------------------------------
    def resolve_action_handler(
            self,
            decision_type: str,
            action: str,
            *,
            tenant_id: Any,
    ) -> Optional[ExtensionSpec]:
        candidates = [
            spec for spec in self._action_handlers
            if spec.enabled
            and spec.contract.get('decision_type') == decision_type
            and spec.contract.get('action') == action
            and self.is_tenant_allowed(spec, tenant_id)
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda item: (-item.priority, item.extension_id))
        return candidates[0]

    def dispatch_action(
            self,
            decision_type: str,
            action: str,
            *,
            tenant_id: Any,
            params: Mapping[str, Any],
            context: Optional[Mapping[str, Any]] = None,
            extension_id: Optional[str] = None,
            fallback: Optional[Callable[[Mapping[str, Any], Mapping[str, Any]], Any]] = None,
            audit_sink: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> Dict[str, Any]:
        """执行扩展 action_handler；禁用/无匹配回退既有 handler；显式 extension 不可用时抛错。"""
        spec: Optional[ExtensionSpec] = None
        if extension_id:
            spec = self.require(extension_id)
            if spec.kind != 'action_handler':
                raise RuleExtensionError(
                    RULE_EXTENSION_KIND_INVALID,
                    '扩展 %s 不是 action_handler' % spec.extension_id,
                    extension_id=spec.extension_id, kind=spec.kind,
                    version=spec.version)
            self._check_callable(spec, tenant_id)
        else:
            spec = self.resolve_action_handler(
                decision_type, action, tenant_id=tenant_id)
        if spec is None:
            if fallback is None:
                raise RuleExtensionError(
                    RULE_EXTENSION_UNKNOWN,
                    '未找到 action_handler 扩展: %s × %s'
                    % (decision_type, action),
                    kind='action_handler')
            result = fallback(params, context or {})
            trace = {
                'extension_id': None,
                'version': None,
                'kind': 'action_handler',
                'decision_type': decision_type,
                'action': action,
                'fallback': True,
            }
            self._audit({
                'event': 'rule_extension.action_handler',
                'success': True, **trace, 'tenant_id': tenant_id,
            }, audit_sink)
            return {
                'ok': True,
                'data': result,
                'trace': trace,
                'explain': {'fallback': True, **trace},
            }
        handler = spec.contract['handler']
        result = self._call_isolated(
            spec, handler, params, context or {})
        trace = self._trace(
            spec, decision_type=decision_type, action=action,
            fallback=False)
        self._audit({
            'event': 'rule_extension.action_handler',
            'success': True, **trace, 'tenant_id': tenant_id,
        }, audit_sink)
        return {
            'ok': True,
            'data': result,
            'trace': trace,
            'explain': {
                'extension_id': spec.extension_id,
                'version': spec.version,
                'kind': spec.kind,
                'decision_type': decision_type,
                'action': action,
                'priority': spec.priority,
            },
        }


DEFAULT_EXTENSION_REGISTRY = ExtensionRegistry()


def register_extension(spec: Any) -> ExtensionSpec:
    return DEFAULT_EXTENSION_REGISTRY.register(spec)


def unregister_extension(extension_id: str) -> bool:
    return DEFAULT_EXTENSION_REGISTRY.remove(extension_id)


def load_extensions(specs: Iterable[Any], *, fail_fast: bool = False) -> List[Dict[str, Any]]:
    return DEFAULT_EXTENSION_REGISTRY.load(specs, fail_fast=fail_fast)


def bootstrap_extensions(
        specs: Iterable[Any] = (), *,
        registry: Optional['ExtensionRegistry'] = None,
        fail_fast: bool = False) -> Dict[str, Any]:
    """启动期唯一装载入口：只接收代码白名单 manifest，返回 health_summary。"""
    target = registry if registry is not None else DEFAULT_EXTENSION_REGISTRY
    if specs:
        target.load(specs, fail_fast=fail_fast)
    return target.health_summary()
