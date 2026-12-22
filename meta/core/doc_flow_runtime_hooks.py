# -*- coding: utf-8 -*-
"""[L25 S5] DocFlow 运行期 code hook 注册与执行（spec §4.3）。

三类 hook（引擎唯一管线固定顺序）::

    check_hook  → kind=doc_flow_check_hook   创建前只读校验，可拒绝（零写入）
    map_hook    → kind=doc_flow_map_hook     声明式映射后字段覆盖/补充
    create_hook → kind=doc_flow_create_hook  事务内目标行存在后字段补丁
                                               （异常/非法 patch 整单回滚）

兼容旧 kind ``doc_flow_hook``（以 ``contract.hook = check|map|create`` 定位阶段）；
内置 ``doc_flow.hook.check/map/create`` 为 no-op 占位实现（旧规则不回归）。

安全边界:
  · 只能注册代码/配置白名单中的 callable（复用 ``rule_extensions`` 注册表），
    Customizing 包只携带 hook ID、不携带代码，租户不可上传脚本；
  · 未注册 / 禁用 / kind 不匹配 / 租户不在白名单 / 缺 callable / 加载异常
    运行期一律 fail-closed ``DOC_FLOW_HOOK_UNAVAILABLE``；
  · hook 只接收纯数据上下文（无 DB 连接/无事务对象），不得 commit/外部 IO/
    跨租户访问；
  · 返回结果统一做 schema 校验，字段按目标 BO 元数据白名单/只读/必填/类型复验。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable, Dict, List, Mapping, Optional

from meta.core.coercion import is_blank
from meta.core.rule_extensions import (
    DEFAULT_EXTENSION_REGISTRY, ExtensionRegistry, ExtensionSpec,
    SCRIPT_PAYLOAD_KEYS,
)

logger = logging.getLogger(__name__)

#: 固定执行阶段（顺序 owner：spec §4.3）
STAGES = ('check', 'map', 'create')

#: 阶段 → 注册 kind
STAGE_KIND: Dict[str, str] = {
    'check': 'doc_flow_check_hook',
    'map': 'doc_flow_map_hook',
    'create': 'doc_flow_create_hook',
}
KIND_STAGE: Dict[str, str] = {v: k for k, v in STAGE_KIND.items()}

#: 兼容旧 kind（CD-3 已注册扩展）
LEGACY_KIND = 'doc_flow_hook'

#: 规则列名 ↔ 阶段
STAGE_FIELD: Dict[str, str] = {
    'check': 'check_hook',
    'map': 'map_hook',
    'create': 'create_hook',
}
FIELD_STAGE: Dict[str, str] = {v: k for k, v in STAGE_FIELD.items()}

#: 旧 kind 通过 contract.stage 兼容映射
_LEGACY_STAGE_ALIASES: Dict[str, str] = {
    'check': 'pre_derive',
    'map': 'mapping',
    'create': 'post_create',
}

#: 稳定错误码（spec §4.2）
ERROR_UNAVAILABLE = 'DOC_FLOW_HOOK_UNAVAILABLE'
ERROR_RESULT_INVALID = 'DOC_FLOW_HOOK_RESULT_INVALID'
ERROR_FIELD_INVALID = 'DOC_FLOW_HOOK_FIELD_INVALID'
ERROR_PATCH_INVALID = 'DOC_FLOW_HOOK_PATCH_INVALID'
ERROR_CHECK_REJECTED = 'DOC_FLOW_CHECK_REJECTED'
ERROR_EXECUTION = 'DOC_FLOW_HOOK_ERROR'

#: 发运估算 → 运费单行 映射 hook（L25 S6 销售履约试点注册代码扩展）
HOOK_DELIVERY_FREIGHT_LINE_MAP = 'doc_flow.hook.delivery_freight_line_map'


def _map_delivery_freight_line(ctx: Mapping[str, Any]) -> Dict[str, Any]:
    """发运估算 → 运费单行：计费数量/单价/说明（与 FreightOrderService 旧公式等价）。"""
    values = ((ctx.get('source') or {}).get('values') or {})

    def _n(key: str) -> float:
        raw = values.get(key)
        if raw in (None, ''):
            return 0.0
        try:
            return float(raw)
        except (TypeError, ValueError):
            return 0.0

    weight = _n('chargeable_weight')
    trips = _n('trip_count')
    estimate = _n('estimated_freight_amount')
    qty = (round(weight * trips + 0.0, 4)
           if weight > 0 and trips > 0 else 1.0)
    unit_price = round(estimate / qty + 0.0, 4) if estimate > 0 else 0.0
    fields: Dict[str, Any] = {
        'description': '发运 %s 运费（估算 %s）'
                       % (values.get('delivery_no'), estimate or '未给'),
        'qty': qty,
        'unit_price': unit_price,
    }
    if values.get('rate_record_id') not in (None, ''):
        fields['rate_record_id'] = values.get('rate_record_id')
    return {'fields': fields, 'issues': []}


#: 内置 hook 标识（空实现占位，保持旧规则兼容）
BUILTIN_HOOK_IDS = (
    'doc_flow.hook.check',
    'doc_flow.hook.map',
    'doc_flow.hook.create',
    HOOK_DELIVERY_FREIGHT_LINE_MAP,
)

BUILTIN_HOOK_SPECS = (
    {
        'extension_id': 'doc_flow.hook.check',
        'kind': LEGACY_KIND,
        'version': '1.0.0',
        'owner': 'doc_flow_runtime_hooks',
        'capabilities': ('check',),
        'contract': {'hook': 'check', 'stage': 'pre_derive', 'builtin': True,
                     'purpose': '转单派生前置校验钩子（内置 no-op）'},
    },
    {
        'extension_id': 'doc_flow.hook.map',
        'kind': LEGACY_KIND,
        'version': '1.0.0',
        'owner': 'doc_flow_runtime_hooks',
        'capabilities': ('map',),
        'contract': {'hook': 'map', 'stage': 'mapping', 'builtin': True,
                     'purpose': '转单字段映射钩子（内置 no-op）'},
    },
    {
        'extension_id': 'doc_flow.hook.create',
        'kind': LEGACY_KIND,
        'version': '1.0.0',
        'owner': 'doc_flow_runtime_hooks',
        'capabilities': ('create',),
        'contract': {'hook': 'create', 'stage': 'post_create', 'builtin': True,
                     'purpose': '转单创建后置钩子（内置 no-op）'},
    },
    {
        'extension_id': HOOK_DELIVERY_FREIGHT_LINE_MAP,
        'kind': STAGE_KIND['map'],
        'version': '1.0.0',
        'owner': 'freight_order_service',
        'capabilities': ('map',),
        'contract': {'stage': 'map',
                     'purpose': '发运估算→运费单行计费数量/单价/说明（S6 试点）',
                     'callable': _map_delivery_freight_line},
    },
)


class DocFlowHookError(ValueError):
    """hook 运行期错误（稳定 code + stage/hook_id + 结构化 details）。"""

    def __init__(self, code: str, message: str, *,
                 hook_id: str = '', stage: str = '',
                 details: Optional[Mapping[str, Any]] = None):
        self.code = code
        self.message = message
        self.hook_id = hook_id
        self.stage = stage
        self.details = dict(details or {})
        super().__init__('[%s] %s' % (code, message))


# ─────────────────────────────────────────────────────────────────────────────
# 上下文 / 结果契约
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class HookContext:
    """hook 调用上下文（纯数据；不暴露 DB 连接/事务对象）。

    payload 结构::

        {
          'stage': 'check'|'map'|'create',
          'rule': {...},                     # 生效规则快照
          'tenant_id': 0,
          'source': {'bo', 'id', 'item', 'values': {field_id: value}},
          'head':   {'bo', 'id'} | {},
          'target': {...},                   # 阶段相关候选/已建目标信息
          'derived_by': '',
          'now': '',
        }
    """

    stage: str
    rule: Dict[str, Any]
    tenant_id: int = 0
    source: Dict[str, Any] = field(default_factory=dict)
    head: Dict[str, Any] = field(default_factory=dict)
    target: Dict[str, Any] = field(default_factory=dict)
    derived_by: str = ''
    now: str = ''

    def to_payload(self) -> Dict[str, Any]:
        return {
            'stage': self.stage,
            'rule': dict(self.rule or {}),
            'tenant_id': int(self.tenant_id or 0),
            'source': dict(self.source or {}),
            'head': dict(self.head or {}),
            'target': dict(self.target or {}),
            'derived_by': self.derived_by or '',
            'now': self.now or '',
        }


@dataclass
class ResolvedHook:
    """已解析的可用 hook（注册项 + 可调用实现）。"""

    stage: str
    extension_id: str
    kind: str
    version: str
    owner: str
    fn: Callable[[Mapping[str, Any]], Any]
    spec: Any = field(default=None, repr=False, compare=False)


# ─────────────────────────────────────────────────────────────────────────────
# 内置 no-op 实现
# ─────────────────────────────────────────────────────────────────────────────

def _noop_check(_ctx: Mapping[str, Any]) -> Dict[str, Any]:
    return {'allowed': True, 'issues': []}


def _noop_map(_ctx: Mapping[str, Any]) -> Dict[str, Any]:
    return {'fields': {}, 'issues': []}


def _noop_create(_ctx: Mapping[str, Any]) -> Dict[str, Any]:
    return {'patches': [], 'issues': []}


_BUILTIN_NOOP: Dict[str, Callable[[Mapping[str, Any]], Any]] = {
    'check': _noop_check,
    'map': _noop_map,
    'create': _noop_create,
}


# ─────────────────────────────────────────────────────────────────────────────
# 注册表：内置注册 / 注册辅助 / 解析 / 可用性
# ─────────────────────────────────────────────────────────────────────────────

def ensure_builtin_hooks(registry: Optional[ExtensionRegistry] = None) -> None:
    """幂等注册内置单据流 hook（启动/校验前调用）。"""
    target = registry if registry is not None else DEFAULT_EXTENSION_REGISTRY
    for raw in BUILTIN_HOOK_SPECS:
        if target.get(raw['extension_id']) is None:
            target.register(dict(raw))


def register_runtime_hook(
        extension_id: str, *, stage: str,
        fn: Callable[[Mapping[str, Any]], Any],
        version: str = '1.0.0',
        owner: str = 'doc_flow_runtime_hooks',
        purpose: str = '',
        tenant_scope: Any = '*',
        enabled: bool = True,
        platform_compat: Optional[str] = None,
        registry: Optional[ExtensionRegistry] = None,
) -> ExtensionSpec:
    """注册一个运行期 hook（kind 由 stage 决定；callable 必填）。"""
    if stage not in STAGE_KIND:
        raise ValueError('未知 hook stage: %r' % (stage,))
    if not callable(fn):
        raise ValueError('hook callable 必须可调用')
    spec = {
        'extension_id': extension_id,
        'kind': STAGE_KIND[stage],
        'version': version,
        'owner': owner,
        'capabilities': (stage,),
        'tenant_scope': tenant_scope,
        'enabled': enabled,
        'platform_compat': platform_compat,
        'contract': {'stage': stage, 'purpose': purpose, 'callable': fn},
    }
    target = registry if registry is not None else DEFAULT_EXTENSION_REGISTRY
    return target.register(spec)


def unregister_runtime_hook(
        extension_id: str,
        registry: Optional[ExtensionRegistry] = None) -> bool:
    """注销 hook（测试/热卸载用）；返回是否存在并被移除。"""
    target = registry if registry is not None else DEFAULT_EXTENSION_REGISTRY
    remove = getattr(target, 'remove', None)
    if callable(remove):
        return bool(remove(extension_id))
    return False


def _spec_stage(spec: ExtensionSpec) -> str:
    """注册项对应的执行阶段（非 doc flow hook 返回空串）。"""
    if spec.kind in KIND_STAGE:
        return KIND_STAGE[spec.kind]
    if spec.kind == LEGACY_KIND:
        legacy = str(spec.contract.get('hook') or '').strip().lower()
        if legacy in STAGE_KIND:
            return legacy
        stage_alias = str(spec.contract.get('stage') or '').strip().lower()
        for stage, alias in _LEGACY_STAGE_ALIASES.items():
            if stage_alias == alias:
                return stage
    return ''


def list_hook_options(*, tenant_id: Optional[int] = None,
                      registry: Optional[ExtensionRegistry] = None
                      ) -> Dict[str, List[Dict[str, Any]]]:
    """[S7-07] 返回各阶段可选 hook 注册项（仅 ID/版本/用途，不暴露 callable）。"""
    if registry is None:
        ensure_builtin_hooks()
    target = registry if registry is not None else DEFAULT_EXTENSION_REGISTRY
    options: Dict[str, List[Dict[str, Any]]] = {
        stage: [] for stage in STAGE_KIND}
    for manifest in target.manifests():
        kind = str(manifest.get('kind') or '')
        stage = KIND_STAGE.get(kind)
        if not stage:
            continue
        spec = target.get(str(manifest.get('extension_id') or ''))
        if spec is None or not spec.enabled:
            continue
        if tenant_id is not None and not target.is_tenant_allowed(
                spec, tenant_id):
            continue
        options[stage].append({
            'hook_id': spec.extension_id,
            'version': spec.version,
            'purpose': str(spec.contract.get('purpose') or ''),
        })
    for stage in options:
        options[stage].sort(key=lambda item: item['hook_id'])
    return options


def hook_kind_matches_stage(spec: ExtensionSpec, stage: str) -> bool:
    """注册项 kind/contract 是否与阶段匹配（不检查可用性）。"""
    return bool(stage) and _spec_stage(spec) == stage


def is_registered_hook(hook_id: Any, *, stage: Optional[str] = None,
                       registry: Optional[ExtensionRegistry] = None) -> bool:
    """hook 标识是否解析到已启用的 doc flow hook 注册项。

    ``stage`` 为空时接受任一 doc flow hook kind（含旧 kind）；指定 stage 时
    必须是该阶段对应 kind（或旧 kind 且 contract.hook/stage 匹配）。
    """
    if registry is None:
        ensure_builtin_hooks()
    target = registry if registry is not None else DEFAULT_EXTENSION_REGISTRY
    text = str(hook_id or '').strip()
    if not text:
        return True  # 空 = 未使用 hook
    spec = target.get(text)
    if spec is None or not spec.enabled:
        return False
    if stage is None:
        return spec.kind == LEGACY_KIND or spec.kind in KIND_STAGE
    return hook_kind_matches_stage(spec, stage)


def resolve_hook(
        stage: str, hook_id: Any, *,
        tenant_id: Optional[int] = None,
        registry: Optional[ExtensionRegistry] = None,
) -> Optional[ResolvedHook]:
    """解析并校验 hook 可用性；空 hook_id 返回 None；不可用一律 fail-closed。"""
    if stage not in STAGE_KIND:
        raise ValueError('未知 hook stage: %r' % (stage,))
    text = str(hook_id or '').strip()
    if not text:
        return None
    if registry is None:
        ensure_builtin_hooks()
        target = DEFAULT_EXTENSION_REGISTRY
    else:
        target = registry
    spec = target.get(text)
    if spec is None:
        raise DocFlowHookError(
            ERROR_UNAVAILABLE,
            '%s=%r 未在 rule_extensions 注册' % (STAGE_FIELD[stage], text),
            hook_id=text, stage=stage,
            details={'reason': 'unregistered', 'expected_kind': STAGE_KIND[stage]})
    if not spec.enabled:
        raise DocFlowHookError(
            ERROR_UNAVAILABLE,
            'hook %r 已禁用（enabled=false）' % (text,),
            hook_id=text, stage=stage,
            details={'reason': 'disabled'})
    if not hook_kind_matches_stage(spec, stage):
        raise DocFlowHookError(
            ERROR_UNAVAILABLE,
            'hook %r kind=%s 与阶段 %s(%s) 不匹配'
            % (text, spec.kind, stage, STAGE_KIND[stage]),
            hook_id=text, stage=stage,
            details={'reason': 'kind_mismatch', 'kind': spec.kind,
                     'expected_kind': STAGE_KIND[stage]})
    if tenant_id is not None and not target.is_tenant_allowed(spec, tenant_id):
        raise DocFlowHookError(
            ERROR_UNAVAILABLE,
            '租户 %r 不在 hook %r 白名单' % (tenant_id, text),
            hook_id=text, stage=stage,
            details={'reason': 'tenant_denied', 'tenant_id': tenant_id})
    fn = spec.contract.get('callable')
    if not callable(fn):
        is_builtin_noop = (
            spec.kind == LEGACY_KIND and bool(spec.contract.get('builtin')))
        if is_builtin_noop:
            fn = _BUILTIN_NOOP[stage]
        else:
            raise DocFlowHookError(
                ERROR_UNAVAILABLE,
                'hook %r 缺少可调用实现（仅允许平台注册代码扩展）' % (text,),
                hook_id=text, stage=stage,
                details={'reason': 'no_callable'})
    return ResolvedHook(
        stage=stage,
        extension_id=spec.extension_id,
        kind=spec.kind,
        version=spec.version,
        owner=spec.owner,
        fn=fn,
        spec=spec,
    )


def hook_availability(
        stage: str, hook_id: Any, *,
        tenant_id: Optional[int] = None,
        registry: Optional[ExtensionRegistry] = None,
) -> Dict[str, Any]:
    """只读可用性摘要（validate/simulate/工作台提示用，不执行 hook）。"""
    text = str(hook_id or '').strip()
    if not text:
        return {'declared': False, 'hook_id': '', 'stage': stage,
                'available': True, 'expected_kind': STAGE_KIND[stage]}
    try:
        resolved = resolve_hook(
            stage, text, tenant_id=tenant_id, registry=registry)
    except DocFlowHookError as exc:
        return {
            'declared': True,
            'hook_id': text,
            'stage': stage,
            'available': False,
            'code': exc.code,
            'message': exc.message,
            'details': dict(exc.details),
            'expected_kind': STAGE_KIND[stage],
        }
    return {
        'declared': True,
        'hook_id': text,
        'stage': stage,
        'available': True,
        'extension_id': resolved.extension_id,
        'kind': resolved.kind,
        'version': resolved.version,
        'owner': resolved.owner,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 结果 schema 校验
# ─────────────────────────────────────────────────────────────────────────────

def _normalize_issues(raw_issues: Any, *, stage: str,
                      hook_id: str) -> List[Dict[str, Any]]:
    if raw_issues is None:
        return []
    if isinstance(raw_issues, (str, Mapping)):
        raw_issues = [raw_issues]
    if not isinstance(raw_issues, (list, tuple)):
        raise DocFlowHookError(
            ERROR_RESULT_INVALID,
            '%s hook %r 返回 issues 必须为数组' % (stage, hook_id),
            hook_id=hook_id, stage=stage)
    out: List[Dict[str, Any]] = []
    for item in raw_issues:
        if isinstance(item, str):
            out.append({'code': 'HOOK_ISSUE', 'message': item,
                        'severity': 'error'})
            continue
        if not isinstance(item, Mapping):
            raise DocFlowHookError(
                ERROR_RESULT_INVALID,
                '%s hook %r 的 issues 项必须为对象或字符串' % (stage, hook_id),
                hook_id=hook_id, stage=stage)
        issue = {
            'code': str(item.get('code') or 'HOOK_ISSUE'),
            'message': str(item.get('message') or ''),
            'severity': str(item.get('severity') or 'error'),
        }
        for key in ('field', 'path'):
            if item.get(key):
                issue[key] = str(item[key])
        out.append(issue)
    return out


def _invoke(resolved: ResolvedHook, ctx: HookContext) -> Mapping[str, Any]:
    payload = ctx.to_payload()
    try:
        raw = resolved.fn(payload)
    except DocFlowHookError:
        raise
    except Exception as exc:  # noqa: BLE001 - 扩展失败隔离（fail-closed）
        raise DocFlowHookError(
            ERROR_EXECUTION,
            '%s hook %r 执行异常: %s' % (
                resolved.stage, resolved.extension_id, exc),
            hook_id=resolved.extension_id, stage=resolved.stage,
            details={'reason': 'exception', 'error': str(exc)}) from exc
    if not isinstance(raw, Mapping):
        raise DocFlowHookError(
            ERROR_RESULT_INVALID,
            '%s hook %r 返回必须为对象' % (
                resolved.stage, resolved.extension_id),
            hook_id=resolved.extension_id, stage=resolved.stage)
    return raw


def _trace(resolved: ResolvedHook, **extra: Any) -> Dict[str, Any]:
    trace = {
        'stage': resolved.stage,
        'hook_id': resolved.extension_id,
        'extension_id': resolved.extension_id,
        'kind': resolved.kind,
        'version': resolved.version,
        'owner': resolved.owner,
    }
    trace.update(extra)
    return trace


# ─────────────────────────────────────────────────────────────────────────────
# 目标字段元数据校验（白名单/只读/必填/类型）
# ─────────────────────────────────────────────────────────────────────────────

_TYPE_FAMILIES: Dict[str, str] = {
    'string': 'text', 'text': 'text',
    'integer': 'number', 'int': 'number', 'float': 'number',
    'number': 'number', 'decimal': 'number', 'money': 'number',
    'boolean': 'boolean', 'bool': 'boolean',
    'datetime': 'datetime', 'date': 'datetime', 'timestamp': 'datetime',
    'json': 'json', 'object': 'json', 'array': 'json',
}


def _field_family(field_obj: Any) -> str:
    raw = getattr(field_obj, 'field_type', None)
    text = str(getattr(raw, 'value', raw) or '').strip().lower()
    return _TYPE_FAMILIES.get(text, '')


def _value_matches_family(family: str, value: Any) -> bool:
    if value is None:
        return True
    if not family:
        return True  # 未知类型不阻断（发布期由类型兼容矩阵把关）
    if family == 'text':
        return isinstance(value, (str, int, float, Decimal, bool))
    if family == 'number':
        if isinstance(value, bool):
            return False
        if isinstance(value, (int, float, Decimal)):
            return True
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return False
            try:
                float(text)
                return True
            except ValueError:
                return False
        return False
    if family == 'boolean':
        if isinstance(value, bool):
            return True
        if isinstance(value, int) and value in (0, 1):
            return True
        return isinstance(value, str) and value.strip().lower() in (
            '0', '1', 'true', 'false')
    if family == 'datetime':
        return isinstance(value, (str, date, datetime))
    if family == 'json':
        return isinstance(value, (dict, list, tuple, str))
    return True


def _is_readonly_field(field_obj: Any) -> bool:
    if getattr(field_obj, 'computed', False):
        return True
    ui = getattr(field_obj, 'ui', None)
    if ui is not None and bool(getattr(ui, 'readonly', False)):
        return True
    semantics = getattr(field_obj, 'semantics', None)
    if semantics is not None and bool(
            getattr(semantics, 'readonly_always', False)):
        return True
    return False


def _is_persistent_field(field_obj: Any) -> bool:
    storage = getattr(field_obj, 'storage', None)
    storage_val = str(getattr(storage, 'value', storage) or 'stored').lower()
    return storage_val == 'stored'


def validate_hook_fields(
        target_obj: Any, fields: Any, *, stage: str,
        hook_id: str = '') -> Dict[str, Any]:
    """按目标 BO 元数据校验 hook 返回字段；返回 ``{db_column: value}``。"""
    if not isinstance(fields, Mapping):
        raise DocFlowHookError(
            ERROR_FIELD_INVALID,
            '%s hook %r 的 fields 必须为对象' % (stage, hook_id),
            hook_id=hook_id, stage=stage)
    db_values: Dict[str, Any] = {}
    for raw_key, value in fields.items():
        fid = str(raw_key or '').strip()
        field_obj = target_obj.get_field(fid) if fid else None
        if field_obj is None:
            raise DocFlowHookError(
                ERROR_FIELD_INVALID,
                '%s hook %r 返回字段 %r 不在目标 BO %s 元数据'
                % (stage, hook_id, fid, getattr(target_obj, 'id', '')),
                hook_id=hook_id, stage=stage,
                details={'field': fid, 'reason': 'unknown_field',
                         'target_bo': getattr(target_obj, 'id', '')})
        if fid == 'id' or getattr(field_obj, 'db_column', '') == 'id':
            raise DocFlowHookError(
                ERROR_FIELD_INVALID,
                '%s hook %r 不允许写主键字段 id' % (stage, hook_id),
                hook_id=hook_id, stage=stage,
                details={'field': fid, 'reason': 'primary_key'})
        if not _is_persistent_field(field_obj):
            raise DocFlowHookError(
                ERROR_FIELD_INVALID,
                '%s hook %r 字段 %r 非存储字段（不可写）' % (stage, hook_id, fid),
                hook_id=hook_id, stage=stage,
                details={'field': fid, 'reason': 'not_persistent'})
        if _is_readonly_field(field_obj):
            raise DocFlowHookError(
                ERROR_FIELD_INVALID,
                '%s hook %r 字段 %r 为只读/计算字段（不可写）'
                % (stage, hook_id, fid),
                hook_id=hook_id, stage=stage,
                details={'field': fid, 'reason': 'readonly'})
        family = _field_family(field_obj)
        if not _value_matches_family(family, value):
            raise DocFlowHookError(
                ERROR_FIELD_INVALID,
                '%s hook %r 字段 %r 值类型不兼容（目标类型族 %s）'
                % (stage, hook_id, fid, family or 'unknown'),
                hook_id=hook_id, stage=stage,
                details={'field': fid, 'reason': 'type_mismatch',
                         'family': family})
        if (getattr(field_obj, 'required', False) and is_blank(value)
                and getattr(field_obj, 'default', None) is None):
            raise DocFlowHookError(
                ERROR_FIELD_INVALID,
                '%s hook %r 必填字段 %r 不能为空' % (stage, hook_id, fid),
                hook_id=hook_id, stage=stage,
                details={'field': fid, 'reason': 'required_blank'})
        db_values[field_obj.db_column] = value
    return db_values


def check_required_fields(target_obj: Any, row_data: Mapping[str, Any], *,
                          stage: str = 'map', hook_id: str = '') -> None:
    """合并 hook 字段后复验目标必填字段（按 db_column 检查）。"""
    for field_obj in target_obj.get_persistent_fields():
        if not getattr(field_obj, 'required', False):
            continue
        if field_obj.id == 'id':
            continue
        if getattr(field_obj, 'default', None) is not None:
            continue
        if is_blank(row_data.get(field_obj.db_column)):
            raise DocFlowHookError(
                ERROR_FIELD_INVALID,
                '%s hook %r 处理后目标必填字段 %r 为空'
                % (stage, hook_id, field_obj.id),
                hook_id=hook_id, stage=stage,
                details={'field': field_obj.id, 'reason': 'required_missing'})


# ─────────────────────────────────────────────────────────────────────────────
# 三阶段执行入口
# ─────────────────────────────────────────────────────────────────────────────

def run_check_hook(
        hook_id: Any, ctx: HookContext, *,
        tenant_id: Optional[int] = None,
        registry: Optional[ExtensionRegistry] = None,
) -> Optional[Dict[str, Any]]:
    """执行 check_hook：返回 ``{allowed, issues, ...trace}``；未声明返回 None。"""
    resolved = resolve_hook(
        'check', hook_id, tenant_id=tenant_id, registry=registry)
    if resolved is None:
        return None
    raw = _invoke(resolved, ctx)
    allowed = raw.get('allowed')
    if not isinstance(allowed, bool):
        raise DocFlowHookError(
            ERROR_RESULT_INVALID,
            'check hook %r 必须返回 allowed(bool)' % resolved.extension_id,
            hook_id=resolved.extension_id, stage='check')
    issues = _normalize_issues(
        raw.get('issues'), stage='check', hook_id=resolved.extension_id)
    return _trace(resolved, allowed=allowed, issues=issues)


def run_map_hook(
        hook_id: Any, ctx: HookContext, target_obj: Any, *,
        tenant_id: Optional[int] = None,
        registry: Optional[ExtensionRegistry] = None,
) -> Optional[Dict[str, Any]]:
    """执行 map_hook：返回 ``{db_values, issues, ...trace}``；未声明返回 None。

    ``fields`` 已按目标 BO 元数据白名单/只读/必填/类型复验；非法即 fail-closed。
    """
    resolved = resolve_hook(
        'map', hook_id, tenant_id=tenant_id, registry=registry)
    if resolved is None:
        return None
    raw = _invoke(resolved, ctx)
    if 'fields' not in raw or not isinstance(raw.get('fields'), Mapping):
        raise DocFlowHookError(
            ERROR_RESULT_INVALID,
            'map hook %r 必须返回 fields 对象' % resolved.extension_id,
            hook_id=resolved.extension_id, stage='map')
    issues = _normalize_issues(
        raw.get('issues'), stage='map', hook_id=resolved.extension_id)
    db_values = validate_hook_fields(
        target_obj, raw.get('fields'), stage='map',
        hook_id=resolved.extension_id)
    return _trace(resolved, db_values=db_values, issues=issues)


def run_create_hook(
        hook_id: Any, ctx: HookContext, *,
        header_obj: Any, header_id: Any,
        line_obj: Any = None, line_id: Any = None,
        tenant_id: Optional[int] = None,
        registry: Optional[ExtensionRegistry] = None,
) -> Optional[Dict[str, Any]]:
    """执行 create_hook：返回已校验 ``patches`` 描述；未声明返回 None。

    每个 patch 形如 ``{'target': 'header'|'line', 'id': ..., 'table': ...,
    'db_values': {db_column: value}}``，由调用方在事务内执行 UPDATE；
    非法 target/id/字段/类型/只读/必填一律 fail-closed。
    """
    resolved = resolve_hook(
        'create', hook_id, tenant_id=tenant_id, registry=registry)
    if resolved is None:
        return None
    raw = _invoke(resolved, ctx)
    raw_patches = raw.get('patches', [])
    if raw_patches is None:
        raw_patches = []
    if not isinstance(raw_patches, (list, tuple)):
        raise DocFlowHookError(
            ERROR_RESULT_INVALID,
            'create hook %r 返回 patches 必须为数组' % resolved.extension_id,
            hook_id=resolved.extension_id, stage='create')
    issues = _normalize_issues(
        raw.get('issues'), stage='create', hook_id=resolved.extension_id)
    patches: List[Dict[str, Any]] = []
    for raw_patch in raw_patches:
        if not isinstance(raw_patch, Mapping):
            raise DocFlowHookError(
                ERROR_RESULT_INVALID,
                'create hook %r 的 patches 项必须为对象' % resolved.extension_id,
                hook_id=resolved.extension_id, stage='create')
        target = str(raw_patch.get('target') or '').strip().lower()
        if target not in ('header', 'line'):
            raise DocFlowHookError(
                ERROR_PATCH_INVALID,
                'create hook %r patch.target 仅支持 header/line，实际: %r'
                % (resolved.extension_id, raw_patch.get('target')),
                hook_id=resolved.extension_id, stage='create',
                details={'target': raw_patch.get('target')})
        obj, expected_id = (
            (header_obj, header_id) if target == 'header'
            else (line_obj, line_id))
        if obj is None or expected_id is None:
            raise DocFlowHookError(
                ERROR_PATCH_INVALID,
                'create hook %r 无法 patch target=%s（本次派生无该目标行）'
                % (resolved.extension_id, target),
                hook_id=resolved.extension_id, stage='create',
                details={'target': target})
        patch_id = raw_patch.get('id')
        if patch_id in (None, ''):
            patch_id = expected_id
        if str(patch_id) != str(expected_id):
            raise DocFlowHookError(
                ERROR_PATCH_INVALID,
                'create hook %r patch.id=%r 与本次派生目标行 id=%r 不一致'
                % (resolved.extension_id, patch_id, expected_id),
                hook_id=resolved.extension_id, stage='create',
                details={'target': target, 'id': patch_id,
                         'expected_id': expected_id})
        if 'fields' not in raw_patch:
            raise DocFlowHookError(
                ERROR_PATCH_INVALID,
                'create hook %r patch 缺少 fields' % resolved.extension_id,
                hook_id=resolved.extension_id, stage='create')
        db_values = validate_hook_fields(
            obj, raw_patch.get('fields'), stage='create',
            hook_id=resolved.extension_id)
        patches.append({
            'target': target,
            'id': expected_id,
            'table': obj.table_name,
            'db_values': db_values,
        })
    return _trace(resolved, patches=patches, issues=issues)


def assert_no_script_payload(payload: Any, *, path: str = '') -> None:
    """租户包/规则载荷禁止携带可执行脚本/代码键（递归检查）。"""
    if isinstance(payload, Mapping):
        for key, value in payload.items():
            lowered = str(key).strip().lower()
            if (lowered in SCRIPT_PAYLOAD_KEYS
                    and value not in (None, '', (), [], {})):
                raise DocFlowHookError(
                    ERROR_RESULT_INVALID,
                    'hook/包载荷禁止携带可执行脚本/代码字段: %s%s'
                    % (path, key),
                    details={'path': path, 'key': str(key)})
            assert_no_script_payload(value, path='%s%s.' % (path, key))
    elif isinstance(payload, (list, tuple)):
        for index, item in enumerate(payload):
            assert_no_script_payload(item, path='%s[%d].' % (path, index))
