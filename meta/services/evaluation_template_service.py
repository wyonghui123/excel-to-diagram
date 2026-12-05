# -*- coding: utf-8 -*-
"""绩效评估模板服务（spec §4.1 / §4.2）。

职责:
  - 模板与指标的新增、修改、查详情；
  - 发布 / 退役：``draft → active → retired`` 走 YAML transitions；
  - 版本不可原地改：已发布模板只允许 ``clone_version`` 升版；
  - 唯一 active：同一 ``object_type + category_id`` 同时只允许一个 active；
  - 发布前校验：至少一个计分指标、权重合计与 ``scoring_policy`` 一致。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.state_action import apply_state
from meta.core.transition_service import TransitionConflict

TABLE = 'evaluation_templates'
INDICATOR_TABLE = 'evaluation_indicators'
OBJECT = 'evaluation_template'

OBJECT_TYPES = ('supplier', 'customer', 'item')
DIRECTIONS = ('higher_better', 'lower_better')
METRIC_TYPES = ('quantitative', 'qualitative', 'gate')
MISSING_POLICIES = ('exclude_renormalize', 'zero', 'fail', 'manual')
VETO_SCOPES = ('none', 'indicator', 'dimension', 'overall')

UPDATABLE_FIELDS = (
    'name',
    'category_id',
    'effective_from',
    'effective_to',
    'scoring_policy',
    'grade_scheme_id',
    'owner_employee_id',
    'description',
)

ERROR_NOT_FOUND = 'EVALUATION_TEMPLATE_NOT_FOUND'
ERROR_CODE_DUPLICATE = 'EVALUATION_TEMPLATE_CODE_DUPLICATE'
ERROR_CODE_IMMUTABLE = 'EVALUATION_TEMPLATE_CODE_IMMUTABLE'
ERROR_VERSION_IMMUTABLE = 'EVALUATION_TEMPLATE_VERSION_IMMUTABLE'
ERROR_NOT_EDITABLE = 'EVALUATION_TEMPLATE_NOT_EDITABLE'
ERROR_ACTIVE_EXISTS = 'EVALUATION_TEMPLATE_ACTIVE_EXISTS'
ERROR_NO_INDICATOR = 'EVALUATION_TEMPLATE_NO_INDICATOR'
ERROR_WEIGHT_INVALID = 'EVALUATION_TEMPLATE_WEIGHT_INVALID'
ERROR_INVALID_FIELD = 'EVALUATION_TEMPLATE_INVALID_FIELD'
ERROR_TRANSITION = 'EVALUATION_TEMPLATE_TRANSITION_INVALID'


class EvaluationTemplateError(ValueError):
    """评估模板错误（携带稳定错误码）。"""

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


def _num(value: Any) -> Optional[float]:
    if value in (None, ''):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


class EvaluationTemplateService:
    """评估模板与指标服务。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读取
    def get(self, template_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, code, name, object_type, category_id, version, status, '
            'effective_from, effective_to, scoring_policy, grade_scheme_id, '
            'owner_employee_id, description FROM %s WHERE id = ?' % TABLE,
            [template_id])
        if not rows:
            raise EvaluationTemplateError(
                ERROR_NOT_FOUND, '评估模板 id=%s 不存在' % template_id, 'id')
        row = dict(rows[0])
        row['scoring_policy'] = _loads(row.get('scoring_policy'), {})
        row['indicators'] = self.list_indicators(row['id'])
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
            'SELECT id, code, name, object_type, category_id, version, status, '
            'scoring_policy FROM %s%s ORDER BY object_type, code, version DESC'
            % (TABLE, where), params)
        result = []
        for row in rows:
            item = dict(row)
            item['scoring_policy'] = _loads(item.get('scoring_policy'), {})
            result.append(item)
        return result

    def list_indicators(self, template_id: Any) -> List[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, template_id, code, name, dimension, weight, direction, '
            'metric_type, provider_code, source_params, score_min, score_target, '
            'score_max, missing_policy, veto_scope, veto_threshold, sort_order '
            'FROM %s WHERE template_id = ? ORDER BY sort_order, id'
            % INDICATOR_TABLE, [template_id])
        result = []
        for row in rows:
            item = dict(row)
            item['source_params'] = _loads(item.get('source_params'), {})
            result.append(item)
        return result

    def find_active(self, object_type: str,
                    category_id: Any = None) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, code, name, object_type, category_id, version '
            'FROM %s WHERE object_type = ? AND status = ?' % TABLE,
            [object_type, 'active'])
        wanted = _as_int(category_id)
        for row in rows:
            if _as_int(row.get('category_id')) == wanted:
                return dict(row)
        return None

    # ------------------------------------------------------------------ 写入
    def create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(payload or {})
        code = str(data.get('code') or '').strip()
        name = str(data.get('name') or '').strip()
        object_type = str(data.get('object_type') or '').strip()
        if not code:
            raise EvaluationTemplateError(
                ERROR_INVALID_FIELD, 'code 必填', 'code')
        if not name:
            raise EvaluationTemplateError(
                ERROR_INVALID_FIELD, 'name 必填', 'name')
        if object_type not in OBJECT_TYPES:
            raise EvaluationTemplateError(
                ERROR_INVALID_FIELD, 'object_type 非法: %s' % object_type,
                'object_type')
        if self.ds.query('SELECT id FROM %s WHERE code = ?' % TABLE, [code]):
            raise EvaluationTemplateError(
                ERROR_CODE_DUPLICATE, '模板编码 %s 已存在' % code, 'code')

        indicators = data.get('indicators') or []
        self._validate_indicators(indicators,
                                  _loads(data.get('scoring_policy'), {}))
        record = {
            'code': code,
            'name': name,
            'object_type': object_type,
            'category_id': _as_int(data.get('category_id')),
            'version': _as_int(data.get('version'), 1) or 1,
            'status': 'draft',
            'effective_from': data.get('effective_from'),
            'effective_to': data.get('effective_to'),
            'scoring_policy': _dumps(data.get('scoring_policy')),
            'grade_scheme_id': _as_int(data.get('grade_scheme_id')),
            'owner_employee_id': _as_int(data.get('owner_employee_id')),
            'description': data.get('description'),
            'created_at': _now(),
            'created_by': data.get('actor'),
        }
        template_id = self.ds.insert(TABLE, record)
        for index, indicator in enumerate(indicators):
            self._insert_indicator(template_id, indicator, index,
                                   data.get('actor'))
        return self.get(template_id)

    def update(self, template_id: Any, payload: Dict[str, Any]) -> Dict[str, Any]:
        existing = self.get(template_id)
        data = dict(payload or {})
        if existing.get('status') != 'draft':
            raise EvaluationTemplateError(
                ERROR_NOT_EDITABLE,
                '模板 %s 已发布，不能原地修改；请 clone_version 升版'
                % existing.get('code'), 'status')
        if 'code' in data and str(data.get('code') or '').strip() != existing['code']:
            raise EvaluationTemplateError(
                ERROR_CODE_IMMUTABLE, '模板编码创建后不可修改', 'code')
        if 'version' in data and _as_int(data.get('version')) != existing['version']:
            raise EvaluationTemplateError(
                ERROR_VERSION_IMMUTABLE, '版本号只能通过 clone_version 递进',
                'version')

        fields: Dict[str, Any] = {}
        for key in UPDATABLE_FIELDS:
            if key not in data:
                continue
            value = data.get(key)
            if key in ('scoring_policy',):
                value = _dumps(value)
            elif key in ('category_id', 'grade_scheme_id', 'owner_employee_id'):
                value = _as_int(value)
            fields[key] = value
        if fields:
            fields['updated_by'] = data.get('actor')
            self.ds.update(TABLE, existing['id'], fields)

        if 'indicators' in data:
            indicators = data.get('indicators') or []
            policy = _loads(fields.get('scoring_policy',
                                      existing.get('scoring_policy')), {})
            self._validate_indicators(indicators, policy)
            self._replace_indicators(existing['id'], indicators,
                                     data.get('actor'))
        return self.get(existing['id'])

    def clone_version(self, template_id: Any,
                      actor: Any = None) -> Dict[str, Any]:
        """复制为新版本草稿（version+1，状态 draft）。"""
        existing = self.get(template_id)
        next_version = int(existing['version']) + 1
        # code 在租户内唯一，升版副本需带版本后缀以保留同一业务编码的版本链
        base_code = re.sub(r'-v\d+$', '', str(existing['code']))
        record = {
            'code': '%s-v%d' % (base_code, next_version),
            'name': existing['name'],
            'object_type': existing['object_type'],
            'category_id': existing.get('category_id'),
            'version': next_version,
            'status': 'draft',
            'effective_from': existing.get('effective_from'),
            'effective_to': existing.get('effective_to'),
            'scoring_policy': _dumps(existing.get('scoring_policy')),
            'grade_scheme_id': existing.get('grade_scheme_id'),
            'owner_employee_id': existing.get('owner_employee_id'),
            'description': existing.get('description'),
            'created_at': _now(),
            'created_by': actor,
        }
        template_id_new = self.ds.insert(TABLE, record)
        for index, indicator in enumerate(existing.get('indicators') or []):
            self._insert_indicator(template_id_new, indicator, index, actor)
        return self.get(template_id_new)

    def publish(self, template_id: Any, actor: Any = None) -> Dict[str, Any]:
        template = self.get(template_id)
        if template.get('status') != 'draft':
            raise EvaluationTemplateError(
                ERROR_NOT_EDITABLE,
                '只有草稿模板可发布（当前 %s）' % template.get('status'),
                'status')
        self._validate_indicators(template.get('indicators') or [],
                                  template.get('scoring_policy') or {})
        current = self.find_active(template['object_type'],
                                   template.get('category_id'))
        if current and int(current['id']) != int(template['id']):
            raise EvaluationTemplateError(
                ERROR_ACTIVE_EXISTS,
                '同一对象类型/品类已有生效模板 %s（版本 %s）'
                % (current.get('code'), current.get('version')),
                'category_id')
        apply_state(self.ds, OBJECT, TABLE, 'publish', template_id,
                    status_column='status', updated_at_column=None,
                    extra_fields={'updated_by': actor},
                    error_factory=_transition_error)
        return self.get(template_id)

    def retire(self, template_id: Any, actor: Any = None) -> Dict[str, Any]:
        template = self.get(template_id)
        if template.get('status') != 'active':
            raise EvaluationTemplateError(
                ERROR_NOT_EDITABLE,
                '只有生效模板可退役（当前 %s）' % template.get('status'),
                'status')
        apply_state(self.ds, OBJECT, TABLE, 'retire', template_id,
                    status_column='status', updated_at_column=None,
                    extra_fields={'updated_by': actor},
                    error_factory=_transition_error)
        return self.get(template_id)

    # ------------------------------------------------------------------ 内部
    def _replace_indicators(self, template_id: Any,
                            indicators: List[Dict[str, Any]],
                            actor: Any) -> None:
        existing = {
            row['id']: row
            for row in self.list_indicators(template_id)
        }
        keep_ids = set()
        for index, indicator in enumerate(indicators):
            indicator_id = _as_int(indicator.get('id'))
            if indicator_id and indicator_id in existing:
                keep_ids.add(indicator_id)
                self.ds.update(INDICATOR_TABLE, indicator_id,
                               self._indicator_fields(template_id, indicator,
                                                      index, actor, update=True))
            else:
                keep_ids.add(self._insert_indicator(template_id, indicator,
                                                    index, actor))
        removed = [indicator_id for indicator_id in existing
                   if indicator_id not in keep_ids]
        if removed:
            raise EvaluationTemplateError(
                ERROR_INVALID_FIELD,
                '不支持删除已有指标（%s），请新建草稿版本' % removed,
                'indicators')

    def _insert_indicator(self, template_id: Any,
                          indicator: Dict[str, Any], index: int,
                          actor: Any) -> Any:
        fields = self._indicator_fields(template_id, indicator, index, actor)
        fields['created_at'] = _now()
        fields['created_by'] = actor
        return self.ds.insert(INDICATOR_TABLE, fields)

    def _indicator_fields(self, template_id: Any,
                          indicator: Dict[str, Any], index: int,
                          actor: Any, update: bool = False) -> Dict[str, Any]:
        metric_type = str(indicator.get('metric_type') or 'quantitative')
        fields = {
            'template_id': template_id,
            'code': str(indicator.get('code') or '').strip(),
            'name': str(indicator.get('name') or '').strip(),
            'dimension': str(indicator.get('dimension') or '').strip(),
            'weight': _num(indicator.get('weight')) or 0.0,
            'direction': str(indicator.get('direction') or 'higher_better'),
            'metric_type': metric_type,
            'provider_code': indicator.get('provider_code'),
            'source_params': _dumps(indicator.get('source_params')),
            'score_min': _num(indicator.get('score_min')),
            'score_target': _num(indicator.get('score_target')),
            'score_max': _num(indicator.get('score_max')),
            'missing_policy': str(indicator.get('missing_policy')
                                  or 'exclude_renormalize'),
            'veto_scope': str(indicator.get('veto_scope') or 'none'),
            'veto_threshold': _num(indicator.get('veto_threshold')),
            'sort_order': _as_int(indicator.get('sort_order'), index) or index,
            'updated_by': actor,
        }
        if not update:
            fields.pop('updated_by', None)
        return fields

    def _validate_indicators(self, indicators: List[Dict[str, Any]],
                             policy: Dict[str, Any]) -> None:
        if not indicators:
            raise EvaluationTemplateError(
                ERROR_NO_INDICATOR, '模板至少需要一个指标', 'indicators')
        seen = set()
        weight_sum = 0.0
        for indicator in indicators:
            code = str(indicator.get('code') or '').strip()
            if not code:
                raise EvaluationTemplateError(
                    ERROR_INVALID_FIELD, '指标 code 必填', 'indicators.code')
            if code in seen:
                raise EvaluationTemplateError(
                    ERROR_INVALID_FIELD, '指标编码重复: %s' % code,
                    'indicators.code')
            seen.add(code)
            if not str(indicator.get('dimension') or '').strip():
                raise EvaluationTemplateError(
                    ERROR_INVALID_FIELD, '指标 %s 缺少 dimension' % code,
                    'indicators.dimension')
            if str(indicator.get('direction') or 'higher_better') \
                    not in DIRECTIONS:
                raise EvaluationTemplateError(
                    ERROR_INVALID_FIELD, '指标 %s direction 非法' % code,
                    'indicators.direction')
            metric_type = str(indicator.get('metric_type') or 'quantitative')
            if metric_type not in METRIC_TYPES:
                raise EvaluationTemplateError(
                    ERROR_INVALID_FIELD, '指标 %s metric_type 非法' % code,
                    'indicators.metric_type')
            if str(indicator.get('missing_policy') or 'exclude_renormalize') \
                    not in MISSING_POLICIES:
                raise EvaluationTemplateError(
                    ERROR_INVALID_FIELD, '指标 %s missing_policy 非法' % code,
                    'indicators.missing_policy')
            if str(indicator.get('veto_scope') or 'none') not in VETO_SCOPES:
                raise EvaluationTemplateError(
                    ERROR_INVALID_FIELD, '指标 %s veto_scope 非法' % code,
                    'indicators.veto_scope')
            if metric_type != 'gate':
                weight_sum += _num(indicator.get('weight')) or 0.0

        scale = str((policy or {}).get('weight_scale') or 'percent').lower()
        expected = 1.0 if scale in ('fraction', 'ratio', 'decimal') else 100.0
        if weight_sum <= 0:
            raise EvaluationTemplateError(
                ERROR_WEIGHT_INVALID, '非门槛指标权重合计必须大于 0',
                'indicators.weight')
        if abs(weight_sum - expected) > 0.01:
            raise EvaluationTemplateError(
                ERROR_WEIGHT_INVALID,
                '非门槛指标权重合计应为 %s（当前 %s）' % (expected, weight_sum),
                'indicators.weight')


def _transition_error(exc: TransitionConflict) -> Exception:
    return EvaluationTemplateError(
        ERROR_TRANSITION, '模板状态迁移被拒: %s' % str(exc))