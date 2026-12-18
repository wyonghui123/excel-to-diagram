# -*- coding: utf-8 -*-
"""AI 工具覆盖层网关（EX-06）。

职责:
  · 加载 `meta/config/ai_tool_policy.yaml`；
  · 加载期校验 action_refs / permission 必须引用既有 YAML 声明（单一事实源，
    不允许覆盖层重复声明动作或权限）；
  · 默认拒绝：未登记工具、ai_allowed=false 的 write/execute 工具、调用者缺权限、
    跨租户、参数超长/非法结构一律拒绝并写审计（domain_audit）；
  · 不信任 `X-Agent-Id` 等客户端头：身份与权限只来自认证上下文显式入参。

禁止 AI 直接推进单据状态 / 触发写动作：execute/write 工具的 ai_allowed 必须 false，
网关对此做硬校验（配置层写错直接加载失败）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set

import yaml

from meta.core.domain_error import DomainError

ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = ROOT / 'meta' / 'config' / 'ai_tool_policy.yaml'
SCHEMA_DIR = ROOT / 'meta' / 'schemas'

WRITE_TYPES = frozenset({'write', 'execute'})
ALLOWED_TOOL_KEYS = frozenset({
    'type', 'ai_allowed', 'permission', 'action_refs', 'description',
    'max_params_bytes',
})


class AIToolPolicyError(Exception):
    """覆盖层配置非法（引用悬空 / 越权声明）。"""


class AIToolDenied(DomainError):
    code = 'ai_tool_denied'
    default_http_status = 403

    def __init__(self, message: str, data: Optional[Dict[str, Any]] = None):
        super().__init__('ai_tool_denied', message, 403, data or {})


_SCHEMA_INDEX_CACHE: Optional[Dict[str, Any]] = None
_POLICY_CACHE: Dict[str, Dict[str, Any]] = {}
_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)


def _schema_index() -> Dict[str, Any]:
    global _SCHEMA_INDEX_CACHE
    if _SCHEMA_INDEX_CACHE is not None:
        return _SCHEMA_INDEX_CACHE
    permissions: Set[str] = set()
    actions: Dict[str, str] = {}
    # AI 工具覆盖层只引用费控域动作/权限；仅解析费控 schema 并缓存（避免每次全量解析）
    for path in sorted(SCHEMA_DIR.glob('expense_*.yaml')):
        try:
            doc = yaml.load(path.read_text(encoding='utf-8'), Loader=_YAML_LOADER) or {}
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(doc, dict):
            continue
        for code in ((doc.get('authorization') or {}).get('permissions') or {}).values():
            if code:
                permissions.add(str(code))
        for item in doc.get('action_runtime') or []:
            if isinstance(item, dict) and item.get('action_ref'):
                actions[str(item['action_ref'])] = str(item.get('permission') or '')
    _SCHEMA_INDEX_CACHE = {'permissions': permissions, 'actions': actions}
    return _SCHEMA_INDEX_CACHE


def load_tool_policy(path: Optional[Path] = None,
                     index: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    policy_path = Path(path) if path else POLICY_PATH
    if index is None and policy_path == POLICY_PATH and str(policy_path) in _POLICY_CACHE:
        return _POLICY_CACHE[str(policy_path)]
    data = yaml.load(policy_path.read_text(encoding='utf-8'),
                     Loader=_YAML_LOADER) or {}
    if not isinstance(data, dict):
        raise AIToolPolicyError('ai_tool_policy 必须是映射')
    refs = index or _schema_index()
    tools = data.get('tools') or {}
    if not isinstance(tools, dict):
        raise AIToolPolicyError('tools 必须是映射')
    problems: List[str] = []
    for tool_id, tool in tools.items():
        if not isinstance(tool, dict):
            problems.append('%s 配置必须是映射' % tool_id)
            continue
        unknown = set(tool) - ALLOWED_TOOL_KEYS
        if unknown:
            problems.append('%s 含未知键: %s' % (tool_id, sorted(unknown)))
        tool_type = str(tool.get('type') or '').lower()
        if tool_type not in ('read', 'draft', 'write', 'execute'):
            problems.append('%s type 非法: %s' % (tool_id, tool_type))
        ai_allowed = tool.get('ai_allowed')
        if not isinstance(ai_allowed, bool):
            problems.append('%s ai_allowed 必须是布尔值' % tool_id)
        if tool_type in WRITE_TYPES and ai_allowed is not False:
            problems.append('%s 为 %s 工具，ai_allowed 必须为 false' % (
                tool_id, tool_type))
        permission = str(tool.get('permission') or '')
        if not permission:
            problems.append('%s 缺少 permission' % tool_id)
        elif permission not in refs['permissions']:
            problems.append('%s permission 未在 authorization.permissions 声明: %s'
                            % (tool_id, permission))
        action_refs = tool.get('action_refs') or []
        if not isinstance(action_refs, list):
            problems.append('%s action_refs 必须是列表' % tool_id)
            continue
        for action_ref in action_refs:
            if str(action_ref) not in refs['actions']:
                problems.append('%s action_ref 未在 action_runtime 声明: %s'
                                % (tool_id, action_ref))
            elif refs['actions'][str(action_ref)] != permission:
                problems.append('%s action_ref 权限与工具权限不一致: %s'
                                % (tool_id, action_ref))
    if problems:
        raise AIToolPolicyError('; '.join(problems))
    data['tools'] = tools
    if index is None and policy_path == POLICY_PATH:
        _POLICY_CACHE[str(policy_path)] = data
    return data


def _audit_denied(ds, tool_id: str, actor: Any, reason: str,
                  context: Optional[Dict[str, Any]] = None) -> None:
    if ds is None:
        return
    from meta.core.domain_audit import write_domain_audit
    try:
        write_domain_audit(
            ds, 'ai_tool', 0, 'ai_tool_denied', actor=actor,
            reason=reason, source='ai',
            extra_data={'tool_id': tool_id,
                        'requested_by': str(actor or ''),
                        'client_claimed': (context or {}).get('claimed_agent_id')},
            outcome='denied', log_category='security', log_level='WARNING')
    except Exception:  # noqa: BLE001 - 审计失败不掩盖拒绝
        pass


def invoke_ai_tool(tool_id: str, params: Any, context: Dict[str, Any],
                   *, ds=None,
                   handle: Optional[Callable[[str, Dict[str, Any], Dict[str, Any]], Any]] = None,
                   policy: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """统一 AI 工具入口：准入校验 → 审计拒绝/允许 → 执行只读或草稿处理器。"""
    ctx = dict(context or {})
    actor = ctx.get('actor') or ctx.get('user_id')
    policy_data = policy or load_tool_policy()
    tool = (policy_data.get('tools') or {}).get(tool_id)
    if not tool:
        _audit_denied(ds, tool_id, actor, 'tool_not_registered', ctx)
        raise AIToolDenied('AI 工具未登记（默认拒绝）: %s' % tool_id)
    tool_type = str(tool.get('type') or '').lower()
    if tool_type in WRITE_TYPES or tool.get('ai_allowed') is not True:
        _audit_denied(ds, tool_id, actor, 'ai_write_forbidden', ctx)
        raise AIToolDenied('AI 禁止直接执行写入/执行类工具: %s' % tool_id)
    permission = str(tool.get('permission') or '')
    granted = ctx.get('permissions') or ctx.get('user_permissions') or set()
    if isinstance(granted, str):
        granted = {granted}
    if permission not in {str(item) for item in granted}:
        _audit_denied(ds, tool_id, actor, 'permission_denied', ctx)
        raise AIToolDenied('缺少工具所需权限: %s' % permission)
    # 跨租户拒绝（显式 ctx tenant 必须等于当前平台租户；不读取客户端头）
    tenant_id = ctx.get('tenant_id')
    if tenant_id is not None:
        try:
            from meta.core.tenant_context import current_tenant_id
            current = current_tenant_id()
        except Exception:  # noqa: BLE001
            current = 1
        if int(tenant_id) != int(current):
            _audit_denied(ds, tool_id, actor, 'cross_tenant_denied', ctx)
            raise AIToolDenied('跨租户 AI 工具调用禁止')
    if not isinstance(params, dict):
        _audit_denied(ds, tool_id, actor, 'invalid_params', ctx)
        raise AIToolDenied('AI 工具参数必须是对象')
    max_bytes = int(tool.get('max_params_bytes')
                    or policy_data.get('max_params_bytes') or 8192)
    try:
        raw_size = len(json.dumps(params, ensure_ascii=False).encode('utf-8'))
    except (TypeError, ValueError):
        _audit_denied(ds, tool_id, actor, 'invalid_params', ctx)
        raise AIToolDenied('AI 工具参数不可序列化')
    if raw_size > max_bytes:
        _audit_denied(ds, tool_id, actor, 'params_too_large', ctx)
        raise AIToolDenied('AI 工具参数超过大小限制')
    # 额外防御：write/execute 动作在参数中出现也不触发执行（无执行通道）
    result: Any = None
    if handle is not None:
        result = handle(tool_id, params, ctx)
    if ds is not None:
        from meta.core.domain_audit import write_domain_audit
        write_domain_audit(
            ds, 'ai_tool', 0, 'ai_tool_invoked', actor=actor,
            reason='ok', source='ai',
            extra_data={'tool_id': tool_id, 'tool_type': tool_type},
            strict=False)
    return {'tool_id': tool_id, 'type': tool_type, 'permission': permission,
            'result': result}


__all__ = ['AIToolDenied', 'AIToolPolicyError', 'invoke_ai_tool',
           'load_tool_policy']
