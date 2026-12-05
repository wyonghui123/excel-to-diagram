# -*- coding: utf-8 -*-
"""绩效评估结果服务（spec §4.5 / §4.6 / §7 / §8）。

职责:
  - 汇总计划对象逐指标评分 → 总分、等级、分类；
  - 计算版本 ``calc_version``：模板版本 + 引擎版本 + 策略/参数哈希；
  - 结果确认：``draft → confirmed``；重算生成新版本并把旧结果 ``superseded``；
  - 人工调整：独立表 ``evaluation_adjustments`` 存原值/调整值/原因/审批/有效期，
    ``effective`` 读取时叠加，不覆盖派生结果。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.parameter_reader import read_parameter
from meta.core.state_action import apply_state
from meta.core.transition_service import TransitionConflict

from meta.services.evaluation_classification_service import (
    EvaluationClassificationService,
)
from meta.services.evaluation_scoring_service import (
    EvaluationScoringService,
    default_missing_policy,
    evaluate,
)

TABLE = 'evaluation_results'
SUBJECT_TABLE = 'evaluation_plan_subjects'
PLAN_TABLE = 'evaluation_plans'
TEMPLATE_TABLE = 'evaluation_templates'
ADJUSTMENT_TABLE = 'evaluation_adjustments'
SCORE_TABLE = 'evaluation_scores'

OBJECT = 'evaluation_result'
ADJUSTMENT_OBJECT = 'evaluation_adjustment'
ENGINE_VERSION = 'eval-engine/1.0'
OVERRIDE_DAYS_PARAM = 'evaluation.override.expiry_days'
DEFAULT_OVERRIDE_DAYS = 30

TARGET_FIELDS = ('total_score', 'grade', 'classification', 'indicator_score')
ADJUSTMENT_STATUS_ACTIVE = ('pending', 'approved')

ERROR_RESULT_NOT_FOUND = 'EVALUATION_RESULT_NOT_FOUND'
ERROR_SUBJECT_NOT_FOUND = 'EVALUATION_RESULT_SUBJECT_NOT_FOUND'
ERROR_PLAN_NOT_FOUND = 'EVALUATION_RESULT_PLAN_NOT_FOUND'
ERROR_TEMPLATE_NOT_FOUND = 'EVALUATION_RESULT_TEMPLATE_NOT_FOUND'
ERROR_RESULT_CONFIRMED = 'EVALUATION_RESULT_ALREADY_CONFIRMED'
ERROR_INVALID_FIELD = 'EVALUATION_RESULT_INVALID_FIELD'
ERROR_TRANSITION = 'EVALUATION_RESULT_TRANSITION_INVALID'
ERROR_ADJUSTMENT_NOT_FOUND = 'EVALUATION_ADJUSTMENT_NOT_FOUND'
ERROR_ADJUSTMENT_TRANSITION = 'EVALUATION_ADJUSTMENT_TRANSITION_INVALID'


class EvaluationResultError(ValueError):
    """评估结果错误（携带稳定错误码）。"""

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


class EvaluationResultService:
    """结果汇总、确认与人工调整。"""

    def __init__(self, data_source):
        self.ds = data_source
        self.scoring = EvaluationScoringService(data_source)
        self.classification = EvaluationClassificationService(data_source)

    # ------------------------------------------------------------------ 读取
    def get(self, result_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, plan_subject_id, total_score, grade, classification, '
            'grade_scheme_id, as_of, calc_version, status, confirmed_by, '
            'confirmed_at FROM %s WHERE id = ?' % TABLE, [result_id])
        if not rows:
            raise EvaluationResultError(
                ERROR_RESULT_NOT_FOUND, '评估结果 id=%s 不存在' % result_id, 'id')
        row = dict(rows[0])
        row['classification'] = _loads(row.get('classification'), {})
        row['adjustments'] = self.list_adjustments(result_id)
        return row

    def list_by_plan(self, plan_id: Any) -> List[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT r.id, r.plan_subject_id, r.total_score, r.grade, r.status, '
            'r.calc_version, r.as_of FROM %s r '
            'JOIN %s s ON s.id = r.plan_subject_id '
            'WHERE s.plan_id = ? ORDER BY r.id' % (TABLE, SUBJECT_TABLE),
            [plan_id])
        return [dict(row) for row in rows]

    def list_adjustments(self, result_id: Any) -> List[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, result_id, target_field, indicator_id, original_value, '
            'adjusted_value, reason_code, reason, expires_at, approved_by, '
            'approved_at, status FROM %s WHERE result_id = ? ORDER BY id'
            % ADJUSTMENT_TABLE, [result_id])
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------ 计算
    def compute(self, plan_subject_id: Any, actor: Any = None,
                persist: bool = True) -> Dict[str, Any]:
        subject = self._load_subject(plan_subject_id)
        plan = self._load_plan(subject['plan_id'])
        template = self._load_template(plan['template_id'])
        indicators = self.scoring.list_indicators(template['id'])
        values = self.scoring.load_scores(plan_subject_id)
        policy = self._template_policy(template)
        outcome = evaluate(
            indicators, values, policy.get('missing_policy')
            or default_missing_policy(self.ds))

        total = outcome['total_score']
        grade = None
        classification: Dict[str, Any] = {}
        scheme_id = template.get('grade_scheme_id')
        if scheme_id:
            scheme = self.classification.get(scheme_id)
            if scheme.get('status') == 'active':
                classification = self.classification.classify(scheme, total)
                grade = classification.get('grade')

        payload = {
            'plan_subject_id': int(plan_subject_id),
            'total_score': total,
            'grade': grade,
            'classification': classification or None,
            'grade_scheme_id': scheme_id,
            'as_of': _now(),
            'calc_version': self.calc_version(template, policy),
            'updated_by': actor,
            'status_detail': outcome,
        }
        if not persist:
            return payload
        persisted = self._persist_result(payload, actor)
        persisted['status_detail'] = outcome
        return persisted

    def calc_version(self, template: Dict[str, Any],
                     policy: Optional[Dict[str, Any]] = None) -> str:
        raw = '|'.join((
            str(template.get('version')),
            ENGINE_VERSION,
            _dumps(policy or template.get('scoring_policy') or {}) or '{}',
        ))
        digest = hashlib.sha1(raw.encode('utf-8')).hexdigest()[:10]
        return '%s+%s+%s' % (template.get('version'), ENGINE_VERSION, digest)

    def _persist_result(self, payload: Dict[str, Any],
                        actor: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, status FROM %s WHERE plan_subject_id = ? '
            'ORDER BY id DESC' % TABLE, [payload['plan_subject_id']])
        record = {
            'plan_subject_id': payload['plan_subject_id'],
            'total_score': payload['total_score'],
            'grade': payload.get('grade'),
            'classification': _dumps(payload.get('classification')),
            'grade_scheme_id': payload.get('grade_scheme_id'),
            'as_of': payload['as_of'],
            'calc_version': payload['calc_version'],
        }
        if not rows:
            record['status'] = 'draft'
            record['created_at'] = _now()
            record['created_by'] = actor
            result_id = self.ds.insert(TABLE, record)
        else:
            latest = rows[0]
            if latest['status'] == 'draft':
                record['updated_by'] = actor
                result_id = latest['id']
                self.ds.update(TABLE, result_id, record)
            else:
                apply_state(self.ds, OBJECT, TABLE, 'supersede', latest['id'],
                            status_column='status', updated_at_column=None,
                            extra_fields={'updated_by': actor},
                            error_factory=_result_transition_error)
                record['status'] = 'draft'
                record['created_at'] = _now()
                record['created_by'] = actor
                result_id = self.ds.insert(TABLE, record)
        return self.get(result_id)

    def confirm(self, result_id: Any, actor: Any = None) -> Dict[str, Any]:
        result = self.get(result_id)
        if result.get('status') == 'confirmed':
            raise EvaluationResultError(
                ERROR_RESULT_CONFIRMED, '评估结果已确认', 'status')
        apply_state(self.ds, OBJECT, TABLE, 'confirm', result_id,
                    status_column='status', updated_at_column=None,
                    extra_fields={'confirmed_by': actor,
                                  'confirmed_at': _now(),
                                  'updated_by': actor},
                    error_factory=_result_transition_error)
        return self.get(result_id)

    def supersede(self, result_id: Any, actor: Any = None) -> Dict[str, Any]:
        self.get(result_id)
        apply_state(self.ds, OBJECT, TABLE, 'supersede', result_id,
                    status_column='status', updated_at_column=None,
                    extra_fields={'updated_by': actor},
                    error_factory=_result_transition_error)
        return self.get(result_id)

    # ------------------------------------------------------------------ 调整
    def adjust(self, result_id: Any, payload: Dict[str, Any],
               actor: Any = None) -> Dict[str, Any]:
        result = self.get(result_id)
        data = dict(payload or {})
        target_field = str(data.get('target_field') or '').strip()
        if target_field not in TARGET_FIELDS:
            raise EvaluationResultError(
                ERROR_INVALID_FIELD,
                'target_field 非法: %s' % target_field, 'target_field')
        adjusted_value = data.get('adjusted_value')
        if adjusted_value in (None, ''):
            raise EvaluationResultError(
                ERROR_INVALID_FIELD, 'adjusted_value 必填', 'adjusted_value')
        reason = str(data.get('reason') or '').strip()
        if not reason:
            raise EvaluationResultError(
                ERROR_INVALID_FIELD, '调整原因必填', 'reason')
        reason_code = str(data.get('reason_code') or '').strip()
        if not reason_code:
            raise EvaluationResultError(
                ERROR_INVALID_FIELD, 'reason_code 必填', 'reason_code')

        original_value = self._original_value(result, target_field,
                                              data.get('indicator_id'))
        days = self._override_days()
        record = {
            'result_id': int(result_id),
            'target_field': target_field,
            'indicator_id': data.get('indicator_id'),
            'original_value': str(original_value),
            'adjusted_value': str(adjusted_value),
            'reason_code': reason_code,
            'reason': reason,
            'expires_at': (datetime.now() + timedelta(days=days))
            .strftime('%Y-%m-%d %H:%M:%S'),
            'status': 'pending',
            'created_at': _now(),
            'created_by': actor,
        }
        adjustment_id = self.ds.insert(ADJUSTMENT_TABLE, record)
        rows = self.ds.query(
            'SELECT id, result_id, target_field, indicator_id, original_value, '
            'adjusted_value, reason_code, reason, expires_at, approved_by, '
            'approved_at, status FROM %s WHERE id = ?' % ADJUSTMENT_TABLE,
            [adjustment_id])
        return dict(rows[0])

    def transition_adjustment(self, adjustment_id: Any, action: str,
                              actor: Any = None,
                              reason: Optional[str] = None) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, status FROM %s WHERE id = ?' % ADJUSTMENT_TABLE,
            [adjustment_id])
        if not rows:
            raise EvaluationResultError(
                ERROR_ADJUSTMENT_NOT_FOUND,
                '评估调整 id=%s 不存在' % adjustment_id, 'id')
        extra: Dict[str, Any] = {'updated_by': actor}
        if action == 'approve':
            extra['approved_by'] = actor
            extra['approved_at'] = _now()
        apply_state(self.ds, ADJUSTMENT_OBJECT, ADJUSTMENT_TABLE, action,
                    adjustment_id, status_column='status',
                    updated_at_column=None, extra_fields=extra,
                    reason_code=reason,
                    error_factory=_adjustment_transition_error)
        rows = self.ds.query(
            'SELECT id, result_id, target_field, indicator_id, original_value, '
            'adjusted_value, reason_code, reason, expires_at, approved_by, '
            'approved_at, status FROM %s WHERE id = ?' % ADJUSTMENT_TABLE,
            [adjustment_id])
        return dict(rows[0])

    def expire_adjustments(self, result_id: Any, actor: Any = None) -> int:
        now = _now()
        rows = self.ds.query(
            'SELECT id FROM %s WHERE result_id = ? AND status = ? '
            'AND expires_at IS NOT NULL AND expires_at < ?'
            % ADJUSTMENT_TABLE, [result_id, 'approved', now])
        for row in rows:
            apply_state(self.ds, ADJUSTMENT_OBJECT, ADJUSTMENT_TABLE, 'expire',
                        row['id'], status_column='status',
                        updated_at_column=None,
                        extra_fields={'updated_by': actor},
                        error_factory=_adjustment_transition_error)
        return len(rows)

    def effective(self, result_id: Any) -> Dict[str, Any]:
        """读取时叠加「已批准且未过期」的人工调整。"""
        result = self.get(result_id)
        effective = {
            'result_id': result['id'],
            'total_score': result['total_score'],
            'grade': result.get('grade'),
            'classification': result.get('classification') or {},
            'indicator_overrides': {},
            'applied_adjustments': [],
        }
        now = _now()
        for adjustment in result.get('adjustments') or []:
            if adjustment.get('status') != 'approved':
                continue
            expires_at = adjustment.get('expires_at')
            if expires_at and str(expires_at) < now:
                continue
            field = adjustment.get('target_field')
            value = adjustment.get('adjusted_value')
            if field == 'total_score':
                try:
                    effective['total_score'] = float(value)
                except (TypeError, ValueError):
                    continue
            elif field == 'grade':
                effective['grade'] = value
            elif field == 'classification':
                effective['classification'] = _loads(value, {})
            elif field == 'indicator_score':
                effective['indicator_overrides'][adjustment.get('indicator_id')] = value
            effective['applied_adjustments'].append(adjustment['id'])
        return effective

    # ------------------------------------------------------------------ 内部
    def _load_subject(self, plan_subject_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, plan_id, object_type, supplier_relation_id, '
            'customer_relation_id, item_id, status FROM %s WHERE id = ?'
            % SUBJECT_TABLE, [plan_subject_id])
        if not rows:
            raise EvaluationResultError(
                ERROR_SUBJECT_NOT_FOUND,
                '计划对象 id=%s 不存在' % plan_subject_id, 'plan_subject_id')
        return dict(rows[0])

    def _load_plan(self, plan_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, template_id, template_version, status FROM %s '
            'WHERE id = ?' % PLAN_TABLE, [plan_id])
        if not rows:
            raise EvaluationResultError(
                ERROR_PLAN_NOT_FOUND, '评估计划 id=%s 不存在' % plan_id,
                'plan_id')
        return dict(rows[0])

    def _load_template(self, template_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, code, version, status, grade_scheme_id, scoring_policy '
            'FROM %s WHERE id = ?' % TEMPLATE_TABLE, [template_id])
        if not rows:
            raise EvaluationResultError(
                ERROR_TEMPLATE_NOT_FOUND,
                '评估模板 id=%s 不存在' % template_id, 'template_id')
        row = dict(rows[0])
        row['scoring_policy'] = _loads(row.get('scoring_policy'), {})
        return row

    @staticmethod
    def _template_policy(template: Dict[str, Any]) -> Dict[str, Any]:
        policy = template.get('scoring_policy')
        return policy if isinstance(policy, dict) else {}

    def _override_days(self) -> int:
        value = read_parameter(self.ds, OVERRIDE_DAYS_PARAM,
                               DEFAULT_OVERRIDE_DAYS)
        try:
            return max(1, int(value))
        except (TypeError, ValueError):
            return DEFAULT_OVERRIDE_DAYS

    def _original_value(self, result: Dict[str, Any], target_field: str,
                        indicator_id: Any) -> Any:
        if target_field == 'total_score':
            return result.get('total_score')
        if target_field == 'grade':
            return result.get('grade')
        if target_field == 'classification':
            return _dumps(result.get('classification') or {})
        rows = self.ds.query(
            'SELECT normalized_score FROM %s WHERE plan_subject_id = ? '
            'AND indicator_id = ?' % SCORE_TABLE,
            [result['plan_subject_id'], indicator_id])
        return rows[0]['normalized_score'] if rows else None


def _result_transition_error(exc: TransitionConflict) -> Exception:
    return EvaluationResultError(
        ERROR_TRANSITION, '结果状态迁移被拒: %s' % str(exc))


def _adjustment_transition_error(exc: TransitionConflict) -> Exception:
    return EvaluationResultError(
        ERROR_ADJUSTMENT_TRANSITION, '调整状态迁移被拒: %s' % str(exc))