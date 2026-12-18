# -*- coding: utf-8 -*-
"""通用单据审批规则解析（M3）

依据 `docs/specs/spec-purchase-order-object-model-2026-11-01.md` §6.2.2（R1-R9）：
  R1  只有 scope_bo = 当前对象的策略参与求值；
  R2  同一策略内多条件 AND（M3 不做 OR 分组）；
  R3  多策略命中取 priority 最大，同优先级取 effective_from 最新；
  R4  无命中策略 = 免审批（approval_status='not_required'）；
  R5  min_amount / max_amount 挂在步骤上（按金额分段给不同审批人）；
  R6  resolve(object_type, record_id) → {required, policy_code, steps, snapshot}；
  R9  提交时把命中策略与步骤快照进任务，策略变更不回溯在途单据。

口径：
  · `approval_enabled` 控制参数（v178 种子，默认 true）是组织级紧急旁路，
    解析前先判，false 直接免审批；
  · 条件 field_id 引用对象字段 id，运行时从记录行取值；
  · 条件值载体：value_number（数值）/ value_text（文本或逗号分隔）/ value_json（数组）；
  · 未识别的 operator 视为该条件不命中（并打日志），不静默放宽整条策略。
"""

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from meta.core.approval_condition import (
    DEFAULT_CONDITION_MODE,
    approval_customization_context,
    approval_effective_time,
    approval_policy_matches,
    approval_policy_sort_key,
    condition_groups_snapshot,
    evaluate_approval_conditions,
    normalize_condition_mode,
)
from meta.core.approval_meta_loader import get_approval_meta
from meta.core.policy_snapshot import SNAPSHOT_SCHEMA_VERSION, snapshot_problems_for_log
from meta.core.rule_decisions import ApprovalRequirement
from meta.core.rule_customization import masked_context_snapshot
from meta.core.rule_hit_policy import (
    DEFAULT_HIT_POLICY, order_by_sql, select)
from meta.core.rule_metrics import DEFAULT_METRIC_REGISTRY, MetricSession
from meta.core.decision_runtime import (
    DecisionContext,
    DecisionRuntime,
    DecisionRuntimeError,
)
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.core.guard_support import is_blank as _blank
from meta.core.coercion import as_float, now_iso

logger = logging.getLogger(__name__)

APPROVAL_ENABLED_PARAM = 'approval_enabled'


def _json_obj(value: Any) -> Any:
    """[M5] routing_json → dict/list；非法或空返回 None（不阻断解析）。"""
    if _blank(value):
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return None


def _parse_dt(value: Any) -> Optional[datetime]:
    if _blank(value):
        return None
    text = str(value).strip().replace('T', ' ')
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


class DocumentApprovalResolver:
    """按被审批对象的字段求值审批策略，输出审批链与快照。"""

    def __init__(self, data_source, metric_registry=None):
        self._ds = data_source
        self._metrics = metric_registry or DEFAULT_METRIC_REGISTRY

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------
    def resolve_requirement(self, object_type: str, record_id: Any,
                            trigger_action: str = 'submit', *,
                            customization_context: Any = None
                            ) -> ApprovalRequirement:
        """M4/FR-004：typed 审批需求；dict 形态走 `resolve()`。"""
        return ApprovalRequirement.from_resolve(
            self.resolve(object_type, record_id, trigger_action,
                         customization_context=customization_context))

    def resolve(self, object_type: str, record_id: Any,
                trigger_action: str = 'submit', *,
                customization_context: Any = None) -> Dict[str, Any]:
        # 审批对象注册唯一真源 = BO YAML approval:（M2 FR-005）
        approval_meta = get_approval_meta(object_type)
        table = approval_meta['table']
        empty = {
            'required': False, 'policy_id': None, 'policy_code': None,
            'steps': [], 'amount': 0.0, 'snapshot': None,
        }
        if not table or _blank(record_id):
            return dict(empty, reason='invalid_object')

        record = self._load_record(table, record_id)
        if not record:
            logger.warning('[approval] %s id=%s 不存在，按免审批处理',
                           object_type, record_id)
            return dict(empty, reason='record_not_found')

        amount = self._amount_of(record, approval_meta['amount_fields'])
        empty['amount'] = amount

        if self._approval_disabled(record):
            return dict(empty, reason='disabled')

        # M3/FR-003：同一单据一张单一次会话，度量只算一次，多策略引用结果一致
        metrics = MetricSession(object_type, record_id, record, self._metrics)
        # M9a-1/M9a-4：上下文事实只读注入（不回写 record、不落库）
        customization = approval_customization_context(
            record, injected=customization_context)
        # M5：命名决策在同一请求内求值一次（DecisionsContext 请求级缓存），
        # 条件通过 decisions.<key>.<field> 受控路径读取。
        decision_eval_context = self._decision_eval_context(object_type, record)
        predicate_context = self._predicate_context(
            decision_eval_context, customization)
        policies = self._matched_policies(
            object_type, record, trigger_action, metrics,
            decision_context=predicate_context, customization=customization)
        if not policies:
            return dict(empty, reason='no_policy')

        policy_id, policy, matched_conditions = select(
            policies, DEFAULT_HIT_POLICY)[0]
        steps = self._load_steps(policy_id, amount)
        eval_record = metrics.enrich(
            record, [c.get('field_id') for c in matched_conditions])
        condition_mode = normalize_condition_mode(
            policy.get('condition_mode') or DEFAULT_CONDITION_MODE, strict=False)
        snapshot = {
            # G-13-6：快照结构版本（写入期校验见 meta.core.policy_snapshot）
            'schema_version': SNAPSHOT_SCHEMA_VERSION,
            'object_type': object_type,
            'trigger_action': trigger_action,
            'policy_id': policy_id,
            'policy_code': policy.get('code'),
            'policy_name': policy.get('name'),
            # D-AP-07：策略版本随快照冻结，变更不回溯在途任务
            'policy_version': policy.get('version'),
            'priority': policy.get('priority'),
            # [M5-2] 通用任务引擎：任务类型随快照冻结（D-GT-01，缺省 approval）
            'task_type': policy.get('task_type') or 'approval',
            # FR-006：命中策略显式化（审批策略集默认 first）
            'hit_policy': DEFAULT_HIT_POLICY,
            'amount': amount,
            'steps': steps,
            'conditions': matched_conditions,
            # [M7c] 条件语义与分组信息随快照冻结
            'condition_mode': condition_mode,
            'condition_groups': condition_groups_snapshot(matched_conditions),
            # FR-002：命中策略的逐条解释（field / op / expected / actual / passed）
            'conditions_explain': evaluate_approval_conditions(
                eval_record, matched_conditions, condition_mode,
                context=predicate_context).explain,
            # M9a-1：上下文快照脱敏输出（tenant_id 仅摘要）
            'customization': masked_context_snapshot(customization),
            # FR-003：本次求值用到的派生度量（derived_cache=True，非事实源）
            'metrics': metrics.snapshot(),
            'resolved_at': now_iso(),
        }
        # G-13-6：写入期校验 fail-open（只记 warning，不阻断建任务）
        problems = snapshot_problems_for_log(snapshot)
        if problems:
            logger.warning('[approval] 快照结构异常（%s id=%s）：%s',
                           object_type, record_id, problems)
        return {
            'required': True,
            'policy_id': policy_id,
            'policy_code': policy.get('code'),
            'steps': steps,
            'amount': amount,
            'snapshot': snapshot,
            'reason': 'matched',
        }

    # ------------------------------------------------------------------
    # 记录 / 开关
    # ------------------------------------------------------------------
    def _load_record(self, table: str, record_id: Any) -> Optional[Dict[str, Any]]:
        sql, params = apply_tenant_scope(
            'SELECT * FROM {0} WHERE id = ?'.format(table), [record_id], table,
            data_source=self._ds)
        rows = self._ds.query(sql, params)
        if not rows:
            return None
        record = dict(rows[0])
        # D6：审批条件可直接引用单据类别（standard / return / red）
        type_id = record.get('document_type_id')
        if not _blank(type_id):
            try:
                type_rows = self._ds.query(
                    'SELECT document_category FROM type_definitions WHERE id = ?',
                    [type_id])
            except Exception:  # noqa: BLE001 - 极简测试替身无类型表
                type_rows = []
            if type_rows:
                record['document_category'] = type_rows[0].get('document_category')
        return record

    @staticmethod
    def _amount_of(record: Dict[str, Any],
                   amount_fields: Tuple[str, ...] = ()) -> float:
        for field in (amount_fields or ()):
            value = as_float(record.get(field))
            if value is not None:
                return value
        return 0.0

    def _approval_disabled(self, record: Dict[str, Any]) -> bool:
        from meta.services.control_parameter_service import ControlParameterResolver

        dims = {}
        if not _blank(record.get('org_id')):
            dims['org_id'] = record.get('org_id')
        if not _blank(record.get('document_type_id')):
            dims['document_type_id'] = record.get('document_type_id')
        enabled = ControlParameterResolver(self._ds).resolve(
            APPROVAL_ENABLED_PARAM, dims)
        return enabled is False

    # ------------------------------------------------------------------
    # 策略 / 条件（R1-R3）
    # ------------------------------------------------------------------
    def _decision_eval_context(self, object_type: str,
                               record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """M5：按对象构造命名决策请求级上下文（无定义时返回 None 保持旧行为）。"""
        try:
            runtime = DecisionRuntime(ds=self._ds)
        except Exception:  # noqa: BLE001 - 旧库/测试替身无决策表
            return None
        active_keys = runtime.active_definition_keys()
        if not active_keys:
            return None
        table_to_obj: Dict[str, str] = {}
        try:
            rows = self._ds.query(
                'SELECT code, object_id FROM decision_tables '
                "WHERE status = 'active'", [])
            table_to_obj = {
                str(row.get('code') or ''): str(row.get('object_id') or '')
                for row in (rows or [])
            }
        except Exception:  # noqa: BLE001
            table_to_obj = {}
        applicable = []
        for key in active_keys:
            definition = runtime.definition(key) or {}
            if isinstance(definition, dict):
                source_object = definition.get('source_object_id')
                table_code = definition.get('source_table_code')
            else:
                source_object = getattr(definition, 'source_object_id', None)
                table_code = getattr(definition, 'source_table_code', None)
            if source_object == object_type:
                applicable.append(key)
            elif table_code and table_to_obj.get(str(table_code)) == object_type:
                applicable.append(key)
        if not applicable:
            return None
        dc = DecisionContext()
        for key in applicable:
            # 依赖环/停用/未知 key 按规范错误码失败（拒绝审批）
            runtime.evaluate(
                key, record, decision_context=dc, now=datetime.now())
        return {'decision_resolver': self._decision_resolver(dc)}

    @staticmethod
    def _decision_resolver(dc: DecisionContext):
        def _resolve(field_id: str) -> Any:
            if not isinstance(field_id, str) or not field_id.startswith('decisions.'):
                return None
            rest = field_id[len('decisions.'):]
            parts = rest.split('.') if rest else []
            results = dc.results
            for split in range(len(parts), 0, -1):
                key = '.'.join(parts[:split])
                if key not in results:
                    continue
                current: Any = results[key]
                for part in parts[split:]:
                    if isinstance(current, dict) and part in current:
                        current = current[part]
                    else:
                        return None
                return current
            return None
        return _resolve

    @staticmethod
    def _predicate_context(decision_context: Optional[Dict[str, Any]],
                           customization: Any) -> Dict[str, Any]:
        payload = dict(decision_context or {})
        if customization is not None:
            payload['customization'] = customization
        return payload

    def _matched_policies(self, object_type: str, record: Dict[str, Any],
                          trigger_action: str,
                          metrics: Optional[MetricSession] = None,
                          decision_context: Optional[Dict[str, Any]] = None,
                          customization: Any = None
                          ) -> List[Tuple[int, Dict[str, Any], List[Dict[str, Any]]]]:
        if customization is None:
            customization = approval_customization_context(record)
        rows = self._ds.query(
            'SELECT * FROM approval_policies '
            "WHERE scope_bo = ? AND trigger_action = ? AND status = 'active' "
            'ORDER BY ' + order_by_sql(),
            [object_type, trigger_action])

        now = approval_effective_time(customization)
        hits: List[Tuple[int, Dict[str, Any], List[Dict[str, Any]]]] = []
        for policy in rows:
            if not self._within_effective(policy, now):
                continue
            # M9a-4：作用域匹配共享 rule_customization.matches_scope
            if not approval_policy_matches(policy, customization):
                continue
            conditions = self._load_conditions(policy.get('id'))
            eval_record = record
            if metrics is not None:
                # 条件 field_id 可以直接是注册表中的度量 code（FR-003）
                eval_record = metrics.enrich(
                    record, [c.get('field_id') for c in conditions])
            condition_mode = normalize_condition_mode(
                policy.get('condition_mode') or DEFAULT_CONDITION_MODE,
                strict=False)
            if not self._conditions_hold(
                    eval_record, conditions, context=decision_context,
                    condition_mode=condition_mode):
                continue
            hits.append((policy.get('id'), policy, conditions))

        if not hits:
            return []
        # M9a-4：特异性 DESC → priority/effective_from/id DESC（共用 owner helper）
        hits.sort(key=lambda item: approval_policy_sort_key(item[1]), reverse=True)
        return hits

    @staticmethod
    def _within_effective(policy: Dict[str, Any], now: datetime) -> bool:
        start = _parse_dt(policy.get('effective_from'))
        end = _parse_dt(policy.get('effective_to'))
        if start and now < start:
            return False
        if end and now > end:
            return False
        return True

    def _load_conditions(self, policy_id: Any) -> List[Dict[str, Any]]:
        return self._ds.query(
            'SELECT * FROM approval_policy_conditions WHERE policy_id = ? '
            'ORDER BY group_no ASC, id ASC', [policy_id])

    def _conditions_hold(self, record: Dict[str, Any],
                         conditions: List[Dict[str, Any]],
                         context: Optional[Dict[str, Any]] = None,
                         condition_mode: str = DEFAULT_CONDITION_MODE) -> bool:
        # [M7c] all=逐行 AND；any_group=一层 OR-of-AND；统一走 rule_predicate
        return evaluate_approval_conditions(
            record, conditions, condition_mode, context=context).passed

    # 条件求值已统一到 meta.core.rule_predicate（FR-001/FR-002），此处不再重复实现。

    # ------------------------------------------------------------------
    # 步骤（R5）
    # ------------------------------------------------------------------
    def _load_steps(self, policy_id: Any, amount: float) -> List[Dict[str, Any]]:
        rows = self._ds.query(
            'SELECT step_no, stage_no, approver_type, approver_ref, min_amount, '
            '       max_amount, approve_mode, action_type, routing_json, sla_hours '
            'FROM approval_policy_steps '
            'WHERE policy_id = ? ORDER BY stage_no ASC, step_no ASC', [policy_id])
        steps = [{
            'step_no': int(as_float(row.get('step_no')) or 0),
            # [M5] 阶段与动作三态；历史行默认 stage_no=1 / action_type=approve
            'stage_no': int(as_float(row.get('stage_no')) or 1),
            'approver_type': row.get('approver_type'),
            'approver_ref': row.get('approver_ref'),
            'approve_mode': row.get('approve_mode') or 'any',
            'action_type': row.get('action_type') or 'approve',
            'routing_json': _json_obj(row.get('routing_json')),
            'sla_hours': row.get('sla_hours'),
            'min_amount': as_float(row.get('min_amount')),
            'max_amount': as_float(row.get('max_amount')),
        } for row in rows]

        if not steps:
            return []
        matched = [s for s in steps if self._step_in_band(s, amount)]
        if matched:
            return matched
        # 金额分段未覆盖时回退整条链，避免策略命中却无审批人
        logger.warning('[approval] policy=%s 金额 %s 未落在任何步骤分段，回退全部步骤',
                       policy_id, amount)
        return steps

    @staticmethod
    def _step_in_band(step: Dict[str, Any], amount: float) -> bool:
        low, high = step.get('min_amount'), step.get('max_amount')
        if low is not None and amount < low:
            return False
        if high is not None and amount > high:
            return False
        return True
