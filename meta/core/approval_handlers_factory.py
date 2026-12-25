# -*- coding: utf-8 -*-
"""[DTBO-07 M3 2026-12-25] 审批提交 / 撤回处理器元数据派生工厂。

唯一对象真源 = BO YAML 顶层 ``approval`` 声明（经 ``approval_meta_loader`` 读取）：

  approval:
    submit:
      action: submit              # 可选；缺省按 action_runtime 是否声明 submit 判定
      strategy: status_update     # 可选；偏离缺省者显式声明
    withdraw:
      strategy: status_revert     # 枚举名（status_revert / transfer_order），按策略名分派
      target: draft

派生口径：
  - submit：显式 ``approval.submit.action`` → 动作型；否则 ``action_runtime`` 声明了
    submit 处理器 → 动作型（submit_via_bo(bo, 'submit')）；否则状态推进型
    （submit_via_bo(bo, 'crud_update', {'status': 'submitted'})）。
    仅 transitions 声明 submit 而无 action_runtime 处理器时按状态推进型（与旧
    purchase_order / sales_order 行为一致）。
  - withdraw：``approval.withdraw.strategy`` 缺省 ``status_revert``（target 缺省 draft）；
    ``transfer_order`` 策略映射到 ``withdraw_transfer_order``（按策略名分派，不按对象 id 分支）；
    has_approval_status 由对象字段是否含 ``approval_status`` 派生。
  - 无 ``approval`` 声明的对象：仅当治理配置 decision_exemptions 判定为
    ``action_name_only`` 且 action_runtime 声明 submit（customer_invoice / vendor_invoice）
    时派生，保持既有提交/撤回处理器行为。

``meta/services/approval_handlers.py`` 仅组合导出本模块结果，不再持有对象字面量映射。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Set, Tuple

from meta.core import approval_meta_loader
from meta.core.approval_flow import (
    make_status_withdraw_handler,
    submit_via_bo,
    withdraw_transfer_order,
)
from meta.core.approval_status import STATUS_SUBMITTED

logger = logging.getLogger(__name__)

SUBMIT_STRATEGIES: Tuple[str, ...] = ('action', 'status_update')
WITHDRAW_STRATEGIES: Tuple[str, ...] = ('status_revert', 'transfer_order')
DEFAULT_WITHDRAW_TARGET = 'draft'


@dataclass(frozen=True)
class SubmitSpec:
    mode: str                      # action | status_update
    action: str = ''
    status: str = ''


@dataclass(frozen=True)
class WithdrawSpec:
    strategy: str = 'status_revert'
    target: str = DEFAULT_WITHDRAW_TARGET
    has_approval_status: bool = False
    table_fallback: str = ''


@dataclass(frozen=True)
class HandlerPair:
    submit: Callable[..., Dict[str, Any]]
    withdraw: Callable[..., Dict[str, Any]]


_pair_cache: Dict[str, Optional[HandlerPair]] = {}
_ids_cache: Optional[Tuple[str, ...]] = None
_submit_map_cache: Optional[Dict[str, Callable[..., Dict[str, Any]]]] = None
_withdraw_map_cache: Optional[Dict[str, Callable[..., Dict[str, Any]]]] = None


def clear_cache() -> None:
    """清空派生缓存（approval_meta_loader.reload 调用）。"""
    global _ids_cache, _submit_map_cache, _withdraw_map_cache
    _pair_cache.clear()
    _ids_cache = None
    _submit_map_cache = None
    _withdraw_map_cache = None


def _field_ids(raw: Dict[str, Any]) -> Set[str]:
    fields = raw.get('fields') or []
    return {
        str(item.get('id'))
        for item in fields
        if isinstance(item, dict) and item.get('id')
    }


def _action_runtime_actions(raw: Dict[str, Any]) -> Set[str]:
    """action_runtime 声明的动作名集合（action_ref 末段）。"""
    runtime = raw.get('action_runtime')
    names: Set[str] = set()
    items = runtime if isinstance(runtime, list) else (
        list(runtime.values()) if isinstance(runtime, dict) else [])
    if isinstance(runtime, dict):
        names.update(str(key) for key in runtime.keys() if key)
    for item in items:
        if not isinstance(item, dict):
            continue
        ref = str(item.get('action_ref') or item.get('action') or '')
        if ref:
            names.add(ref.replace(':', '.').split('.')[-1])
    return names


def _transition_actions(raw: Dict[str, Any]) -> Set[str]:
    return {
        str(item.get('action'))
        for item in (raw.get('transitions') or [])
        if isinstance(item, dict) and item.get('action')
    }


def _approval_decl(raw: Dict[str, Any]) -> Dict[str, Any]:
    approval = raw.get('approval')
    if not isinstance(approval, dict):
        return {}
    # [DTBO-M7 2026-12-25] 仅声明 evidence/exemption 的 approval 块不是审批接入声明：
    # 保持「未接入通用审批」语义，不派生 submit/withdraw 处理器。
    if approval and set(approval.keys()) <= {'exemption'}:
        return {}
    return approval


def _derive_submit_spec(object_id: str, approval: Dict[str, Any],
                        ar_actions: Set[str],
                        transition_actions: Set[str]) -> Optional[SubmitSpec]:
    declared = approval.get('submit')
    if declared is not None and not isinstance(declared, dict):
        return None
    declared = declared or {}
    if declared:
        action = str(declared.get('action') or '').strip()
        strategy = str(declared.get('strategy') or '').strip()
        if strategy and strategy not in SUBMIT_STRATEGIES:
            return None
        if action:
            if strategy not in ('', 'action'):
                return None
            if action not in ar_actions and action not in transition_actions:
                return None
            return SubmitSpec(mode='action', action=action)
        if strategy == 'status_update':
            status = str(declared.get('status') or STATUS_SUBMITTED)
            return SubmitSpec(mode='status_update', status=status)
        if strategy == 'action':
            return None
    if 'submit' in ar_actions:
        return SubmitSpec(mode='action', action='submit')
    return SubmitSpec(mode='status_update', status=STATUS_SUBMITTED)


def _derive_withdraw_spec(object_id: str, approval: Dict[str, Any],
                          fields: Set[str]) -> Optional[WithdrawSpec]:
    declared = approval.get('withdraw')
    if declared is not None and not isinstance(declared, dict):
        return None
    declared = declared or {}
    strategy = str(declared.get('strategy') or 'status_revert').strip()
    if strategy not in WITHDRAW_STRATEGIES:
        return None
    target = str(declared.get('target') or DEFAULT_WITHDRAW_TARGET)
    table = str(approval.get('table') or '').strip() or '%ss' % object_id
    has_approval_status = 'approval_status' in fields
    if strategy == 'transfer_order':
        return WithdrawSpec(strategy='transfer_order', target='',
                            has_approval_status=True, table_fallback=table)
    return WithdrawSpec(strategy='status_revert', target=target,
                        has_approval_status=has_approval_status,
                        table_fallback=table)


def derive_specs_from_raw(
        object_id: str,
        raw: Dict[str, Any],
        *,
        decision: Optional[str] = None,
) -> Tuple[Optional[SubmitSpec], Optional[WithdrawSpec]]:
    """纯函数派生（门禁与工厂共用；不读文件/注册表）。"""
    if not isinstance(raw, dict):
        return None, None
    approval = _approval_decl(raw)
    ar_actions = _action_runtime_actions(raw)
    if not approval:
        # 无 approval 声明：仅 action_name_only 豁免 + 声明 action_runtime submit 的对象保留处理器
        if decision != 'action_name_only' or 'submit' not in ar_actions:
            return None, None
    fields = _field_ids(raw)
    transition_actions = _transition_actions(raw)
    submit_spec = _derive_submit_spec(object_id, approval, ar_actions, transition_actions)
    withdraw_spec = _derive_withdraw_spec(object_id, approval, fields)
    return submit_spec, withdraw_spec


def _schema_doc(object_id: str) -> Dict[str, Any]:
    return approval_meta_loader.raw_schema_doc(object_id)


def _decision_for(object_id: str, raw: Dict[str, Any]) -> Optional[str]:
    exemption = (raw.get('approval') or {}).get('exemption') \
        if isinstance(raw.get('approval'), dict) else None
    if isinstance(exemption, dict) and exemption.get('decision'):
        return str(exemption.get('decision'))
    entry = approval_meta_loader.decision_exemptions().get(object_id)
    if entry:
        return str(entry.get('decision') or '') or None
    return None


def derive_submit_spec(object_id: str, *,
                       raw: Optional[Dict[str, Any]] = None,
                       decision: Optional[str] = None) -> Optional[SubmitSpec]:
    doc = raw if raw is not None else _schema_doc(object_id)
    if decision is None:
        decision = _decision_for(object_id, doc)
    submit_spec, _ = derive_specs_from_raw(object_id, doc, decision=decision)
    return submit_spec


def derive_withdraw_spec(object_id: str, *,
                         raw: Optional[Dict[str, Any]] = None,
                         decision: Optional[str] = None) -> Optional[WithdrawSpec]:
    doc = raw if raw is not None else _schema_doc(object_id)
    if decision is None:
        decision = _decision_for(object_id, doc)
    _, withdraw_spec = derive_specs_from_raw(object_id, doc, decision=decision)
    return withdraw_spec


def _build_submit_handler(object_id: str, spec: SubmitSpec) -> Callable[..., Dict[str, Any]]:
    if spec.mode == 'action':
        return submit_via_bo(object_id, spec.action)
    return submit_via_bo(object_id, 'crud_update',
                         {'status': spec.status or STATUS_SUBMITTED})


def _build_withdraw_handler(object_id: str, spec: WithdrawSpec) -> Callable[..., Dict[str, Any]]:
    if spec.strategy == 'transfer_order':
        return withdraw_transfer_order
    return make_status_withdraw_handler(
        object_id,
        table_fallback=spec.table_fallback or '%ss' % object_id,
        withdrawable=(STATUS_SUBMITTED,),
        target=spec.target or DEFAULT_WITHDRAW_TARGET,
        has_approval_status=spec.has_approval_status,
    )


def build_handlers(object_id: str) -> Optional[HandlerPair]:
    """按声明派生对象处理器对；不可派生返回 None。"""
    if object_id in _pair_cache:
        return _pair_cache[object_id]
    doc = _schema_doc(object_id)
    submit_spec = derive_submit_spec(object_id, raw=doc)
    withdraw_spec = derive_withdraw_spec(object_id, raw=doc)
    if submit_spec is None or withdraw_spec is None:
        _pair_cache[object_id] = None
        return None
    pair = HandlerPair(
        submit=_build_submit_handler(object_id, submit_spec),
        withdraw=_build_withdraw_handler(object_id, withdraw_spec),
    )
    _pair_cache[object_id] = pair
    return pair


def handler_object_ids() -> Tuple[str, ...]:
    """全部可派生处理器对象（approval 声明对象 + action_name_only submit 对象）。"""
    global _ids_cache
    if _ids_cache is not None:
        return _ids_cache
    import os

    ids = []
    schema_dir = os.path.dirname(os.path.abspath(
        approval_meta_loader._schema_path('__probe__')))
    if os.path.isdir(schema_dir):
        for filename in sorted(os.listdir(schema_dir)):
            if not filename.endswith('.yaml') or filename.startswith('_'):
                continue
            stem = filename[:-5]
            raw = _schema_doc(stem)
            if not raw:
                continue
            object_id = str(raw.get('id') or stem)
            if object_id != stem:
                # 文件名与对象 id 不一致（如 retail_return）：别名缓存免二次扫描
                approval_meta_loader._doc_cache[object_id] = raw
            approval = _approval_decl(raw)
            if approval:
                ids.append(object_id)
                continue
            decision = _decision_for(object_id, raw)
            if (decision == 'action_name_only'
                    and 'submit' in _action_runtime_actions(raw)):
                ids.append(object_id)
    _ids_cache = tuple(ids)
    return _ids_cache


def _handler_map(kind: str) -> Dict[str, Callable[..., Dict[str, Any]]]:
    global _submit_map_cache, _withdraw_map_cache
    if kind == 'submit' and _submit_map_cache is not None:
        return _submit_map_cache
    if kind == 'withdraw' and _withdraw_map_cache is not None:
        return _withdraw_map_cache
    result: Dict[str, Callable[..., Dict[str, Any]]] = {}
    for object_id in handler_object_ids():
        pair = build_handlers(object_id)
        if pair is None:
            continue
        result[object_id] = pair.submit if kind == 'submit' else pair.withdraw
    if kind == 'submit':
        _submit_map_cache = result
    else:
        _withdraw_map_cache = result
    return result


def submit_handlers() -> Dict[str, Callable[..., Dict[str, Any]]]:
    """派生提交处理器映射（只读缓存副本由调用方直接消费）。"""
    return _handler_map('submit')


def withdraw_handlers() -> Dict[str, Callable[..., Dict[str, Any]]]:
    """派生撤回处理器映射。"""
    return _handler_map('withdraw')
