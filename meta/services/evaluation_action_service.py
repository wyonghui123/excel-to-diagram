# -*- coding: utf-8 -*-
"""绩效评估动作适配服务（spec §4.8 / §10）。

边界:
  - 只做编排与契约转换，实际业务写入调用域服务（如
    ``SupplierLifecycleService.suspend``），禁止裸写 SQL、禁止绕过状态机；
  - ``mode=blocking`` 的动作必须先审批再执行；``mode=recommend`` 可先建议；
  - 动作表以 ``idempotency_key`` 幂等，重复建议返回既有记录；
  - 执行前后写入 ``before_snapshot`` / ``after_snapshot`` / ``rollback_ref``。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Callable, Dict, Optional

from meta.core.parameter_reader import read_parameter
from meta.core.state_action import apply_state
from meta.core.transition_service import TransitionConflict

from meta.services.supplier_lifecycle_service import SupplierLifecycleService

TABLE = 'evaluation_actions'
RESULT_TABLE = 'evaluation_results'
SUBJECT_TABLE = 'evaluation_plan_subjects'
OBJECT = 'evaluation_action'

AUTO_EXECUTE_PARAM = 'evaluation.action.auto_execute'
DEFAULT_AUTO_EXECUTE = False

#: 动作目录（M2 只登记已有域服务支撑的动作；其余在 M3 适配器补全）
ACTION_CATALOG: Dict[str, Dict[str, Any]] = {
    'suspend': {
        'target_type': 'supplier',
        'mode': 'blocking',
        'description': '暂停供应商（经生命周期状态机）',
    },
    'recommend_remediation': {
        'target_type': 'supplier',
        'mode': 'recommend',
        'description': '发起整改建议（不直接改业务状态）',
    },
    'set_abc': {
        'target_type': 'item',
        'mode': 'recommend',
        'description': '调整物料 ABC 分类配置',
    },
}

ERROR_NOT_FOUND = 'EVALUATION_ACTION_NOT_FOUND'
ERROR_RESULT_NOT_FOUND = 'EVALUATION_ACTION_RESULT_NOT_FOUND'
ERROR_INVALID_FIELD = 'EVALUATION_ACTION_INVALID_FIELD'
ERROR_RESULT_NOT_CONFIRMED = 'EVALUATION_ACTION_RESULT_NOT_CONFIRMED'
ERROR_NEEDS_APPROVAL = 'EVALUATION_ACTION_NEEDS_APPROVAL'
ERROR_NO_HANDLER = 'EVALUATION_ACTION_NO_HANDLER'
ERROR_EXECUTE_FAILED = 'EVALUATION_ACTION_EXECUTE_FAILED'
ERROR_TRANSITION = 'EVALUATION_ACTION_TRANSITION_INVALID'


class EvaluationActionError(ValueError):
    """评估动作错误（携带稳定错误码）。"""

    def __init__(self, code: str, message: str,
                 field_name: Optional[str] = None):
        super().__init__(message)
        self.code = code
        self.rule = code
        self.field_name = field_name


def _loads(value: Any, default: Any) -> Any:
    if value in (None, ''):
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _dumps(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


class EvaluationActionService:
    """评估动作建议、审批与执行编排。"""

    def __init__(self, data_source,
                 handlers: Optional[Dict[str, Callable]] = None):
        self.ds = data_source
        self._handlers: Dict[str, Callable] = {
            'suspend': self._handle_suspend,
            'recommend_remediation': self._handle_recommend_remediation,
            'set_abc': self._handle_set_abc,
        }
        if handlers:
            self._handlers.update(handlers)

    # ------------------------------------------------------------------ 读取
    def catalog(self) -> Dict[str, Dict[str, Any]]:
        return {code: dict(meta) for code, meta in ACTION_CATALOG.items()}

    def get(self, action_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, result_id, action_code, target_type, '
            'supplier_relation_id, vendor_category_id, customer_relation_id, '
            'item_id, payload, mode, status, idempotency_key, executed_by, '
            'executed_at, before_snapshot, after_snapshot, rollback_ref, '
            'error_message FROM %s WHERE id = ?' % TABLE, [action_id])
        if not rows:
            raise EvaluationActionError(
                ERROR_NOT_FOUND, '评估动作 id=%s 不存在' % action_id, 'id')
        row = dict(rows[0])
        row['payload'] = _loads(row.get('payload'), {})
        row['before_snapshot'] = _loads(row.get('before_snapshot'), {})
        row['after_snapshot'] = _loads(row.get('after_snapshot'), {})
        return row

    def list_by_result(self, result_id: Any) -> Any:
        rows = self.ds.query(
            'SELECT id, action_code, target_type, mode, status, '
            'idempotency_key, executed_at, error_message FROM %s '
            'WHERE result_id = ? ORDER BY id' % TABLE, [result_id])
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------ 建议
    def suggest(self, result_id: Any, action_code: str,
                payload: Optional[Dict[str, Any]] = None,
                actor: Any = None) -> Dict[str, Any]:
        meta = ACTION_CATALOG.get(action_code)
        if not meta:
            raise EvaluationActionError(
                ERROR_INVALID_FIELD, '未知动作编码: %s' % action_code,
                'action_code')
        result = self._load_result(result_id)
        if result.get('status') != 'confirmed':
            raise EvaluationActionError(
                ERROR_RESULT_NOT_CONFIRMED,
                '评估结果未确认，不能触发动作', 'status')
        subject = self._load_subject(result['plan_subject_id'])
        target_type = meta['target_type']
        target_ids = self._target_ids(subject, target_type)
        if not any(target_ids.values()):
            raise EvaluationActionError(
                ERROR_INVALID_FIELD,
                '评估对象缺少目标 id（%s）' % target_type, 'subject_id')

        payload = dict(payload or {})
        key = self._idempotency_key(result_id, action_code, target_ids, payload)
        existing = self.ds.query(
            'SELECT id FROM %s WHERE idempotency_key = ?' % TABLE, [key])
        if existing:
            return self.get(existing[0]['id'])

        record = {
            'result_id': int(result_id),
            'action_code': action_code,
            'target_type': target_type,
            'supplier_relation_id': target_ids.get('supplier_relation_id'),
            'customer_relation_id': target_ids.get('customer_relation_id'),
            'item_id': target_ids.get('item_id'),
            'vendor_category_id': payload.get('vendor_category_id'),
            'payload': _dumps(payload),
            'mode': meta['mode'],
            'status': 'suggested',
            'idempotency_key': key,
            'created_at': _now(),
            'created_by': actor,
        }
        action_id = self.ds.insert(TABLE, record)
        if self._auto_execute() and meta['mode'] == 'recommend':
            self.approve(action_id, actor)
            return self.execute(action_id, actor)
        return self.get(action_id)

    def approve(self, action_id: Any, actor: Any = None) -> Dict[str, Any]:
        action = self.get(action_id)
        if action.get('status') == 'approved':
            return action
        apply_state(self.ds, OBJECT, TABLE, 'approve', action_id,
                    status_column='status', updated_at_column=None,
                    extra_fields={'updated_by': actor},
                    error_factory=_transition_error)
        return self.get(action_id)

    def reject(self, action_id: Any, actor: Any = None,
               reason: Optional[str] = None) -> Dict[str, Any]:
        self.get(action_id)
        apply_state(self.ds, OBJECT, TABLE, 'reject', action_id,
                    status_column='status', updated_at_column=None,
                    extra_fields={'updated_by': actor,
                                  'error_message': reason},
                    reason_code=reason,
                    error_factory=_transition_error)
        return self.get(action_id)

    def expire(self, action_id: Any, actor: Any = None) -> Dict[str, Any]:
        self.get(action_id)
        apply_state(self.ds, OBJECT, TABLE, 'expire', action_id,
                    status_column='status', updated_at_column=None,
                    extra_fields={'updated_by': actor},
                    error_factory=_transition_error)
        return self.get(action_id)

    # ------------------------------------------------------------------ 执行
    def execute(self, action_id: Any, actor: Any = None) -> Dict[str, Any]:
        action = self.get(action_id)
        if action.get('status') == 'executed':
            return action
        if action.get('status') != 'approved':
            raise EvaluationActionError(
                ERROR_NEEDS_APPROVAL,
                '动作必须先审批（当前 %s）' % action.get('status'), 'status')
        handler = self._handlers.get(action['action_code'])
        if handler is None:
            raise EvaluationActionError(
                ERROR_NO_HANDLER,
                '动作 %s 暂无执行器' % action['action_code'], 'action_code')

        before = self._before_snapshot(action)
        try:
            outcome = handler(action, actor) or {}
        except Exception as exc:  # noqa: BLE001 - 记录失败后再抛出业务错误
            message = getattr(exc, 'message', None) or str(exc)
            code = getattr(exc, 'code', None) or ERROR_EXECUTE_FAILED
            apply_state(self.ds, OBJECT, TABLE, 'fail', action_id,
                        status_column='status', updated_at_column=None,
                        extra_fields={'updated_by': actor,
                                      'error_message': message[:500]},
                        error_factory=_transition_error)
            raise EvaluationActionError(code, message, 'action_code')

        after = outcome.get('after_snapshot') or outcome
        apply_state(self.ds, OBJECT, TABLE, 'execute', action_id,
                    status_column='status', updated_at_column=None,
                    extra_fields={
                        'executed_by': actor,
                        'executed_at': _now(),
                        'before_snapshot': _dumps(before),
                        'after_snapshot': _dumps(after),
                        'rollback_ref': outcome.get('rollback_ref'),
                        'updated_by': actor,
                    },
                    error_factory=_transition_error)
        return self.get(action_id)

    # ------------------------------------------------------------------ 执行器
    def _handle_suspend(self, action: Dict[str, Any],
                        actor: Any) -> Dict[str, Any]:
        payload = action.get('payload') or {}
        service = SupplierLifecycleService(self.ds)
        service.suspend(
            action['supplier_relation_id'],
            actor=actor,
            reason=payload.get('reason') or '绩效评估触发暂停',
            reason_code=payload.get('reason_code') or 'evaluation.suspend',
        )
        return {
            'lifecycle_stage': 'suspended',
            'relation_id': action['supplier_relation_id'],
        }

    def _handle_recommend_remediation(self, action: Dict[str, Any],
                                      actor: Any) -> Dict[str, Any]:
        """整改建议不直接改业务状态，只回写动作快照。"""
        payload = action.get('payload') or {}
        return {
            'remediation': payload.get('message') or '请按评估结论提交整改计划',
            'result_id': action.get('result_id'),
        }

    def _handle_set_abc(self, action: Dict[str, Any],
                        actor: Any) -> Dict[str, Any]:
        payload = action.get('payload') or {}
        abc_class = str(payload.get('abc_class') or '').strip().upper()
        if abc_class not in ('A', 'B', 'C'):
            raise EvaluationActionError(
                ERROR_INVALID_FIELD, 'abc_class 必须为 A/B/C', 'abc_class')
        item_id = action.get('item_id')
        rows = self.ds.query('SELECT id FROM items WHERE id = ?', [item_id])
        if not rows:
            raise EvaluationActionError(
                ERROR_INVALID_FIELD, '物料 id=%s 不存在' % item_id, 'item_id')
        self.ds.update('items', item_id, {'abc_class': abc_class,
                                          'updated_by': actor})
        return {'item_id': item_id, 'abc_class': abc_class}

    def _before_snapshot(self, action: Dict[str, Any]) -> Dict[str, Any]:
        target_type = action.get('target_type')
        try:
            if target_type == 'supplier' and action.get('supplier_relation_id'):
                rows = self.ds.query(
                    'SELECT lifecycle_stage, status FROM party_relations '
                    'WHERE id = ?', [action['supplier_relation_id']])
                return dict(rows[0]) if rows else {}
            if target_type == 'item' and action.get('item_id'):
                rows = self.ds.query(
                    'SELECT abc_class FROM items WHERE id = ?',
                    [action['item_id']])
                return dict(rows[0]) if rows else {}
        except Exception:  # noqa: BLE001 - 快照失败不阻断执行
            return {}
        return {}

    # ------------------------------------------------------------------ 内部
    def _load_result(self, result_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, plan_subject_id, status FROM %s WHERE id = ?'
            % RESULT_TABLE, [result_id])
        if not rows:
            raise EvaluationActionError(
                ERROR_RESULT_NOT_FOUND,
                '评估结果 id=%s 不存在' % result_id, 'result_id')
        return dict(rows[0])

    def _load_subject(self, plan_subject_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, object_type, supplier_relation_id, '
            'customer_relation_id, item_id FROM %s WHERE id = ?'
            % SUBJECT_TABLE, [plan_subject_id])
        if not rows:
            raise EvaluationActionError(
                ERROR_INVALID_FIELD,
                '计划对象 id=%s 不存在' % plan_subject_id, 'plan_subject_id')
        return dict(rows[0])

    @staticmethod
    def _target_ids(subject: Dict[str, Any], target_type: str) -> Dict[str, Any]:
        return {
            'supplier_relation_id': subject.get('supplier_relation_id')
            if target_type == 'supplier' else None,
            'customer_relation_id': subject.get('customer_relation_id')
            if target_type == 'customer' else None,
            'item_id': subject.get('item_id')
            if target_type == 'item' else None,
        }

    @staticmethod
    def _idempotency_key(result_id: Any, action_code: str,
                         target_ids: Dict[str, Any],
                         payload: Dict[str, Any]) -> str:
        raw = '|'.join((
            str(result_id),
            action_code,
            str(target_ids.get('supplier_relation_id') or ''),
            str(target_ids.get('customer_relation_id') or ''),
            str(target_ids.get('item_id') or ''),
            _dumps(payload) or '{}',
        ))
        return hashlib.sha1(raw.encode('utf-8')).hexdigest()

    def _auto_execute(self) -> bool:
        value = read_parameter(self.ds, AUTO_EXECUTE_PARAM,
                               DEFAULT_AUTO_EXECUTE)
        if isinstance(value, str):
            return value.strip().lower() in ('1', 'true', 'yes', 'on')
        return bool(value)


def _transition_error(exc: TransitionConflict) -> Exception:
    return EvaluationActionError(
        ERROR_TRANSITION, '动作状态迁移被拒: %s' % str(exc))