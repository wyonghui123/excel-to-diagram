# -*- coding: utf-8 -*-
"""检验项主数据轻量校验（T-Q5c，单一校验真源，供 BO 守卫与 S17 种子复用）。

规则（docs/specs/spec-quality-master-data-2026-12-20.md §10.4 T-Q5c）:
  · numeric：必须指定 uom_id；target_value / lower_limit / upper_limit 须为数值，
    存在即满足 lower_limit ≤ target_value ≤ upper_limit；
  · 非 numeric：不得填写规格上下限；
  · boolean：target_value 仅允许 TRUE_TOKENS/FALSE_TOKENS（与 quality_decision 同口径）；
  · date：target_value 格式 yyyy-mm-dd 且为合法日期；
  · precision：整数且 0..6。
"""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

from meta.services.quality_decision import FALSE_TOKENS, TRUE_TOKENS

DATE_PATTERN = re.compile(r'^\d{4}-\d{2}-\d{2}$')
PRECISION_MIN = 0
PRECISION_MAX = 6


class CharacteristicValidationError(ValueError):
    """字段级校验错误（携带 field 供守卫/API 定位）。"""

    def __init__(self, message: str, field: str):
        super().__init__(message)
        self.message = message
        self.field = field


def _blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ''
    return False


def _decimal(value: Any, field: str) -> Decimal:
    if isinstance(value, bool):
        raise CharacteristicValidationError('规格值必须为数值', field)
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise CharacteristicValidationError('规格值必须为数值', field)
    if not number.is_finite():
        raise CharacteristicValidationError('规格值不允许 NaN/Infinity', field)
    return number


def validate_characteristic(data: Mapping[str, Any]) -> None:
    """校验检验项规格；违规抛 CharacteristicValidationError。"""
    data_type = str(data.get('data_type') or '').strip()
    uom_id = data.get('uom_id')
    target = data.get('target_value')
    lower = data.get('lower_limit')
    upper = data.get('upper_limit')
    precision = data.get('precision')

    has_lower = not _blank(lower)
    has_upper = not _blank(upper)

    if data_type == 'numeric':
        if _blank(uom_id):
            raise CharacteristicValidationError(
                'numeric 检验项必须指定单位(uom_id)', 'uom_id')
        numbers = {}
        for field, raw in (('target_value', target),
                           ('lower_limit', lower),
                           ('upper_limit', upper)):
            if _blank(raw):
                continue
            numbers[field] = _decimal(raw, field)
        low = numbers.get('lower_limit')
        high = numbers.get('upper_limit')
        goal = numbers.get('target_value')
        if low is not None and high is not None and low > high:
            raise CharacteristicValidationError(
                '规格下限不能大于上限', 'lower_limit')
        if low is not None and goal is not None and goal < low:
            raise CharacteristicValidationError(
                '目标值不能小于规格下限', 'target_value')
        if high is not None and goal is not None and goal > high:
            raise CharacteristicValidationError(
                '目标值不能大于规格上限', 'target_value')
    else:
        if has_lower or has_upper:
            raise CharacteristicValidationError(
                '非 numeric 检验项不应填写规格上下限', 'lower_limit')
        if data_type == 'boolean' and not _blank(target):
            token = str(target).strip().lower()
            if token not in TRUE_TOKENS and token not in FALSE_TOKENS:
                raise CharacteristicValidationError(
                    'boolean 检验项目标值仅允许 true/false', 'target_value')
        elif data_type == 'date' and not _blank(target):
            raw = str(target).strip()
            if not DATE_PATTERN.match(raw):
                raise CharacteristicValidationError(
                    'date 检验项目标值格式须为 yyyy-mm-dd', 'target_value')
            try:
                datetime.strptime(raw, '%Y-%m-%d')
            except ValueError:
                raise CharacteristicValidationError(
                    'date 检验项目标值不是合法日期', 'target_value')

    if not _blank(precision):
        if isinstance(precision, bool):
            raise CharacteristicValidationError('precision 必须为 0..6 的整数', 'precision')
        try:
            places = int(precision)
        except (TypeError, ValueError):
            raise CharacteristicValidationError('precision 必须为 0..6 的整数', 'precision')
        if str(precision).strip() != str(places):
            raise CharacteristicValidationError('precision 必须为 0..6 的整数', 'precision')
        if places < PRECISION_MIN or places > PRECISION_MAX:
            raise CharacteristicValidationError('precision 取值范围 0..6', 'precision')
