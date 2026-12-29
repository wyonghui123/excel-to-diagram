# -*- coding: utf-8 -*-
"""绩效评估计划服务（spec §4.3 / §4.4 / §11）。

职责:
  - 计划 CRUD（仅 draft 可改）；
  - 范围展开：``selected`` / ``category`` / ``segment`` / ``all`` → 计划对象；
  - 状态机：``run → score → submit → approve → close``，``cancel`` 兜底；
  - 幂等键：``hash(plan_id, template_version, period_start, period_end,
    subject_type, engine_version)``，供批算任务去重。

范围上限由控制参数 ``evaluation.plan.max_subjects`` 控制（默认 5000）。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.parameter_reader import read_parameter
from meta.core.state_action import apply_state
from meta.core.transition_service import TransitionConflict

TABLE = 'evaluation_plans'
SUBJECT_TABLE = 'evaluation_plan_subjects'
TEMPLATE_TABLE = 'evaluation_templates'
OBJECT = 'evaluation_plan'
SUBJECT_OBJECT = 'evaluation_plan_subject'

ENGINE_VERSION = 'eval-engine/1.0'
MAX_SUBJECTS_PARAM = 'evaluation.plan.max_subjects'
DEFAULT_MAX_SUBJECTS = 5000

OBJECT_TYPES = ('supplier', 'customer', 'item')
SCOPE_TYPES = ('all', 'category', 'segment', 'selected')
PERIOD_TYPES = ('month', 'quarter', 'year', 'custom')
PLAN_ACTIONS = ('run', 'score', 'submit', 'approve', 'close', 'cancel')

UPDATABLE_FIELDS = (
    'name',
    'scope_type',
    'scope_filter',
    'period_type',
    'period_start',
    'period_end',
    'owner_employee_id',
    'reviewer_employee_id',
)

ERROR_NOT_FOUND = 'EVALUATION_PLAN_NOT_FOUND'
ERROR_CODE_DUPLICATE = 'EVALUATION_PLAN_CODE_DUPLICATE'
ERROR_INVALID_FIELD = 'EVALUATION_PLAN_INVALID_FIELD'
ERROR_TEMPLATE_NOT_FOUND = 'EVALUATION_PLAN_TEMPLATE_NOT_FOUND'
ERROR_TEMPLATE_INACTIVE = 'EVALUATION_PLAN_TEMPLATE_INACTIVE'
ERROR_NOT_EDITABLE = 'EVALUATION_PLAN_NOT_EDITABLE'
ERROR_MAX_SUBJECTS = 'EVALUATION_PLAN_MAX_SUBJECTS'
ERROR_NO_SUBJECT = 'EVALUATION_PLAN_NO_SUBJECT'
ERROR_SCOPE_EMPTY = 'EVALUATION_PLAN_SCOPE_EMPTY'
ERROR_TRANSITION = 'EVALUATION_PLAN_TRANSITION_INVALID'
ERROR_SUBJECT_NOT_FOUND = 'EVALUATION_PLAN_SUBJECT_NOT_FOUND'
#: [SASS B4 2026-12-29] subject.object_type 非法（无法分派评估动作适配器）
ERROR_SUBJECT_OBJECT_INVALID = 'EVALUATION_PLAN_SUBJECT_OBJECT_INVALID'


class EvaluationPlanError(ValueError):
    """评估计划错误（携带稳定错误码）。"""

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
    return json.dumps(value, ensure_ascii=False)


def _as_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value in (None, ''):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


class EvaluationPlanService:
    """评估计划服务。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读取
    def get(self, plan_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, code, name, template_id, template_version, object_type, '
            'scope_type, scope_filter, period_type, period_start, period_end, '
            'status, owner_employee_id, reviewer_employee_id, run_at, closed_at '
            'FROM %s WHERE id = ?' % TABLE, [plan_id])
        if not rows:
            raise EvaluationPlanError(
                ERROR_NOT_FOUND, '评估计划 id=%s 不存在' % plan_id, 'id')
        row = dict(rows[0])
        row['scope_filter'] = _loads(row.get('scope_filter'), {})
        row['summary'] = self.summary(row['id'])
        return row

    def list(self, object_type: Optional[str] = None,
             status: Optional[str] = None) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if object_type:
            clauses.append('object_type = ?')
            params.append(object_type)
        if status:
            clauses.append('status = ?')
            params.append(status)
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        rows = self.ds.query(
            'SELECT id, code, name, template_id, template_version, object_type, '
            'scope_type, period_type, period_start, period_end, status '
            'FROM %s%s ORDER BY id DESC' % (TABLE, where), params)
        return [dict(row) for row in rows]

    def summary(self, plan_id: Any) -> Dict[str, int]:
        rows = self.ds.query(
            'SELECT status, COUNT(*) AS cnt FROM %s WHERE plan_id = ? '
            'GROUP BY status' % SUBJECT_TABLE, [plan_id])
        return {row['status']: int(row['cnt']) for row in rows}

    def list_subjects(self, plan_id: Any) -> List[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, plan_id, object_type, supplier_relation_id, '
            'customer_relation_id, item_id, subject_snapshot, status, '
            'skip_reason FROM %s WHERE plan_id = ? ORDER BY id'
            % SUBJECT_TABLE, [plan_id])
        result = []
        for row in rows:
            item = dict(row)
            item['subject_snapshot'] = _loads(item.get('subject_snapshot'), {})
            result.append(item)
        return result

    # ------------------------------------------------------------------ 写入
    def create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(payload or {})
        code = str(data.get('code') or '').strip()
        name = str(data.get('name') or '').strip()
        template_id = _as_int(data.get('template_id'))
        if not code:
            raise EvaluationPlanError(
                ERROR_INVALID_FIELD, 'code 必填', 'code')
        if not name:
            raise EvaluationPlanError(
                ERROR_INVALID_FIELD, 'name 必填', 'name')
        if template_id is None:
            raise EvaluationPlanError(
                ERROR_INVALID_FIELD, 'template_id 必填', 'template_id')
        template = self._load_template(template_id)
        if template.get('status') != 'active':
            raise EvaluationPlanError(
                ERROR_TEMPLATE_INACTIVE,
                '模板 %s 未生效，不能创建计划' % template.get('code'),
                'template_id')
        if self.ds.query('SELECT id FROM %s WHERE code = ?' % TABLE, [code]):
            raise EvaluationPlanError(
                ERROR_CODE_DUPLICATE, '计划编码 %s 已存在' % code, 'code')

        scope_type = str(data.get('scope_type') or 'selected')
        if scope_type not in SCOPE_TYPES:
            raise EvaluationPlanError(
                ERROR_INVALID_FIELD, 'scope_type 非法: %s' % scope_type,
                'scope_type')
        period_type = str(data.get('period_type') or 'quarter')
        if period_type not in PERIOD_TYPES:
            raise EvaluationPlanError(
                ERROR_INVALID_FIELD, 'period_type 非法: %s' % period_type,
                'period_type')
        period_start = data.get('period_start')
        period_end = data.get('period_end')
        if not period_start or not period_end:
            raise EvaluationPlanError(
                ERROR_INVALID_FIELD, 'period_start / period_end 必填',
                'period_start')
        if str(period_start) > str(period_end):
            raise EvaluationPlanError(
                ERROR_INVALID_FIELD, 'period_start 不能晚于 period_end',
                'period_start')

        record = {
            'code': code,
            'name': name,
            'template_id': template_id,
            'template_version': template.get('version'),
            'object_type': template.get('object_type'),
            'scope_type': scope_type,
            'scope_filter': _dumps(data.get('scope_filter')),
            'period_type': period_type,
            'period_start': period_start,
            'period_end': period_end,
            'status': 'draft',
            'owner_employee_id': _as_int(data.get('owner_employee_id')),
            'reviewer_employee_id': _as_int(data.get('reviewer_employee_id')),
            'created_at': _now(),
            'created_by': data.get('actor'),
        }
        plan_id = self.ds.insert(TABLE, record)
        if data.get('subjects'):
            self.expand_subjects(plan_id, data.get('subjects'),
                                 actor=data.get('actor'))
        return self.get(plan_id)

    def update(self, plan_id: Any, payload: Dict[str, Any]) -> Dict[str, Any]:
        existing = self.get(plan_id)
        if existing.get('status') != 'draft':
            raise EvaluationPlanError(
                ERROR_NOT_EDITABLE,
                '计划 %s 已开始执行，不能修改' % existing.get('code'), 'status')
        data = dict(payload or {})
        if 'code' in data and str(data.get('code') or '').strip() != existing['code']:
            raise EvaluationPlanError(
                ERROR_INVALID_FIELD, '计划编码创建后不可修改', 'code')
        if 'template_id' in data and _as_int(data.get('template_id')) \
                != int(existing['template_id']):
            raise EvaluationPlanError(
                ERROR_INVALID_FIELD, '模板只能通过新建计划更换', 'template_id')

        fields: Dict[str, Any] = {}
        for key in UPDATABLE_FIELDS:
            if key not in data:
                continue
            value = data.get(key)
            if key == 'scope_filter':
                value = _dumps(value)
            elif key in ('owner_employee_id', 'reviewer_employee_id'):
                value = _as_int(value)
            fields[key] = value
        if fields:
            fields['updated_by'] = data.get('actor')
            self.ds.update(TABLE, existing['id'], fields)
        if data.get('subjects'):
            self.expand_subjects(existing['id'], data.get('subjects'),
                                 actor=data.get('actor'))
        return self.get(existing['id'])

    # ------------------------------------------------------------------ 范围
    def expand_subjects(self, plan_id: Any,
                        explicit: Optional[List[Any]] = None,
                        actor: Any = None) -> Dict[str, Any]:
        plan = self.get(plan_id)
        object_type = plan['object_type']
        candidates = self._candidate_subjects(plan, explicit)
        max_subjects = self._max_subjects()
        if len(candidates) > max_subjects:
            raise EvaluationPlanError(
                ERROR_MAX_SUBJECTS,
                '计划对象数 %s 超过上限 %s'
                % (len(candidates), max_subjects), 'scope_type')
        existing_keys = {
            self._subject_key(row)
            for row in self.list_subjects(plan_id)
        }
        created = 0
        skipped = 0
        for candidate in candidates:
            key = self._subject_key(candidate)
            if key in existing_keys:
                skipped += 1
                continue
            self.ds.insert(SUBJECT_TABLE, {
                'plan_id': plan_id,
                'object_type': object_type,
                'supplier_relation_id': candidate.get('supplier_relation_id'),
                'customer_relation_id': candidate.get('customer_relation_id'),
                'item_id': candidate.get('item_id'),
                'subject_snapshot': _dumps(candidate.get('snapshot')),
                'status': 'pending',
                'created_at': _now(),
                'created_by': actor,
            })
            existing_keys.add(key)
            created += 1
        if not candidates:
            raise EvaluationPlanError(
                ERROR_SCOPE_EMPTY, '范围条件未匹配到任何评估对象', 'scope_type')
        return {'created': created, 'skipped': skipped,
                'total': len(existing_keys)}

    def transition(self, plan_id: Any, action: str,
                   actor: Any = None, reason: Optional[str] = None) -> Dict[str, Any]:
        if action not in PLAN_ACTIONS:
            raise EvaluationPlanError(
                ERROR_INVALID_FIELD, '未知计划动作: %s' % action, 'action')
        plan = self.get(plan_id)
        if action == 'run' and not plan.get('summary'):
            raise EvaluationPlanError(
                ERROR_NO_SUBJECT, '计划没有评估对象，不能执行', 'subjects')
        extra: Dict[str, Any] = {'updated_by': actor}
        if action == 'run':
            extra['run_at'] = _now()
        elif action == 'close':
            extra['closed_at'] = _now()
        apply_state(self.ds, OBJECT, TABLE, action, plan_id,
                    status_column='status', updated_at_column=None,
                    extra_fields=extra, reason_code=reason,
                    error_factory=_transition_error)
        return self.get(plan_id)

    def transition_subject(self, subject_id: Any, action: str,
                           actor: Any = None,
                           reason: Optional[str] = None) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, plan_id, status, object_type FROM %s WHERE id = ?'
            % SUBJECT_TABLE, [subject_id])
        if not rows:
            raise EvaluationPlanError(
                ERROR_SUBJECT_NOT_FOUND, '计划对象 id=%s 不存在' % subject_id,
                'id')
        # [SASS B4 2026-12-29] 按 object_type 分派评估动作适配器；非法类型
        # 返回明确领域错误而非未捕获异常（500）
        from meta.services.evaluation_action_adapters import (
            ActionAdapterError,
            get_adapter,
        )
        object_type = rows[0].get('object_type')
        try:
            get_adapter(str(object_type or ''), self.ds)
        except ActionAdapterError as exc:
            raise EvaluationPlanError(
                ERROR_SUBJECT_OBJECT_INVALID, str(exc), 'object_type') from exc
        extra: Dict[str, Any] = {'updated_by': actor}
        if action == 'skip':
            extra['skip_reason'] = reason
        apply_state(self.ds, SUBJECT_OBJECT, SUBJECT_TABLE, action, subject_id,
                    status_column='status', updated_at_column=None,
                    extra_fields=extra, reason_code=reason,
                    error_factory=_transition_error)
        rows = self.ds.query(
            'SELECT id, plan_id, status FROM %s WHERE id = ?' % SUBJECT_TABLE,
            [subject_id])
        return dict(rows[0])

    def idempotency_key(self, plan_id: Any) -> str:
        plan = self.get(plan_id)
        raw = '|'.join(str(part) for part in (
            plan.get('id'),
            plan.get('template_version'),
            plan.get('period_start'),
            plan.get('period_end'),
            plan.get('object_type'),
            ENGINE_VERSION,
        ))
        return hashlib.sha1(raw.encode('utf-8')).hexdigest()

    # ------------------------------------------------------------------ 内部
    def _max_subjects(self) -> int:
        value = read_parameter(self.ds, MAX_SUBJECTS_PARAM,
                               DEFAULT_MAX_SUBJECTS)
        try:
            return max(1, int(value))
        except (TypeError, ValueError):
            return DEFAULT_MAX_SUBJECTS

    def _load_template(self, template_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, code, version, status, object_type FROM %s WHERE id = ?'
            % TEMPLATE_TABLE, [template_id])
        if not rows:
            raise EvaluationPlanError(
                ERROR_TEMPLATE_NOT_FOUND,
                '模板 id=%s 不存在' % template_id, 'template_id')
        return dict(rows[0])

    def _candidate_subjects(self, plan: Dict[str, Any],
                            explicit: Optional[List[Any]]) -> List[Dict[str, Any]]:
        if explicit is not None:
            return [self._normalize_subject(plan['object_type'], item)
                    for item in explicit]
        scope_type = plan.get('scope_type')
        scope_filter = plan.get('scope_filter') or {}
        ids = scope_filter.get('ids') or scope_filter.get('subject_ids')
        if scope_type == 'selected':
            return [self._normalize_subject(plan['object_type'], item)
                    for item in (ids or [])]
        return self._resolve_by_scope(plan, scope_filter)

    def _resolve_by_scope(self, plan: Dict[str, Any],
                          scope_filter: Dict[str, Any]) -> List[Dict[str, Any]]:
        object_type = plan['object_type']
        if object_type in ('supplier', 'customer'):
            return self._resolve_relations(object_type, scope_filter)
        if object_type == 'item':
            return self._resolve_items(scope_filter)
        return []

    def _resolve_relations(self, object_type: str,
                           scope_filter: Dict[str, Any]) -> List[Dict[str, Any]]:
        role = 'vendor' if object_type == 'supplier' else 'customer'
        clauses = ['role = ?']
        params: List[Any] = [role]
        stages = scope_filter.get('lifecycle_stages')
        if stages:
            placeholders = ','.join('?' for _ in stages)
            clauses.append('lifecycle_stage IN (%s)' % placeholders)
            params.extend(stages)
        relation_ids = scope_filter.get('relation_ids')
        if relation_ids:
            placeholders = ','.join('?' for _ in relation_ids)
            clauses.append('id IN (%s)' % placeholders)
            params.extend(relation_ids)
        try:
            rows = self.ds.query(
                'SELECT id, lifecycle_stage, status FROM party_relations '
                'WHERE %s' % ' AND '.join(clauses), params)
        except Exception:  # noqa: BLE001 - 主体表未迁移时视为空范围
            return []
        result = []
        for row in rows:
            if row.get('status') not in (None, 'active'):
                continue
            key = 'supplier_relation_id' if object_type == 'supplier' \
                else 'customer_relation_id'
            result.append({
                key: row['id'],
                'snapshot': {
                    'relation_id': row['id'],
                    'lifecycle_stage': row.get('lifecycle_stage'),
                },
            })
        return result

    def _resolve_items(self, scope_filter: Dict[str, Any]) -> List[Dict[str, Any]]:
        item_ids = scope_filter.get('item_ids') or scope_filter.get('ids')
        if item_ids:
            return [self._normalize_subject('item', item_id)
                    for item_id in item_ids]
        try:
            rows = self.ds.query('SELECT id FROM items')
        except Exception:  # noqa: BLE001 - 物料表未迁移时视为空范围
            return []
        return [{'item_id': row['id'], 'snapshot': {'item_id': row['id']}}
                for row in rows]

    def _normalize_subject(self, object_type: str,
                           item: Any) -> Dict[str, Any]:
        if isinstance(item, dict):
            supplier_id = _as_int(item.get('supplier_relation_id'))
            customer_id = _as_int(item.get('customer_relation_id'))
            item_id = _as_int(item.get('item_id'))
            subject_id = _as_int(item.get('subject_id'))
            snapshot = item.get('snapshot') or {}
        else:
            supplier_id, customer_id, item_id = None, None, None
            subject_id = _as_int(item)
            snapshot = {}
        if object_type == 'supplier' and not supplier_id:
            supplier_id = subject_id
        elif object_type == 'customer' and not customer_id:
            customer_id = subject_id
        elif object_type == 'item' and not item_id:
            item_id = subject_id
        return {
            'supplier_relation_id': supplier_id,
            'customer_relation_id': customer_id,
            'item_id': item_id,
            'snapshot': snapshot,
        }

    @staticmethod
    def _subject_key(candidate: Dict[str, Any]) -> str:
        return '|'.join(str(candidate.get(key) or '') for key in (
            'supplier_relation_id', 'customer_relation_id', 'item_id'))


def _transition_error(exc: TransitionConflict) -> Exception:
    return EvaluationPlanError(
        ERROR_TRANSITION, '计划状态迁移被拒: %s' % str(exc))