# -*- coding: utf-8 -*-
"""typed 判定结果（spec-rule-model M4 / FR-004）

判定结果按用途分型，不共用一个大而全的结构：
  · `ValidationDecision`   校验结论（findings 只放校验发现）
  · `ApprovalRequirement`  审批需求（是否需审批 / 命中策略 / 审批链）
  · `AssignmentDecision`   指派结论
  · `DefaultDecision`      默认值结论
  · `StateGuardDecision`   状态守卫结论
  · `IntegrationRouteDecision` 事件出站路由结论（集成平台）

约束：
  · 不同类型不得互相塞入：`ValidationDecision.findings` 只接受
    `ValidationFinding`，审批结果不得进入校验发现（FR-004）；
  · `severity` 取值域与 `ValidationLevel` 对齐（error / warning / info /
    tech_debt），处置动作词（block / hold / route ...）不得出现在 severity（R-A5）。
"""

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

from meta.core.models_enums import RuleType
from meta.core.rule_action_matrix import DEFAULT as DEFAULT_ACTION
from meta.core.rule_action_matrix import RULE_ACTIONS, allowed_actions

VALID_SEVERITIES = frozenset({'error', 'warning', 'info', 'tech_debt'})
#: 处置动作词表（派生自 rule_action_matrix，禁止在此复制）
ACTION_WORDS = frozenset(RULE_ACTIONS)

#: severity → (message_type, disposition)；tech_debt 不阻断，按 I/info 处理
SEVERITY_TO_MESSAGE = {
    'error': ('E', 'block'),
    'warning': ('W', 'warn_ack'),
    'info': ('I', 'info'),
    'tech_debt': ('I', 'info'),
}


def severity_to_message(severity: str) -> Tuple[str, str]:
    """把校验发现 severity 映射为统一消息类型（FR-14）。"""
    return SEVERITY_TO_MESSAGE.get(str(severity or '').lower(), ('I', 'info'))


class DecisionError(Exception):
    """判定结果类型/取值不合法。"""


def _as_tuple(items: Optional[Iterable[Any]]) -> Tuple[Any, ...]:
    return tuple(items or ())


@dataclass(frozen=True)
class ValidationFinding:
    """一条校验发现。"""

    code: str
    severity: str
    message: str
    field: str = ''
    explain: Tuple[Dict[str, Any], ...] = ()

    def __post_init__(self) -> None:
        code = str(self.code or '').strip()
        severity = str(self.severity or '').strip().lower()
        message = str(self.message or '').strip()
        if not code:
            raise DecisionError('ValidationFinding.code 不能为空')
        if not message:
            raise DecisionError('ValidationFinding({0}).message 不能为空'.format(code))
        if severity in ACTION_WORDS:
            raise DecisionError(
                'severity 不得使用处置动作词：{0}'.format(severity))
        if severity not in VALID_SEVERITIES:
            raise DecisionError(
                'severity 必须是 {0} 之一，实际 {1}'.format(
                    '/'.join(sorted(VALID_SEVERITIES)), severity))
        object.__setattr__(self, 'code', code)
        object.__setattr__(self, 'severity', severity)
        object.__setattr__(self, 'message', message)
        object.__setattr__(self, 'field', str(self.field or '').strip())
        object.__setattr__(self, 'explain', _as_tuple(self.explain))

    def as_dict(self) -> Dict[str, Any]:
        result = {
            'code': self.code,
            'severity': self.severity,
            'message': self.message,
            'explain': [dict(item) for item in self.explain],
        }
        if self.field:
            result['field'] = self.field
        return result

    def to_message(self) -> Dict[str, Any]:
        """转为统一 Message DTO（FR-14）。"""
        message_type, disposition = severity_to_message(self.severity)
        return {
            'message_code': self.code,
            'message_type': message_type,
            'message_kind': 'feedback',
            'disposition': disposition,
            'error_code': None,
            'text': self.message,
            'params': {},
            'field_id': self.field,
            'source': 'rule',
        }


@dataclass(frozen=True)
class ValidationDecision:
    """校验结论：ok = 没有 error 级发现（warning/info 不阻断）。"""

    findings: Tuple[ValidationFinding, ...] = ()

    def __post_init__(self) -> None:
        findings = _as_tuple(self.findings)
        for item in findings:
            if not isinstance(item, ValidationFinding):
                raise DecisionError(
                    'ValidationDecision.findings 只接受 ValidationFinding，'
                    '实际 {0}（审批结果不得进入校验发现）'.format(
                        type(item).__name__))
        object.__setattr__(self, 'findings', findings)

    @property
    def ok(self) -> bool:
        return not any(item.severity == 'error' for item in self.findings)

    def as_dict(self) -> Dict[str, Any]:
        return {'ok': self.ok, 'findings': [f.as_dict() for f in self.findings]}

    @classmethod
    def from_results(cls, results: Optional[Iterable[Any]]) -> 'ValidationDecision':
        """从 `metadata_validator.ValidationResult` 列表构造。"""
        findings: List[ValidationFinding] = []
        for item in results or ():
            level = getattr(item, 'level', None)
            details = getattr(item, 'details', None) or {}
            findings.append(ValidationFinding(
                code=str(details.get('code') or getattr(level, 'value', level)
                         or 'VALIDATION'),
                severity=str(getattr(level, 'value', level) or 'error'),
                message=str(getattr(item, 'message', '') or ''),
                field=str(getattr(item, 'field_id', '') or ''),
                explain=details.get('explain') or (),
            ))
        return cls(tuple(findings))


@dataclass(frozen=True)
class ApprovalRequirement:
    """审批需求（原 `DocumentApprovalResolver.resolve()` 的 typed 形态）。"""

    required: bool
    policy_id: Optional[int] = None
    policy_code: Optional[str] = None
    steps: Tuple[Dict[str, Any], ...] = ()
    amount: float = 0.0
    snapshot: Optional[Dict[str, Any]] = None
    reason: str = ''

    def __post_init__(self) -> None:
        object.__setattr__(self, 'steps', _as_tuple(self.steps))
        try:
            object.__setattr__(self, 'amount', float(self.amount or 0.0))
        except (TypeError, ValueError):
            raise DecisionError('ApprovalRequirement.amount 必须是数值')

    def as_dict(self) -> Dict[str, Any]:
        return {
            'required': self.required,
            'policy_id': self.policy_id,
            'policy_code': self.policy_code,
            'steps': [dict(step) for step in self.steps],
            'amount': self.amount,
            'snapshot': self.snapshot,
            'reason': self.reason,
        }

    @classmethod
    def from_resolve(cls, resolved: Dict[str, Any]) -> 'ApprovalRequirement':
        if not isinstance(resolved, dict) or 'required' not in resolved:
            raise DecisionError('ApprovalRequirement 需要审批解析结果（含 required）')
        return cls(
            required=bool(resolved.get('required')),
            policy_id=resolved.get('policy_id'),
            policy_code=resolved.get('policy_code'),
            steps=resolved.get('steps') or (),
            amount=resolved.get('amount') or 0.0,
            snapshot=resolved.get('snapshot'),
            reason=str(resolved.get('reason') or ''),
        )


@dataclass(frozen=True)
class AssignmentDecision:
    assignee: str = ''
    pool: str = ''
    reason: str = ''

    def as_dict(self) -> Dict[str, Any]:
        return {'assignee': self.assignee, 'pool': self.pool, 'reason': self.reason}


@dataclass(frozen=True)
class DefaultDecision:
    field: str
    value: Any
    source_rule: str = ''

    def as_dict(self) -> Dict[str, Any]:
        return {'field': self.field, 'value': self.value,
                'source_rule': self.source_rule}


@dataclass(frozen=True)
class StateGuardDecision:
    allowed: bool
    from_state: str
    to_state: str
    blocking_rules: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, 'blocking_rules', tuple(self.blocking_rules or ()))

    def as_dict(self) -> Dict[str, Any]:
        return {
            'allowed': self.allowed,
            'from': self.from_state,
            'to': self.to_state,
            'blocking_rules': list(self.blocking_rules),
        }


#: 终态失败后的业务处置：由动作矩阵派生（trigger 族去掉非终态的 default），
#: 词表唯一声明处仍是 `rule_action_matrix`，此处不得复制。
FAILURE_ACTIONS = allowed_actions(RuleType.TRIGGER) - {DEFAULT_ACTION}

#: 幂等键 TTL 上限（小时）：机制侧不得突破，规则只能声明更短的复用窗口
IDEMPOTENCY_TTL_MAX_HOURS = 168


@dataclass(frozen=True)
class RouteTarget:
    """集成路由目标端点。连接/凭证由平台连接配置承载，规则只引用 connection。"""

    connection: str
    endpoint: str = ''
    method: str = 'POST'

    def __post_init__(self) -> None:
        connection = str(self.connection or '').strip()
        if not connection:
            raise DecisionError('RouteTarget.connection 不能为空')
        object.__setattr__(self, 'connection', connection)
        object.__setattr__(self, 'endpoint', str(self.endpoint or '').strip())
        object.__setattr__(self, 'method', str(self.method or 'POST').strip().upper())

    def as_dict(self) -> Dict[str, Any]:
        return {'connection': self.connection, 'endpoint': self.endpoint,
                'method': self.method}


@dataclass(frozen=True)
class IntegrationRouteDecision:
    """事件出站路由结论（spec-rule-model-platform-expansion §6.3）。

    `idempotency.key` 由平台按事件 id 生成，规则只能声明 `ttl_hours`；
    未命中时 `decision='skip'` 且 `targets` 为空。
    """

    decision: str
    rule_key: str = ''
    targets: Tuple[RouteTarget, ...] = ()
    payload_keys: Tuple[str, ...] = ()
    failure_action: str = ''
    explain: Tuple[Dict[str, Any], ...] = ()
    idempotency: Optional[Dict[str, Any]] = None

    def __post_init__(self) -> None:
        decision = str(self.decision or '').strip()
        if not decision:
            raise DecisionError('IntegrationRouteDecision.decision 不能为空')
        targets = _as_tuple(self.targets)
        for item in targets:
            if not isinstance(item, RouteTarget):
                raise DecisionError(
                    'IntegrationRouteDecision.targets 只接受 RouteTarget，'
                    '实际 {0}'.format(type(item).__name__))
        failure_action = str(self.failure_action or '').strip()
        if failure_action and failure_action not in FAILURE_ACTIONS:
            raise DecisionError(
                'failure_action 必须是 {0} 之一或留空，实际 {1}'.format(
                    '/'.join(sorted(FAILURE_ACTIONS)), failure_action))
        payload_keys = tuple(
            str(key).strip() for key in (self.payload_keys or ()))
        if any(not key for key in payload_keys):
            raise DecisionError('payload_keys 不能包含空键')
        idempotency = dict(self.idempotency) if self.idempotency else None
        if idempotency is not None:
            ttl = idempotency.get('ttl_hours')
            try:
                ttl_hours = int(ttl if ttl is not None else 0)
            except (TypeError, ValueError):
                raise DecisionError('idempotency.ttl_hours 必须是整数')
            if ttl_hours < 0 or ttl_hours > IDEMPOTENCY_TTL_MAX_HOURS:
                raise DecisionError(
                    'idempotency.ttl_hours 必须在 0~{0} 之间，实际 {1}'.format(
                        IDEMPOTENCY_TTL_MAX_HOURS, ttl_hours))
            idempotency['ttl_hours'] = ttl_hours
        object.__setattr__(self, 'decision', decision)
        object.__setattr__(self, 'rule_key', str(self.rule_key or '').strip())
        object.__setattr__(self, 'targets', targets)
        object.__setattr__(self, 'payload_keys', payload_keys)
        object.__setattr__(self, 'failure_action', failure_action)
        object.__setattr__(self, 'explain',
                           tuple(dict(item) for item in (self.explain or ())))
        object.__setattr__(self, 'idempotency', idempotency)

    def as_dict(self) -> Dict[str, Any]:
        return {
            'decision': self.decision,
            'rule_key': self.rule_key,
            'targets': [target.as_dict() for target in self.targets],
            'payload_keys': list(self.payload_keys),
            'failure_action': self.failure_action,
            'explain': [dict(item) for item in self.explain],
            'idempotency': dict(self.idempotency) if self.idempotency else None,
        }


#: typed 决策类型注册表（唯一真源；校验器/决策表 adapter/规则中心从此派生）。
DECISION_TYPES = {
    'validation': ValidationDecision,
    'approval': ApprovalRequirement,
    'assignment': AssignmentDecision,
    'default': DefaultDecision,
    'state_guard': StateGuardDecision,
    'integration_route': IntegrationRouteDecision,
}
DECISION_TYPE_NAMES = frozenset(DECISION_TYPES)

#: 决策表载体允许输出的 typed decision 子集（[spec-rule-model §14.2] 唯一 owner）
DECISION_TABLE_DECISION_TYPES: Tuple[str, ...] = (
    'validation', 'default', 'integration_route')
#: 决策表 validation 输出允许的严重级子集；排除 tech_debt（属规则治理审计分级，
#: 不进入运行时决策输出），如后续开放必须先在 owner 记录变更并同步校验/前端。
DECISION_TABLE_OUTPUT_SEVERITIES: Tuple[str, ...] = (
    'error', 'warning', 'info')

assert set(DECISION_TABLE_DECISION_TYPES) <= DECISION_TYPE_NAMES
assert set(DECISION_TABLE_OUTPUT_SEVERITIES) <= VALID_SEVERITIES