# -*- coding: utf-8 -*-
"""绩效评估分类策略（spec §8）。

三种策略不硬套一张表：
  - ``score_band``：按总分分档（A/B/C…）；
  - ``cumulative_share``：按指标值降序累计占比分档（ABC 类）；
  - ``matrix``：按两个事实值（如 Kraljic 的供应风险 / 支出影响）落象限。

方案（``classification_schemes``）只存策略与规则 JSON，结果写入
``evaluation_results.classification``，不落业务主表。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.state_action import apply_state
from meta.core.transition_service import TransitionConflict

TABLE = 'classification_schemes'
OBJECT = 'classification_scheme'

STRATEGIES = ('score_band', 'cumulative_share', 'matrix')

ERROR_NOT_FOUND = 'CLASSIFICATION_SCHEME_NOT_FOUND'
ERROR_CODE_DUPLICATE = 'CLASSIFICATION_SCHEME_CODE_DUPLICATE'
ERROR_INVALID_FIELD = 'CLASSIFICATION_SCHEME_INVALID_FIELD'
ERROR_INACTIVE = 'CLASSIFICATION_SCHEME_INACTIVE'
ERROR_TRANSITION = 'CLASSIFICATION_SCHEME_TRANSITION_INVALID'


class EvaluationClassificationError(ValueError):
    """分类方案错误（携带稳定错误码）。"""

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


def _num(value: Any) -> Optional[float]:
    if value in (None, ''):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _band_match(bands: Iterable[Dict[str, Any]], score: float) -> Optional[Dict[str, Any]]:
    ordered = sorted(bands, key=lambda item: _num(item.get('min')) or 0.0)
    for index, band in enumerate(ordered):
        low = _num(band.get('min'))
        high = _num(band.get('max'))
        last = index == len(ordered) - 1
        if low is not None and score < low:
            continue
        if high is not None and (score > high or (score == high and not last)):
            continue
        return band
    return None


class EvaluationClassificationService:
    """分类方案的存取与分类计算。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读取
    def get(self, scheme_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, code, name, object_type, strategy, rules, version, '
            'status, description FROM %s WHERE id = ?' % TABLE, [scheme_id])
        if not rows:
            raise EvaluationClassificationError(
                ERROR_NOT_FOUND, '分类方案 id=%s 不存在' % scheme_id, 'id')
        row = dict(rows[0])
        row['rules'] = _loads(row.get('rules'), {})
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
            'SELECT id, code, name, object_type, strategy, rules, version, '
            'status FROM %s%s ORDER BY id' % (TABLE, where), params)
        result = []
        for row in rows:
            item = dict(row)
            item['rules'] = _loads(item.get('rules'), {})
            result.append(item)
        return result

    # ------------------------------------------------------------------ 写入
    def create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(payload or {})
        code = str(data.get('code') or '').strip()
        name = str(data.get('name') or '').strip()
        object_type = str(data.get('object_type') or '').strip()
        strategy = str(data.get('strategy') or '').strip()
        if not code:
            raise EvaluationClassificationError(
                ERROR_INVALID_FIELD, 'code 必填', 'code')
        if not name:
            raise EvaluationClassificationError(
                ERROR_INVALID_FIELD, 'name 必填', 'name')
        if object_type not in ('supplier', 'customer', 'item'):
            raise EvaluationClassificationError(
                ERROR_INVALID_FIELD, 'object_type 非法: %s' % object_type,
                'object_type')
        if strategy not in STRATEGIES:
            raise EvaluationClassificationError(
                ERROR_INVALID_FIELD, 'strategy 非法: %s' % strategy, 'strategy')
        if self.ds.query('SELECT id FROM %s WHERE code = ?' % TABLE, [code]):
            raise EvaluationClassificationError(
                ERROR_CODE_DUPLICATE, '分类方案编码 %s 已存在' % code, 'code')

        rules = data.get('rules')
        self._validate_rules(strategy, rules)
        record = {
            'code': code,
            'name': name,
            'object_type': object_type,
            'strategy': strategy,
            'rules': _dumps(rules),
            'version': int(data.get('version') or 1),
            'status': 'draft',
            'description': data.get('description'),
            'created_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'created_by': data.get('actor'),
        }
        new_id = self.ds.insert(TABLE, record)
        return self.get(new_id)

    def activate(self, scheme_id: Any, actor: Any = None) -> Dict[str, Any]:
        scheme = self.get(scheme_id)
        if scheme.get('status') == 'active':
            return scheme
        try:
            apply_state(self.ds, OBJECT, TABLE, 'publish', scheme_id,
                        status_column='status', updated_at_column=None,
                        extra_fields={'updated_by': actor},
                        error_factory=_transition_error)
        except TransitionConflict:
            raise
        return self.get(scheme_id)

    def retire(self, scheme_id: Any, actor: Any = None) -> Dict[str, Any]:
        self.get(scheme_id)
        apply_state(self.ds, OBJECT, TABLE, 'retire', scheme_id,
                    status_column='status', updated_at_column=None,
                    extra_fields={'updated_by': actor},
                    error_factory=_transition_error)
        return self.get(scheme_id)

    # ------------------------------------------------------------------ 计算
    def classify(self, scheme: Dict[str, Any], score: float,
                 facts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """按方案把分数/事实映射为 ``{grade, label, ...}``。"""
        if isinstance(scheme, (int, str)):
            scheme = self.get(scheme)
        strategy = scheme.get('strategy')
        rules = _loads(scheme.get('rules'), {})
        facts = dict(facts or {})
        score_value = _num(score) or 0.0

        if strategy == 'score_band':
            bands = rules.get('bands') if isinstance(rules, dict) else rules
            matched = _band_match(bands or [], score_value)
            if not matched:
                raise EvaluationClassificationError(
                    ERROR_INVALID_FIELD, '总分 %s 未命中任何分档' % score_value,
                    'rules')
            return self._result(scheme, strategy,
                                matched.get('grade'),
                                matched.get('label'), score_value)

        if strategy == 'cumulative_share':
            share = self._share(rules, facts)
            thresholds = rules.get('thresholds') or []
            for band in thresholds:
                limit = _num(band.get('share'))
                if limit is not None and share <= limit:
                    return self._result(scheme, strategy,
                                        band.get('grade'), band.get('label'),
                                        score_value, share=share)
            last = thresholds[-1] if thresholds else {}
            return self._result(scheme, strategy, last.get('grade'),
                                last.get('label'), score_value, share=share)

        if strategy == 'matrix':
            quadrants = rules.get('quadrants') or []
            x = _num(facts.get('x'))
            y = _num(facts.get('y'))
            matched = self._match_quadrant(quadrants, x, y)
            if not matched:
                raise EvaluationClassificationError(
                    ERROR_INVALID_FIELD,
                    '事实值未命中任何象限（x=%s, y=%s）' % (x, y), 'rules')
            return self._result(scheme, strategy,
                                matched.get('grade'), matched.get('label'),
                                score_value, x=x, y=y)

        raise EvaluationClassificationError(
            ERROR_INVALID_FIELD, '未知分类策略: %s' % strategy, 'strategy')

    def _result(self, scheme: Dict[str, Any], strategy: str,
                grade: Any, label: Any, score: float,
                **extra) -> Dict[str, Any]:
        result = {
            'scheme_id': scheme.get('id'),
            'scheme_code': scheme.get('code'),
            'strategy': strategy,
            'grade': grade,
            'label': label,
            'score': score,
            'as_of': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        }
        result.update({key: value for key, value in extra.items()
                       if value is not None})
        return result

    def _share(self, rules: Dict[str, Any],
               facts: Dict[str, Any]) -> float:
        share = _num(facts.get('share'))
        if share is not None:
            return share
        items = facts.get('items') or []
        key = facts.get('subject_key')
        if not items:
            raise EvaluationClassificationError(
                ERROR_INVALID_FIELD,
                'cumulative_share 需要 facts.share 或 facts.items', 'rules')
        ranked = sorted(items, key=lambda row: _num(row.get('value')) or 0.0,
                        reverse=True)
        total = sum(max(0.0, _num(row.get('value')) or 0.0) for row in ranked)
        if total <= 0:
            return 1.0
        cumulative = 0.0
        for row in ranked:
            cumulative += max(0.0, _num(row.get('value')) or 0.0)
            if key is not None and row.get('key') == key:
                return cumulative / total
        return 1.0

    def _match_quadrant(self, quadrants: Iterable[Dict[str, Any]],
                        x: Optional[float],
                        y: Optional[float]) -> Optional[Dict[str, Any]]:
        for quadrant in quadrants:
            x_min = _num(quadrant.get('x_min'))
            x_max = _num(quadrant.get('x_max'))
            y_min = _num(quadrant.get('y_min'))
            y_max = _num(quadrant.get('y_max'))
            if x is not None and x_min is not None and x < x_min:
                continue
            if x is not None and x_max is not None and x > x_max:
                continue
            if y is not None and y_min is not None and y < y_min:
                continue
            if y is not None and y_max is not None and y > y_max:
                continue
            return quadrant
        return None

    def _validate_rules(self, strategy: str, rules: Any) -> None:
        if rules in (None, '', {}, []):
            raise EvaluationClassificationError(
                ERROR_INVALID_FIELD, 'rules 必填', 'rules')
        if strategy == 'score_band':
            bands = rules.get('bands') if isinstance(rules, dict) else rules
            if not isinstance(bands, list) or not bands:
                raise EvaluationClassificationError(
                    ERROR_INVALID_FIELD,
                    'score_band 需要非空 bands 列表', 'rules')
        elif strategy == 'cumulative_share':
            if not isinstance(rules, dict) or not rules.get('thresholds'):
                raise EvaluationClassificationError(
                    ERROR_INVALID_FIELD,
                    'cumulative_share 需要 thresholds 列表', 'rules')
        elif strategy == 'matrix':
            if not isinstance(rules, dict) or not rules.get('quadrants'):
                raise EvaluationClassificationError(
                    ERROR_INVALID_FIELD, 'matrix 需要 quadrants 列表', 'rules')


def _transition_error(exc: TransitionConflict) -> Exception:
    return EvaluationClassificationError(
        ERROR_TRANSITION,
        '分类方案状态迁移被拒: %s' % str(exc))