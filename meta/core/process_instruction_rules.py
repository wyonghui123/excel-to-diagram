# -*- coding: utf-8 -*-
"""工艺参数（process_instruction）形态/参数矩阵规则（唯一实现）。

依据：docs/specs/spec-mes-masterdata-followup-2026-12-18.md PE-M5
口径：
  · text ⇒ title/content 必填，参数列必须为空；
  · parameter ⇒ parameter_code/parameter_name/data_type/direction 必填，文本列必须为空；
  · numeric ⇒ target/min/max 可解析十进制，min ≤ target ≤ max，uom_id 仅 numeric 可填；
  · set 必须 target_value；collect 允许为空；
  · resource_id 非空时由调用方提供 resource_lookup 校验 machine/facility/tool。

供 ProcessInstructionService（BO 拦截器）与 guard_registry（元数据守卫）共同调用，
避免两套校验逻辑。
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Callable, Dict, Optional

from meta.core.bo_error import BoDomainError
from meta.core.guard_support import as_decimal_or_raise, is_blank as _blank
from meta.core.coercion import as_text

KIND_TEXT = 'text'
KIND_PARAMETER = 'parameter'
INSTRUCTION_KINDS = (KIND_TEXT, KIND_PARAMETER)

DATA_TYPE_NUMERIC = 'numeric'
DATA_TYPES = ('numeric', 'text', 'boolean', 'date')

DIRECTION_SET = 'set'
DIRECTION_COLLECT = 'collect'
DIRECTIONS = (DIRECTION_SET, DIRECTION_COLLECT)

BINDABLE_RESOURCE_KINDS = ('machine', 'facility', 'tool')

_PARAMETER_FIELDS = (
    'parameter_code', 'parameter_name', 'data_type', 'uom_id',
    'target_value', 'min_value', 'max_value', 'direction',
)
_TEXT_FIELDS = ('title', 'content')


class ProcessInstructionError(BoDomainError):
    """过程指令业务校验错误（拦截器转 ValidationFailedError；守卫转 GuardResult）。"""

    def __init__(self, message: str, field_name: Optional[str] = None,
                 rule: str = '', code: str = '', details: Any = None):
        super().__init__(message, code=code, rule=rule,
                         field_name=field_name, details=details)


def _text(value: Any) -> str:
    return as_text(value, strip=True)


def _decimal(value: Any, field_name: str, rule: str = '') -> Optional[Decimal]:
    if _blank(value):
        return None
    return as_decimal_or_raise(
        value, error_cls=ProcessInstructionError,
        message='%s 必须是数字' % field_name, field_name=field_name,
        rule=rule or 'PI_NUMERIC_INVALID')


def _assert_blank(merged: Dict[str, Any], fields, message: str, rule: str) -> None:
    for field in fields:
        if not _blank(merged.get(field)):
            raise ProcessInstructionError(message, field_name=field, rule=rule)


def validate_process_instruction(
        payload: Dict[str, Any], existing: Optional[Dict[str, Any]] = None,
        resource_lookup: Optional[Callable[[Any], Optional[Dict[str, Any]]]] = None,
        require_operation: bool = True) -> Dict[str, Any]:
    """校验并返回归一化合并值；不落库。"""
    patch = dict(payload or {})
    old = dict(existing or {})
    merged = dict(old)
    merged.update(patch)

    kind = _text(merged.get('instruction_kind') or KIND_TEXT).lower()
    if kind not in INSTRUCTION_KINDS:
        raise ProcessInstructionError(
            '未知的指令形态 %s' % kind,
            field_name='instruction_kind', rule='PI_KIND_INVALID')

    if require_operation and _blank(merged.get('operation_id')):
        raise ProcessInstructionError(
            '过程指令必须归属工序',
            field_name='operation_id', rule='PI_OPERATION_REQUIRED')

    if kind == KIND_TEXT:
        if _blank(merged.get('title')):
            raise ProcessInstructionError(
                '文本指令必须填写标题',
                field_name='title', rule='PI_TEXT_TITLE_REQUIRED')
        if _blank(merged.get('content')):
            raise ProcessInstructionError(
                '文本指令必须填写指令正文',
                field_name='content', rule='PI_TEXT_CONTENT_REQUIRED')
        _assert_blank(merged, _PARAMETER_FIELDS,
                      '文本指令不得填写操作参数列',
                      'PI_TEXT_PARAMETER_NOT_ALLOWED')
    else:
        _assert_blank(merged, _TEXT_FIELDS,
                      '操作参数不得填写文本指令列',
                      'PI_PARAMETER_TEXT_NOT_ALLOWED')
        for field in ('parameter_code', 'parameter_name', 'data_type',
                      'direction'):
            if _blank(merged.get(field)):
                raise ProcessInstructionError(
                    '操作参数必须填写 %s' % field,
                    field_name=field, rule='PI_PARAMETER_FIELD_REQUIRED')

        data_type = _text(merged.get('data_type')).lower()
        if data_type not in DATA_TYPES:
            raise ProcessInstructionError(
                '未知的参数数据类型 %s' % data_type,
                field_name='data_type', rule='PI_DATA_TYPE_INVALID')
        direction = _text(merged.get('direction')).lower()
        if direction not in DIRECTIONS:
            raise ProcessInstructionError(
                '未知的参数方向 %s' % direction,
                field_name='direction', rule='PI_DIRECTION_INVALID')

        if data_type != DATA_TYPE_NUMERIC:
            if not _blank(merged.get('uom_id')):
                raise ProcessInstructionError(
                    '仅数值参数可填写单位',
                    field_name='uom_id', rule='PI_UOM_NOT_ALLOWED')
        else:
            target = _decimal(merged.get('target_value'), 'target_value',
                              'PI_TARGET_INVALID')
            minimum = _decimal(merged.get('min_value'), 'min_value',
                               'PI_MIN_INVALID')
            maximum = _decimal(merged.get('max_value'), 'max_value',
                               'PI_MAX_INVALID')
            if direction == DIRECTION_SET and target is None:
                raise ProcessInstructionError(
                    '下发参数必须填写目标值',
                    field_name='target_value', rule='PI_TARGET_REQUIRED')
            if minimum is not None and maximum is not None and minimum > maximum:
                raise ProcessInstructionError(
                    '参数下限不得大于上限',
                    field_name='min_value', rule='PI_RANGE_INVALID')
            if target is not None:
                if minimum is not None and target < minimum:
                    raise ProcessInstructionError(
                        '参数目标值不得小于下限',
                        field_name='target_value',
                        rule='PI_TARGET_OUT_OF_RANGE')
                if maximum is not None and target > maximum:
                    raise ProcessInstructionError(
                        '参数目标值不得大于上限',
                        field_name='target_value',
                        rule='PI_TARGET_OUT_OF_RANGE')

    resource_id = merged.get('resource_id')
    if not _blank(resource_id) and resource_lookup is not None:
        resource = resource_lookup(resource_id) or {}
        if not resource:
            raise ProcessInstructionError(
                '绑定资源 %s 不存在' % resource_id,
                field_name='resource_id', rule='PI_RESOURCE_NOT_FOUND')
        resource_kind = _text(resource.get('resource_kind')).lower()
        if resource_kind not in BINDABLE_RESOURCE_KINDS:
            raise ProcessInstructionError(
                '绑定资源必须是设备 / 设施 / 工装，当前为 %s'
                % (resource_kind or '未知'),
                field_name='resource_id', rule='PI_RESOURCE_KIND')

    normalized = dict(merged)
    normalized['instruction_kind'] = kind
    normalized['is_required'] = bool(merged.get('is_required'))
    return normalized


__all__ = [
    'ProcessInstructionError', 'validate_process_instruction',
    'KIND_TEXT', 'KIND_PARAMETER', 'INSTRUCTION_KINDS',
    'DATA_TYPE_NUMERIC', 'DATA_TYPES', 'DIRECTION_SET',
    'DIRECTION_COLLECT', 'DIRECTIONS', 'BINDABLE_RESOURCE_KINDS',
]
