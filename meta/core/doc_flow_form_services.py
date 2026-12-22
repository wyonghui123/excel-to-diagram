# -*- coding: utf-8 -*-
"""[L25 S7-05] 有序表单服务注册表（spec §4.9.4）。

仅平台内置代码服务（租户包/规则只携带服务 code + params，不携带脚本）:
  · set_value      字段赋值（常量/字面量）
  · set_expr       安全表达式计算（来源/当前目标字段，复用 safe_evaluate）
  · round_decimal  数值字段按位数四舍五入（仅舍入，不做尾差调差/单位换算）

执行顺序（引擎唯一管线，事务内）：check_hook → 声明式映射 → form_services
（按声明顺序）→ map_hook → 目标创建/写边 → create_hook。任一步失败整单回滚。
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Tuple

from meta.core.safe_expr_evaluator import safe_evaluate, validate_expression

ERROR_FORM_UNKNOWN = 'DOC_FLOW_FORM_SERVICE_UNKNOWN'
ERROR_FORM_PARAMS = 'DOC_FLOW_FORM_SERVICE_PARAMS'
ERROR_FORM_FIELD = 'DOC_FLOW_FORM_SERVICE_FIELD'
ERROR_FORM_ERROR = 'DOC_FLOW_FORM_SERVICE_ERROR'


class FormServiceError(ValueError):
    """表单服务运行期/校验期错误（稳定 code + details）。"""

    def __init__(self, code: str, message: str, *,
                 details: Optional[Mapping[str, Any]] = None):
        self.code = code
        self.message = message
        self.details = dict(details or {})
        super().__init__('[%s] %s' % (code, message))


#: 内置服务注册表（首批最小集 Q8：不含尾差/单位换算）
FORM_SERVICES: Dict[str, Dict[str, Any]] = {
    'set_value': {
        'code': 'set_value',
        'purpose': '目标字段赋常量值',
        'params_schema': {
            'field': {'type': 'string', 'required': True},
            'value': {'type': 'any', 'required': False},
        },
        'allowed_fields': None,  # None = 目标 BO 可写字段；运行期按元数据复验
        'order_constraints': {'max_per_rule': 50, 'must_after_same_field': ()},
    },
    'set_expr': {
        'code': 'set_expr',
        'purpose': '安全表达式计算并写入目标字段',
        'params_schema': {
            'field': {'type': 'string', 'required': True},
            'expr': {'type': 'string', 'required': True},
        },
        'allowed_fields': None,
        'order_constraints': {'max_per_rule': 50, 'must_after_same_field': ()},
    },
    'round_decimal': {
        'code': 'round_decimal',
        'purpose': '数值字段按位数舍入（只舍入，不调尾差）',
        'params_schema': {
            'field': {'type': 'string', 'required': True},
            'digits': {'type': 'int', 'required': True},
        },
        'allowed_fields': None,
        'order_constraints': {
            'max_per_rule': 50,
            'must_after_same_field': ('set_value', 'set_expr'),
        },
    },
}


def registered_form_services() -> Tuple[str, ...]:
    return tuple(FORM_SERVICES)


def get_form_service(code: Any) -> Optional[Dict[str, Any]]:
    return FORM_SERVICES.get(str(code or '').strip())


def format_form_service_error(exc: FormServiceError) -> Dict[str, Any]:
    return {'code': exc.code, 'message': exc.message}


def _issue(rule: Mapping[str, Any], path: str, code: str, message: str,
           fix_hint: str = '') -> Dict[str, Any]:
    return {
        'rule_id': str(rule.get('rule_id') or ''),
        'field': 'form_services',
        'path': path,
        'code': code,
        'message': message,
        'severity': 'error',
        'fix_hint': fix_hint or '请修正 form_services 声明后重试',
    }


def _target_names(target_fields: Optional[Mapping[str, Any]]) -> set:
    names = set()
    for field_id, raw in (target_fields or {}).items():
        names.add(str(field_id))
        if isinstance(raw, Mapping) and raw.get('db_column'):
            names.add(str(raw['db_column']))
    return names


def _validate_params(spec: Mapping[str, Any], params: Any) -> Optional[str]:
    if params is None:
        params = {}
    if not isinstance(params, Mapping):
        return 'params 必须为对象'
    schema = spec.get('params_schema') or {}
    for key, meta in schema.items():
        if meta.get('required') and key not in params:
            return '缺少必填参数 %s' % key
    for key in params:
        if key not in schema:
            return '未知参数 %s' % key
    for key, meta in schema.items():
        if key not in params:
            continue
        value = params.get(key)
        expected = meta.get('type')
        if expected == 'string' and not isinstance(value, str):
            return '参数 %s 必须为字符串' % key
        if expected == 'int':
            if isinstance(value, bool) or not isinstance(value, int):
                return '参数 %s 必须为整数' % key
            if key == 'digits' and not 0 <= value <= 6:
                return '参数 digits 必须在 0..6'
    return None


def validate_form_services(rule: Mapping[str, Any], *,
                           target_fields: Optional[Mapping[str, Any]] = None
                           ) -> List[Dict[str, Any]]:
    """发布期静态校验（未知服务/非法参数/越权字段/顺序冲突/静态表达式）。"""
    issues: List[Dict[str, Any]] = []
    raw = rule.get('form_services')
    if raw in (None, ''):
        return issues
    if isinstance(raw, str):
        import json
        try:
            raw = json.loads(raw)
        except Exception:  # noqa: BLE001
            return [_issue(rule, 'form_services', ERROR_FORM_PARAMS,
                           'form_services 必须为 JSON 数组')]
    if not isinstance(raw, (list, tuple)):
        return [_issue(rule, 'form_services', ERROR_FORM_PARAMS,
                       'form_services 必须为数组')]
    names = _target_names(target_fields)
    counts: Dict[str, int] = {}
    entries: List[Tuple[int, str, Dict[str, Any]]] = []
    for index, entry in enumerate(raw):
        path = 'form_services[%d]' % index
        if not isinstance(entry, Mapping):
            issues.append(_issue(rule, path, ERROR_FORM_PARAMS,
                                 'form_services 项必须为对象'))
            continue
        code = str(entry.get('service') or '').strip()
        spec = get_form_service(code)
        if spec is None:
            issues.append(_issue(
                rule, path + '.service', ERROR_FORM_UNKNOWN,
                '未知表单服务 %r（已注册: %r）'
                % (code, registered_form_services()),
                fix_hint='改用已注册内置服务 code'))
            continue
        if entry.get('enabled') is False:
            entries.append((index, code, dict(entry)))
            continue
        params = entry.get('params')
        err = _validate_params(spec, params)
        if err:
            issues.append(_issue(rule, path + '.params', ERROR_FORM_PARAMS,
                                 '%s: %s' % (code, err)))
            continue
        params = dict(params or {})
        counts[code] = counts.get(code, 0) + 1
        limit = (spec.get('order_constraints') or {}).get('max_per_rule')
        if limit is not None and counts[code] > int(limit):
            issues.append(_issue(
                rule, path, ERROR_FORM_PARAMS,
                '表单服务 %s 超过单规则最大次数 %d' % (code, limit)))
        field_name = str(params.get('field') or '').strip()
        if field_name and names and field_name not in names:
            issues.append(_issue(
                rule, path + '.params.field', ERROR_FORM_FIELD,
                '%s 目标字段 %r 不在目标 BO 元数据' % (code, field_name),
                fix_hint='改用目标 BO 已声明字段'))
        for raw_field, raw_meta in (target_fields or {}).items():
            if str(raw_field) != field_name:
                continue
            if isinstance(raw_meta, Mapping) and (
                    raw_meta.get('computed')
                    or (raw_meta.get('ui') or {}).get('readonly')):
                issues.append(_issue(
                    rule, path + '.params.field', ERROR_FORM_FIELD,
                    '%s 不允许写只读/计算字段 %r' % (code, field_name)))
        if code == 'set_expr':
            invalid = validate_expression(str(params.get('expr') or ''))
            if invalid:
                issues.append(_issue(
                    rule, path + '.params.expr', ERROR_FORM_PARAMS,
                    'set_expr 表达式非法: %s' % invalid,
                    fix_hint='使用安全表达式语法并引用已声明字段'))
        entries.append((index, code, {'field': field_name, **params}))

    # 顺序约束：round_decimal 若与同字段 set_value/set_expr 同时出现必须在其后
    for index, code, entry in entries:
        spec = get_form_service(code) or {}
        must_after = (spec.get('order_constraints') or {}).get(
            'must_after_same_field') or ()
        if not must_after:
            continue
        field_name = str(entry.get('field') or '').strip()
        for later in entries:
            if later[0] <= index or later[1] not in must_after:
                continue
            later_field = str((later[2].get('params') or {}).get('field')
                              or later[2].get('field') or '').strip()
            if field_name and later_field == field_name:
                issues.append(_issue(
                    rule, 'form_services[%d]' % index, ERROR_FORM_PARAMS,
                    '%s(field=%s) 必须在 %s 之后执行（当前顺序其后存在同字段 %s）'
                    % (code, field_name, '/'.join(must_after), later[1]),
                    fix_hint='调整 form_services 顺序：先 set_value/set_expr 再 round_decimal'))
    return issues


def _field_map(target_obj: Any) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """返回 (field_id -> field_obj, db_column -> field_id)。"""
    by_id: Dict[str, Any] = {}
    col_to_id: Dict[str, str] = {}
    for field_obj in target_obj.get_persistent_fields():
        by_id[field_obj.id] = field_obj
        col_to_id[field_obj.db_column] = field_obj.id
    return by_id, col_to_id


def _validate_write(target_obj: Any, field_name: str, value: Any, *,
                    code: str) -> Any:
    from meta.core.doc_flow_runtime_hooks import (
        DocFlowHookError, validate_hook_fields,
    )
    try:
        db_values = validate_hook_fields(
            target_obj, {field_name: value}, stage='form', hook_id=code)
    except DocFlowHookError as exc:
        raise FormServiceError(ERROR_FORM_FIELD, exc.message,
                               details=dict(exc.details)) from exc
    if not db_values:
        raise FormServiceError(
            ERROR_FORM_FIELD,
            '表单服务 %s 目标字段 %r 不存在或不可写' % (code, field_name))
    return next(iter(db_values.items()))


def _build_expr_context(source_vals: Mapping[str, Any],
                        target_vals: Mapping[str, Any],
                        *, user: str = '', now: str = '') -> Dict[str, Any]:
    from meta.core.condition_evaluator import _FieldAccessor
    return {
        'source': _FieldAccessor(dict(source_vals or {})),
        'target': _FieldAccessor(dict(target_vals or {})),
        'head': _FieldAccessor({}),
        'now': now or '',
        'user': user or '',
    }


def run_form_services(rule: Mapping[str, Any], row_data: Dict[str, Any],
                      *, target_obj: Any,
                      source_vals: Optional[Mapping[str, Any]] = None,
                      user: str = '', now: str = ''
                      ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """按声明顺序执行 form_services；返回 (更新后的 row_data, 步骤追踪)。"""
    raw = rule.get('form_services')
    if not raw:
        return row_data, []
    if isinstance(raw, str):
        import json
        raw = json.loads(raw)
    by_id, col_to_id = _field_map(target_obj)
    current: Dict[str, Any] = {
        col_to_id[col]: value
        for col, value in row_data.items() if col in col_to_id
    }
    trace: List[Dict[str, Any]] = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, Mapping):
            raise FormServiceError(ERROR_FORM_PARAMS,
                                   'form_services[%d] 必须为对象' % index)
        if entry.get('enabled') is False:
            trace.append({'index': index, 'service': entry.get('service'),
                          'skipped': True, 'enabled': False})
            continue
        code = str(entry.get('service') or '').strip()
        spec = get_form_service(code)
        if spec is None:
            raise FormServiceError(
                ERROR_FORM_UNKNOWN,
                '未知表单服务 %r' % code, details={'index': index})
        params = entry.get('params')
        err = _validate_params(spec, params)
        if err:
            raise FormServiceError(
                ERROR_FORM_PARAMS, '%s: %s' % (code, err),
                details={'index': index, 'service': code})
        params = dict(params or {})
        field_name = str(params.get('field') or '').strip()
        field_obj = by_id.get(field_name)
        if field_obj is None:
            raise FormServiceError(
                ERROR_FORM_FIELD,
                '%s 目标字段 %r 不存在或不可写' % (code, field_name),
                details={'index': index, 'service': code,
                         'field': field_name})
        before = current.get(field_name)
        if code == 'set_value':
            new_value = params.get('value')
        elif code == 'set_expr':
            expression = str(params.get('expr') or '')
            invalid = validate_expression(expression)
            if invalid:
                raise FormServiceError(
                    ERROR_FORM_PARAMS,
                    'set_expr 表达式非法: %s' % invalid,
                    details={'index': index, 'service': code})
            ctx = _build_expr_context(source_vals or {}, current,
                                      user=user, now=now)
            try:
                new_value = safe_evaluate(expression, ctx)
            except Exception as exc:  # noqa: BLE001 - 失败整单回滚
                raise FormServiceError(
                    ERROR_FORM_ERROR,
                    'set_expr(%s) 求值失败: %s' % (field_name, exc),
                    details={'index': index, 'service': code,
                             'field': field_name}) from exc
        else:  # round_decimal
            digits = params.get('digits')
            family = str(getattr(getattr(field_obj, 'field_type', None),
                                 'value', getattr(field_obj, 'field_type', ''))
                         or '').lower()
            if family not in ('integer', 'int', 'float', 'number',
                              'decimal', 'money', 'double'):
                raise FormServiceError(
                    ERROR_FORM_FIELD,
                    'round_decimal 目标字段 %r 非数值类型' % field_name,
                    details={'index': index, 'service': code,
                             'field': field_name})
            if before in (None, ''):
                new_value = before
            else:
                try:
                    new_value = round(float(before), int(digits))
                except (TypeError, ValueError) as exc:
                    raise FormServiceError(
                        ERROR_FORM_ERROR,
                        'round_decimal 值非法 %r' % (before,),
                        details={'index': index, 'service': code,
                                 'field': field_name}) from exc
        col, validated = _validate_write(
            target_obj, field_name, new_value, code=code)
        current[field_name] = validated
        row_data[col] = validated
        trace.append({
            'index': index,
            'service': code,
            'field': field_name,
            'before': before,
            'after': validated,
            'changed': before != validated,
        })
    return row_data, trace
