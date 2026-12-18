# -*- coding: utf-8 -*-
"""SSC 域 Adapter 注册表与状态变化分发（业务单据即请求模式）。

依据: docs/specs/spec-shared-service-center-object-model-2026-10-31.md §8.2 / §8.7
口径:
  · 域对象通过 YAML 顶层 `shared_service:` 声明 open_on / close_on / action_permission；
  · 域 Service 状态迁移后调用 `dispatch_state_change`（同一事务）：
      - 进入 open_on.state → adapter.on_open（audit_pending 开单等）；
      - 进入 close_on.states → adapter.on_close（域动作完成后关单）；
  · SSC 内核不写域状态字段，域状态只由域 Service 负责；
  · 旧环境未执行 v614（缺 assignment_groups/tasks 等）或目录项未配置时跳过，不破坏旧链路。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.domain_repo import table_exists

from meta.services.shared_service_common import (
    EVENT_TABLE,
    MILESTONE_TABLE,
    TASK_TABLE,
    get_shared_service_profile,
    parse_json_value,
)

_ADAPTERS: Dict[str, Any] = {}

ACTION_OUTCOME_REASON = {
    'return': 'returned',
    'returned': 'returned',
    'reject': 'rejected',
    'rejected': 'rejected',
    'withdraw': 'withdrawn',
    'withdrawn': 'withdrawn',
    'cancel': 'cancelled',
    'cancelled': 'cancelled',
    'audit': 'approved',
    'approve': 'approved',
    'approve_after_audit': 'approved',
    'approve_route_no_approval': 'approved',
    'audit_approve': 'approved',
}


class SharedServiceDomainAdapter:
    """域 Adapter 基类：业务单据即请求模式的域侧契约。"""

    object_type: str = ''
    DEFAULT_PROJECTION_FIELDS: tuple = ()

    def __init__(self, object_type: str):
        self.object_type = object_type
        self.profile = get_shared_service_profile(object_type)

    def load_source(self, ds, source_id: Any) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def resolve_requester_org_id(self, ds, source_id: Any) -> Optional[int]:
        return None

    def resolve_open_context(self, ds, source_id: Any) -> Dict[str, Any]:
        raise NotImplementedError

    def on_open(self, ds, source_id: Any, context: Optional[Dict[str, Any]] = None,
                actor: Any = None) -> Dict[str, Any]:
        raise NotImplementedError

    def on_close(self, ds, source_id: Any, *, outcome: Optional[str] = None,
                 outcome_reason_code: Optional[str] = None,
                 task_id: Any = None, manual_intervention: Optional[bool] = True,
                 actor: Any = None, state_action: Optional[str] = None) -> Dict[str, Any]:
        raise NotImplementedError

    def validate_action(self, ds, source_id: Any, task_id: Any,
                        action_code: str) -> bool:
        return True

    def on_exception_escalate(self, ds, source_id: Any, request_id: Any = None,
                              payload: Any = None, actor: Any = None) -> Dict[str, Any]:
        return {'recorded': False, 'reason': 'optional_hook_not_enabled'}

    def on_quality_issue(self, ds, source_id: Any, *, plan_id: Any = None,
                         inspection_task_id: Any = None,
                         rectification_task_id: Any = None,
                         result_payload: Any = None,
                         actor: Any = None) -> Dict[str, Any]:
        """质量抽检不合格钩子：域侧写 finding/审计（可选，不直接改域状态）。"""
        return {'recorded': False, 'reason': 'optional_hook_not_enabled'}

    def on_rectification_closed(self, ds, source_id: Any, *, plan_id: Any = None,
                                inspection_task_id: Any = None,
                                rectification_task_id: Any = None,
                                resolution: Any = None,
                                actor: Any = None) -> Dict[str, Any]:
        """整改关闭回调钩子：域侧回写 finding/审计（可选）。"""
        return {'recorded': False, 'reason': 'optional_hook_not_enabled'}

    def can_requester_view_source(self, ds, row: Dict[str, Any],
                                  requester_id: Any) -> bool:
        return True


def register_adapter(adapter: Any) -> None:
    _ADAPTERS[str(adapter.object_type)] = adapter


def get_adapter(object_type: str) -> Optional[Any]:
    key = str(object_type or '')
    if key in _ADAPTERS:
        return _ADAPTERS[key]
    if key == 'expense_claim':
        try:
            from meta.services.expense_shared_service_adapter import ExpenseClaimSharedServiceAdapter
            register_adapter(ExpenseClaimSharedServiceAdapter())
        except Exception:  # noqa: BLE001
            return None
    elif key == 'expense_payment':
        try:
            from meta.services.payment_shared_service_adapter import ExpensePaymentSharedServiceAdapter
            register_adapter(ExpensePaymentSharedServiceAdapter())
        except Exception:  # noqa: BLE001
            return None
    return _ADAPTERS.get(key)


def outcome_reason_code_for(state: str, action: Optional[str] = None) -> str:
    if action and str(action) in ACTION_OUTCOME_REASON:
        return ACTION_OUTCOME_REASON[str(action)]
    if action and str(action).lower() in ACTION_OUTCOME_REASON:
        return ACTION_OUTCOME_REASON[str(action).lower()]
    return str(state or 'closed')


def _ssc_runtime_ready(ds, profile: Dict[str, Any]) -> bool:
    for table in (TASK_TABLE, MILESTONE_TABLE, EVENT_TABLE, 'assignment_groups'):
        if not table_exists(ds, table):
            return False
    catalog_code = profile.get('catalog_item_code')
    if catalog_code and table_exists(ds, 'service_catalog_items'):
        row = ds.execute(
            'SELECT id, default_queue_id FROM service_catalog_items WHERE code = ?',
            (str(catalog_code),)).fetchone()
        if not row:
            return False
        # 未绑定默认队列 = 共享服务未配置，按未启用安全跳过（不阻断域提交）
        if row[1] in (None, ''):
            return False
    return True


def dispatch_state_change(ds, object_type: str, source_id: Any,
                          new_state: str, action: Optional[str] = None,
                          actor: Any = None) -> Optional[Dict[str, Any]]:
    """域状态变化后的 SSC 适配分发（同一事务；未启用/未就绪时安全跳过）。"""
    profile = get_shared_service_profile(object_type)
    if not profile.get('enabled'):
        return None
    if not _ssc_runtime_ready(ds, profile):
        return None
    adapter = get_adapter(object_type)
    if adapter is None:
        return None
    open_state = None
    open_on = profile.get('open_on') or {}
    if isinstance(open_on, dict):
        open_state = open_on.get('state')
    close_states: List[str] = []
    close_on = profile.get('close_on') or {}
    if isinstance(close_on, dict):
        close_states = [str(item) for item in (close_on.get('states') or [])]
    if open_state and str(new_state) == str(open_state):
        return adapter.on_open(ds, source_id, actor=actor)
    if close_states and str(new_state) in close_states:
        reason_code = outcome_reason_code_for(str(new_state), action)
        return adapter.on_close(
            ds, source_id, outcome=str(new_state),
            outcome_reason_code=reason_code, actor=actor,
            state_action=action)
    return None


def validate_shared_service_profile(object_type: str, ds=None) -> List[str]:
    """契约校验：profile 声明字段/状态/权限/目录项与 YAML 和 DB 一致。"""
    import yaml
    from pathlib import Path
    from meta.services.shared_service_common import SCHEMA_DIR

    problems: List[str] = []
    path = Path(SCHEMA_DIR) / ('%s.yaml' % object_type)
    if not path.exists():
        return ['schema 文件不存在: %s' % path.name]
    with open(path, 'r', encoding='utf-8') as handle:
        doc = yaml.load(handle, Loader=getattr(yaml, 'CSafeLoader', yaml.SafeLoader)) or {}
    profile = doc.get('shared_service') or {}
    if not profile.get('enabled'):
        return ['未声明或未启用 shared_service']
    field_map = {str(item.get('id')): item for item in (doc.get('fields') or [])}
    for key in ('requester_org_field', 'provider_org_field', 'catalog_item_field',
                'title_field'):
        field_name = profile.get(key)
        if not field_name:
            problems.append('profile 缺少 %s' % key)
        elif field_name not in field_map:
            problems.append('profile.%s 指向不存在字段: %s' % (key, field_name))
    status_field = field_map.get('status') or {}
    valid_states = [str(item.get('value')) for item in (status_field.get('enum_values') or [])]
    open_on = profile.get('open_on') or {}
    open_state = open_on.get('state') if isinstance(open_on, dict) else None
    if not open_state:
        problems.append('profile.open_on.state 必填')
    elif valid_states and str(open_state) not in valid_states:
        problems.append('open_on.state 不在 status 枚举: %s' % open_state)
    close_on = profile.get('close_on') or {}
    close_states = close_on.get('states') if isinstance(close_on, dict) else []
    if not close_states:
        problems.append('profile.close_on.states 必填')
    else:
        for state in close_states:
            if valid_states and str(state) not in valid_states:
                problems.append('close_on.state 不在 status 枚举: %s' % state)
    action_permission = profile.get('action_permission')
    if not action_permission:
        problems.append('profile.action_permission 必填')
    else:
        seeds = (doc.get('seeds') or {})
        declared = {str(item) for item in (seeds.get('permissions') or [])}
        if declared and str(action_permission) not in declared:
            problems.append('action_permission 未在 seeds.permissions 声明: %s'
                            % action_permission)
    if profile.get('request_mode') not in ('service_request', 'business_document'):
        problems.append('request_mode 非法: %s' % profile.get('request_mode'))
    catalog_code = profile.get('catalog_item_code')
    if profile.get('request_mode') == 'business_document' and not catalog_code:
        problems.append('business_document 模式必须声明 catalog_item_code')
    if ds is not None and catalog_code and table_exists(ds, 'service_catalog_items'):
        row = ds.execute(
            'SELECT id, request_mode, request_kind, source_object_type, default_queue_id, sla_policy '
            'FROM service_catalog_items WHERE code = ?', (str(catalog_code),)).fetchone()
        if not row:
            problems.append('目录项未配置: %s' % catalog_code)
        else:
            item = dict(zip(('id', 'request_mode', 'request_kind', 'source_object_type',
                             'default_queue_id', 'sla_policy'), row))
            if item.get('request_mode') != profile.get('request_mode'):
                problems.append('目录项 request_mode 与 profile 不一致')
            if item.get('source_object_type') not in (None, '', object_type):
                problems.append('目录项 source_object_type 与对象不一致')
            if item.get('request_mode') == 'business_document':
                if not item.get('default_queue_id'):
                    problems.append('目录项缺少 default_queue_id')
                if not parse_json_value(item.get('sla_policy'), None):
                    problems.append('目录项缺少 sla_policy')
    if profile.get('request_mode') == 'business_document' and not profile.get('route_decision_table'):
        # 决策表可选；不视为问题
        pass
    return problems


__all__ = [
    'ACTION_OUTCOME_REASON', 'SharedServiceDomainAdapter', 'dispatch_state_change',
    'get_adapter', 'outcome_reason_code_for', 'register_adapter',
    'validate_shared_service_profile',
]
