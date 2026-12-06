# -*- coding: utf-8 -*-
"""绩效评估动作适配器（spec §10 / §17）。

边界:
  - 只做编排与契约转换，实际业务写入调用领域服务
    （``SupplierLifecycleService`` / ``VendorCategoryService``）；
  - ``set_abc`` 按 spec §10.2 直接写 ``items.abc_class``，该列已是物料分类的唯一承载；
  - 客户信用域服务尚未落地，客户侧只开放建议型动作（spec §19.7-2）；
  - 无对应领域服务的动作登记为不可用并附带原因，不写裸 SQL。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from meta.services.supplier_lifecycle_service import SupplierLifecycleService
from meta.services.vendor_category_service import VendorCategoryService

SUPPLIER = 'supplier'
CUSTOMER = 'customer'
ITEM = 'item'

ERROR_ACTION_UNAVAILABLE = 'EVALUATION_ACTION_UNAVAILABLE'
ERROR_ACTION_TARGET_INVALID = 'EVALUATION_ACTION_TARGET_INVALID'
ERROR_ACTION_PAYLOAD_INVALID = 'EVALUATION_ACTION_INVALID_FIELD'


class ActionAdapterError(ValueError):
    """适配器错误（携带稳定错误码）。"""

    def __init__(self, code: str, message: str,
                 field_name: Optional[str] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.field_name = field_name or ''


@dataclass(frozen=True)
class ActionSpec:
    """动作目录条目（与目标对象类型绑定）。"""

    action_code: str
    target_type: str
    mode: str
    description: str = ''
    available: bool = True
    unavailable_reason: Optional[str] = None
    reversible: bool = False
    rollback_action: Optional[str] = None
    rollback_note: Optional[str] = None
    required_payload: tuple = ()

    def as_dict(self) -> Dict[str, Any]:
        return {
            'target_type': self.target_type,
            'mode': self.mode,
            'description': self.description,
            'available': self.available,
            'unavailable_reason': self.unavailable_reason,
            'reversible': self.reversible,
            'rollback_action': self.rollback_action,
            'rollback_note': self.rollback_note,
            'required_payload': list(self.required_payload),
        }


ACTION_SPECS: Dict[str, ActionSpec] = {
    # ── 供应商 ────────────────────────────────────────────────────────
    'suspend': ActionSpec(
        'suspend', SUPPLIER, 'blocking',
        '暂停供应商（经生命周期状态机，需审批）',
        reversible=True, rollback_action='resume'),
    'downgrade': ActionSpec(
        'downgrade', SUPPLIER, 'recommend',
        '降级建议（派生结果，不写业务主表）',
        reversible=True, rollback_action='discard_advisory'),
    'revoke_asl': ActionSpec(
        'revoke_asl', SUPPLIER, 'blocking',
        '撤销供应商品类授权（经 VendorCategoryService）',
        required_payload=('vendor_category_id',),
        rollback_note='撤销后需重新申请授权，不自动恢复'),
    'restrict_sourcing': ActionSpec(
        'restrict_sourcing', SUPPLIER, 'blocking',
        '限制寻源参与', available=False,
        unavailable_reason='尚无寻源限制领域服务（spec §19.7-3）'),
    'set_allocation': ActionSpec(
        'set_allocation', SUPPLIER, 'blocking',
        '调整供应商配额/分配比例', available=False,
        unavailable_reason='尚无供应商配额领域服务（spec §19.7-3）'),
    'create_corrective_task': ActionSpec(
        'create_corrective_task', SUPPLIER, 'recommend',
        '创建整改任务', available=False,
        unavailable_reason='整改任务域仅服务案例动作，未提供评估动作入口（spec §10.2）'),
    # ── 客户 ──────────────────────────────────────────────────────────
    'downgrade_tier': ActionSpec(
        'downgrade_tier', CUSTOMER, 'recommend',
        '客户分层降级建议（派生结果，不写客户主表）',
        reversible=True, rollback_action='discard_advisory'),
    'credit_hold': ActionSpec(
        'credit_hold', CUSTOMER, 'blocking',
        '信用冻结', available=False,
        unavailable_reason='客户信用领域服务尚未落地（spec §19.7-2）'),
    'release_credit_hold': ActionSpec(
        'release_credit_hold', CUSTOMER, 'blocking',
        '解除信用冻结', available=False,
        unavailable_reason='客户信用领域服务尚未落地（spec §19.7-2）'),
    'adjust_credit_limit': ActionSpec(
        'adjust_credit_limit', CUSTOMER, 'blocking',
        '调整信用额度', available=False,
        unavailable_reason='客户信用领域服务尚未落地（spec §19.7-2）'),
    'restrict_terms': ActionSpec(
        'restrict_terms', CUSTOMER, 'blocking',
        '收紧账期/结算条件', available=False,
        unavailable_reason='客户信用领域服务尚未落地（spec §19.7-2）'),
    # ── 物料 ──────────────────────────────────────────────────────────
    'set_abc': ActionSpec(
        'set_abc', ITEM, 'recommend',
        '调整物料 ABC 分类（写 items.abc_class）',
        reversible=True, rollback_action='restore_abc',
        required_payload=('abc_class',)),
    'set_planning_strategy': ActionSpec(
        'set_planning_strategy', ITEM, 'blocking',
        '调整物料计划策略', available=False,
        unavailable_reason='供应计划策略对象未落库（spec §19.7-4）'),
    'adjust_safety_stock': ActionSpec(
        'adjust_safety_stock', ITEM, 'blocking',
        '调整安全库存', available=False,
        unavailable_reason='缺 item 属性值写入领域服务（spec §19.7-4）'),
    'deactivate': ActionSpec(
        'deactivate', ITEM, 'blocking',
        '停用物料', available=False,
        unavailable_reason='缺物料状态领域服务且需在途/库存校验（spec §19.7-4）'),
}


def catalog() -> Dict[str, Dict[str, Any]]:
    return {code: spec.as_dict() for code, spec in ACTION_SPECS.items()}


def get_spec(action_code: str) -> Optional[ActionSpec]:
    return ACTION_SPECS.get(action_code)


@dataclass
class ActionIssue:
    code: str
    message: str
    field_name: str = ''

    def as_dict(self) -> Dict[str, Any]:
        return {'code': self.code, 'message': self.message,
                'field_name': self.field_name}


@dataclass
class ActionPreview:
    action_code: str
    target_type: str
    mode: str
    reversible: bool
    executable: bool
    issues: List[ActionIssue] = field(default_factory=list)
    before_snapshot: Dict[str, Any] = field(default_factory=dict)
    changes: Dict[str, Any] = field(default_factory=dict)
    unavailable_reason: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            'action_code': self.action_code,
            'target_type': self.target_type,
            'mode': self.mode,
            'reversible': self.reversible,
            'executable': self.executable,
            'issues': [issue.as_dict() for issue in self.issues],
            'before_snapshot': self.before_snapshot,
            'changes': self.changes,
            'unavailable_reason': self.unavailable_reason,
        }


def _loads(value: Any, default: Any) -> Any:
    if value in (None, ''):
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


class SubjectActionAdapter:
    """目标对象动作适配器基类。"""

    object_type = ''

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 目录
    def specs(self) -> Dict[str, ActionSpec]:
        return {code: spec for code, spec in ACTION_SPECS.items()
                if spec.target_type == self.object_type}

    def spec(self, action_code: str) -> ActionSpec:
        spec = ACTION_SPECS.get(action_code)
        if spec is None or spec.target_type != self.object_type:
            raise ActionAdapterError(
                ERROR_ACTION_TARGET_INVALID,
                '动作 %s 不适用于 %s' % (action_code, self.object_type),
                'action_code')
        return spec

    # ------------------------------------------------------------------ 校验
    def validate(self, action: Dict[str, Any]) -> List[ActionIssue]:
        spec = self.spec(action.get('action_code'))
        issues: List[ActionIssue] = []
        if not spec.available:
            issues.append(ActionIssue(
                ERROR_ACTION_UNAVAILABLE,
                spec.unavailable_reason or '动作当前不可用'))
        payload = self._payload(action)
        for name in spec.required_payload:
            if payload.get(name) in (None, ''):
                issues.append(ActionIssue(
                    ERROR_ACTION_PAYLOAD_INVALID,
                    '动作 %s 缺少参数 %s' % (spec.action_code, name), name))
        return issues

    def preview(self, action: Dict[str, Any]) -> ActionPreview:
        spec = self.spec(action.get('action_code'))
        issues = self.validate(action)
        before = _loads(action.get('before_snapshot'), {}) or {}
        return ActionPreview(
            action_code=spec.action_code,
            target_type=spec.target_type,
            mode=spec.mode,
            reversible=spec.reversible,
            executable=not issues,
            issues=issues,
            before_snapshot=before,
            changes=self._changes(action, before),
            unavailable_reason=spec.unavailable_reason,
        )

    # ------------------------------------------------------------------ 执行
    def execute(self, action: Dict[str, Any],
                actor: Any = None) -> Dict[str, Any]:
        self._ensure_available(action)
        return self._execute(action, actor)

    def rollback(self, action: Dict[str, Any], before: Dict[str, Any],
                 actor: Any = None) -> Dict[str, Any]:
        spec = self.spec(action.get('action_code'))
        if not spec.reversible:
            raise ActionAdapterError(
                ERROR_ACTION_UNAVAILABLE,
                '动作 %s 不可回滚%s' % (
                    spec.action_code,
                    ('：' + spec.rollback_note) if spec.rollback_note else ''),
                'action_code')
        return self._rollback(action, before or {}, actor)

    # ------------------------------------------------------------------ 子类
    def _execute(self, action: Dict[str, Any],
                 actor: Any) -> Dict[str, Any]:
        raise NotImplementedError

    def _rollback(self, action: Dict[str, Any], before: Dict[str, Any],
                  actor: Any) -> Dict[str, Any]:
        raise NotImplementedError

    def _changes(self, action: Dict[str, Any],
                 before: Dict[str, Any]) -> Dict[str, Any]:
        return {}

    # ------------------------------------------------------------------ 工具
    @staticmethod
    def _payload(action: Dict[str, Any]) -> Dict[str, Any]:
        return _loads(action.get('payload'), {}) or {}

    def _ensure_available(self, action: Dict[str, Any]) -> None:
        issues = self.validate(action)
        for issue in issues:
            if issue.code == ERROR_ACTION_UNAVAILABLE:
                raise ActionAdapterError(
                    issue.code, issue.message, issue.field_name)
        if issues:
            raise ActionAdapterError(
                issues[0].code, issues[0].message, issues[0].field_name)


class SupplierActionAdapter(SubjectActionAdapter):
    object_type = SUPPLIER

    def _changes(self, action: Dict[str, Any],
                 before: Dict[str, Any]) -> Dict[str, Any]:
        code = action.get('action_code')
        payload = self._payload(action)
        if code == 'suspend':
            return {'lifecycle_stage': 'suspended'}
        if code == 'downgrade':
            return {'advisory_grade': payload.get('grade')}
        if code == 'revoke_asl':
            return {'vendor_category_id': self._vendor_category_id(action),
                    'status': 'revoked'}
        return {}

    def _execute(self, action: Dict[str, Any],
                 actor: Any) -> Dict[str, Any]:
        code = action.get('action_code')
        payload = self._payload(action)
        if code == 'suspend':
            relation_id = action.get('supplier_relation_id')
            if relation_id in (None, ''):
                raise ActionAdapterError(
                    ERROR_ACTION_PAYLOAD_INVALID, '缺少供应商关系 id',
                    'supplier_relation_id')
            SupplierLifecycleService(self.ds).suspend(
                relation_id,
                actor=actor,
                reason=payload.get('reason') or '绩效评估触发暂停',
                reason_code=payload.get('reason_code') or 'evaluation.suspend',
            )
            return {
                'after_snapshot': {
                    'relation_id': relation_id,
                    'lifecycle_stage': 'suspended',
                },
                'rollback_ref': {'action': 'resume',
                                 'relation_id': relation_id},
            }
        if code == 'revoke_asl':
            category_id = self._vendor_category_id(action)
            VendorCategoryService(self.ds).revoke(
                category_id,
                reason=payload.get('reason') or '绩效评估触发撤销授权',
                actor=actor,
            )
            return {
                'after_snapshot': {'vendor_category_id': category_id,
                                   'status': 'revoked'},
                'rollback_ref': None,
            }
        if code == 'downgrade':
            return {
                'after_snapshot': {
                    'advisory_grade': payload.get('grade'),
                    'result_id': action.get('result_id'),
                },
                'rollback_ref': {'action': 'discard_advisory'},
            }
        raise ActionAdapterError(
            ERROR_ACTION_UNAVAILABLE, '供应商动作 %s 未实现' % code,
            'action_code')

    def _rollback(self, action: Dict[str, Any], before: Dict[str, Any],
                  actor: Any) -> Dict[str, Any]:
        code = action.get('action_code')
        if code == 'suspend':
            previous = str(before.get('lifecycle_stage') or '')
            if previous == 'suspended':
                return {'lifecycle_stage': 'suspended', 'changed': False}
            SupplierLifecycleService(self.ds).resume(
                action.get('supplier_relation_id'),
                actor=actor,
                reason='绩效动作回滚',
                reason_code='evaluation.rollback.suspend',
            )
            return {'lifecycle_stage': 'resumed',
                    'previous_stage': previous, 'changed': True}
        if code == 'downgrade':
            return {'advisory_discarded': True, 'changed': True}
        raise ActionAdapterError(
            ERROR_ACTION_UNAVAILABLE, '供应商动作 %s 不可回滚' % code,
            'action_code')

    def _vendor_category_id(self, action: Dict[str, Any]) -> Any:
        payload = self._payload(action)
        return action.get('vendor_category_id') or payload.get(
            'vendor_category_id')


class CustomerActionAdapter(SubjectActionAdapter):
    object_type = CUSTOMER

    def _changes(self, action: Dict[str, Any],
                 before: Dict[str, Any]) -> Dict[str, Any]:
        if action.get('action_code') == 'downgrade_tier':
            return {'advisory_tier': self._payload(action).get('tier')}
        return {}

    def _execute(self, action: Dict[str, Any],
                 actor: Any) -> Dict[str, Any]:
        code = action.get('action_code')
        if code == 'downgrade_tier':
            return {
                'after_snapshot': {
                    'advisory_tier': self._payload(action).get('tier'),
                    'result_id': action.get('result_id'),
                },
                'rollback_ref': {'action': 'discard_advisory'},
            }
        raise ActionAdapterError(
            ERROR_ACTION_UNAVAILABLE, '客户动作 %s 未实现' % code,
            'action_code')

    def _rollback(self, action: Dict[str, Any], before: Dict[str, Any],
                  actor: Any) -> Dict[str, Any]:
        if action.get('action_code') == 'downgrade_tier':
            return {'advisory_discarded': True, 'changed': True}
        raise ActionAdapterError(
            ERROR_ACTION_UNAVAILABLE, '客户动作不可回滚', 'action_code')


class ItemActionAdapter(SubjectActionAdapter):
    object_type = ITEM

    def _changes(self, action: Dict[str, Any],
                 before: Dict[str, Any]) -> Dict[str, Any]:
        if action.get('action_code') == 'set_abc':
            return {'abc_class': self._abc_class(action)}
        return {}

    def _execute(self, action: Dict[str, Any],
                 actor: Any) -> Dict[str, Any]:
        if action.get('action_code') != 'set_abc':
            raise ActionAdapterError(
                ERROR_ACTION_UNAVAILABLE,
                '物料动作 %s 未实现' % action.get('action_code'),
                'action_code')
        abc_class = self._abc_class(action)
        item_id = action.get('item_id')
        rows = self.ds.query('SELECT id FROM items WHERE id = ?', [item_id])
        if not rows:
            raise ActionAdapterError(
                ERROR_ACTION_PAYLOAD_INVALID,
                '物料 id=%s 不存在' % item_id, 'item_id')
        self.ds.update('items', item_id, {'abc_class': abc_class,
                                          'updated_by': actor})
        return {
            'after_snapshot': {'item_id': item_id, 'abc_class': abc_class},
            'rollback_ref': {'action': 'restore_abc', 'item_id': item_id},
        }

    def _rollback(self, action: Dict[str, Any], before: Dict[str, Any],
                  actor: Any) -> Dict[str, Any]:
        if action.get('action_code') != 'set_abc':
            raise ActionAdapterError(
                ERROR_ACTION_UNAVAILABLE, '物料动作不可回滚', 'action_code')
        item_id = action.get('item_id')
        previous = before.get('abc_class')
        if previous in (None, ''):
            return {'changed': False, 'reason': '缺少回滚快照'}
        self.ds.update('items', item_id, {'abc_class': previous,
                                          'updated_by': actor})
        return {'abc_class': previous, 'changed': True}

    def _abc_class(self, action: Dict[str, Any]) -> str:
        value = str(self._payload(action).get('abc_class') or '').strip().upper()
        if value not in ('A', 'B', 'C'):
            raise ActionAdapterError(
                ERROR_ACTION_PAYLOAD_INVALID,
                'abc_class 必须为 A/B/C', 'abc_class')
        return value


_ADAPTER_TYPES = {
    SUPPLIER: SupplierActionAdapter,
    CUSTOMER: CustomerActionAdapter,
    ITEM: ItemActionAdapter,
}


def get_adapter(object_type: str, data_source) -> SubjectActionAdapter:
    adapter_cls = _ADAPTER_TYPES.get(object_type)
    if adapter_cls is None:
        raise ActionAdapterError(
            ERROR_ACTION_TARGET_INVALID,
            '未知目标对象类型: %s' % object_type, 'target_type')
    return adapter_cls(data_source)