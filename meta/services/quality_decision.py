# -*- coding: utf-8 -*-
"""质量判定纯函数（无 IO、无事务）。

依据: docs/specs/spec-quality-inspection-p0-2026-11-21.md §17.15.11 / §17.15.14

职责:
  · 结果归一化与单项判定（numeric 由规格计算，text/boolean/date 需人工判定）
  · 多行汇总（任一 fail → fail）
  · 判定 ↔ 处置矩阵校验
  · 完成前完整性校验（必填 / 理由 / 不变量）

约定:
  · 本模块只做纯计算，抛 QualityError 供 API / 服务映射 HTTP。
  · 数量与精度一律用 Decimal，避免浮点误差（D2：6 位小数）。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Iterable, Mapping, Optional, Sequence

from meta.core.guard_support import REQUIRE_VALUE, as_decimal_or_raise
from meta.core.rounding import round_by_mode

DATA_TYPES = ('numeric', 'text', 'boolean', 'date')
RESULTS = ('pass', 'fail')
DISPOSITIONS = ('accept', 'use_as_is', 'rework', 'scrap', 'return', 'pending_mrb')
#: fail 后允许的处置（不含 accept）
FAIL_DISPOSITIONS = ('use_as_is', 'rework', 'scrap', 'return', 'pending_mrb')
#: 这些处置会让物料保持/变为 blocked
BLOCKING_DISPOSITIONS = ('rework', 'scrap', 'return', 'pending_mrb')
#: 这些处置让物料可用
RELEASING_DISPOSITIONS = ('accept', 'use_as_is')

TRUE_TOKENS = ('true', '1', 'yes', 'y', '是')
FALSE_TOKENS = ('false', '0', 'no', 'n', '否')


class QualityError(Exception):
    """质量域业务拒绝（错误码 + 字段 + HTTP 状态）。"""

    HTTP_STATUS = {
        'QUALITY_HOLD': 409,
        'QUALITY_OVERRIDE_FORBIDDEN': 403,
        'QUALITY_OVERRIDE_REASON_REQUIRED': 400,
        'QUALITY_SAMPLING_NOT_SUPPORTED': 400,
        'QUALITY_SAMPLING_INVALID': 400,
        'QUALITY_SAMPLING_NOT_ALLOWED_FOR_TYPE': 400,
        'QUALITY_SAMPLING_PLAN_NOT_FOUND': 422,
        'QUALITY_SAMPLING_PLAN_AMBIGUOUS': 409,
        'QUALITY_SUPPLIER_NOT_QUALIFIED': 400,
        'QUALITY_SUPPLIER_QUALIFICATION_EXPIRED': 400,
        'QUALITY_SUPPLIER_MAPPING_MISSING': 400,
        'QUALITY_SUPPLIER_QUALIFICATION_BLOCKED': 409,
        'QUALITY_SUPPLIER_QUALIFICATION_OVERRIDE_FORBIDDEN': 403,
        'QUALITY_SUPPLIER_QUALIFICATION_OVERRIDE_REASON_REQUIRED': 400,
        # P2-4a 校准主数据校验
        'EQUIPMENT_CALIBRATION_SPEC_SCOPE_INVALID': 400,
        'EQUIPMENT_CALIBRATION_SPEC_INVALID': 400,
        'EQUIPMENT_CALIBRATION_SPEC_CONFLICT': 409,
        'EQUIPMENT_CALIBRATION_DATES_INVALID': 400,
        'EQUIPMENT_CALIBRATION_DUPLICATE': 409,
        'EQUIPMENT_CALIBRATION_SPEC_MISMATCH': 400,
        'EQUIPMENT_CALIBRATION_EQUIPMENT_NOT_FOUND': 400,
        # P2-4b 校准门禁（400 校验 / 阻断路径可显式传 409）
        'QUALITY_EQUIPMENT_CALIBRATION_REQUIRED': 400,
        'QUALITY_EQUIPMENT_CALIBRATION_EXPIRED': 400,
        'QUALITY_EQUIPMENT_CALIBRATION_FAILED': 400,
        'QUALITY_EQUIPMENT_CALIBRATION_SPEC_MISSING': 400,
        'QUALITY_SOURCE_NOT_POSTED': 409,
        'NO_INSPECTION_PLAN': 409,
        'QUALITY_RESULT_INVALID': 400,
        'QUALITY_LINE_INCOMPLETE': 400,
        'QUALITY_DISPOSITION_INVALID': 400,
        'QUALITY_STATE_INVALID': 409,
        'QUALITY_NOT_FOUND': 404,
        'QUALITY_SERVICE_ITEM': 400,
        'QUALITY_NO_INVENTORY_ANCHOR': 400,
        'QUALITY_DUPLICATE_ACTIVE': 409,
        'QUALITY_PLAN_SCOPE_CONFLICT': 409,
        'QUALITY_PLAN_SCOPE_INVALID': 400,
        'QUALITY_PLAN_INVALID': 400,
        'QUALITY_PLAN_IMMUTABLE': 409,
        # §5.5：来源检验已开始/已有结果时，禁止收货冲销
        'INSPECTION_IN_PROGRESS': 409,
    }

    def __init__(self, code: str, message: str = '', field: Optional[str] = None,
                 details: Optional[Mapping] = None, status: Optional[int] = None,
                 *, rule: str = ''):
        self.code = code
        self.field = field
        self.rule = rule
        self.details = dict(details or {})
        self.status = status or self.HTTP_STATUS.get(code, 400)
        super().__init__('{0}: {1}'.format(code, message) if message else code)


# ────────────────────────────────────────────────────────────────────
# 基础归一化
# ────────────────────────────────────────────────────────────────────

def _quality_error(message: str, *, field_name: Optional[str] = None,
                   rule: str = '', code: str = '',
                   details: Optional[Mapping] = None) -> QualityError:
    """`as_decimal_or_raise` 适配：QualityError 的 code 是首个位置参数。"""
    return QualityError(code or 'QUALITY_RESULT_INVALID', message, field_name,
                        details, rule=rule)


def to_decimal(value, field: str = 'value', places: int = 6) -> Decimal:
    """转 Decimal 并按 places 位四舍五入；非法输入抛 QUALITY_RESULT_INVALID。"""
    if value is None or value == '':
        raise QualityError('QUALITY_RESULT_INVALID', '值不能为空', field)
    number = as_decimal_or_raise(
        value, default=REQUIRE_VALUE, error_cls=_quality_error,
        message='不是合法数值: {0!r}'.format(value),
        code='QUALITY_RESULT_INVALID', field_name=field)
    if not number.is_finite():
        raise QualityError('QUALITY_RESULT_INVALID', '不允许 NaN/Infinity', field)
    return round_by_mode(number, places, 'round')


def decimal_places(text: str) -> int:
    text = str(text).strip()
    if '.' not in text:
        return 0
    return len(text.split('.', 1)[1])


def normalize_result(data_type: str, value) -> str:
    """把录入值归一成落库字符串；非法值抛 QUALITY_RESULT_INVALID。"""
    if data_type not in DATA_TYPES:
        raise QualityError('QUALITY_RESULT_INVALID',
                           '未知数据类型: {0!r}'.format(data_type), 'data_type')
    if value is None:
        raise QualityError('QUALITY_RESULT_INVALID', '结果不能为空', 'result_value')
    text = str(value).strip()
    if not text:
        raise QualityError('QUALITY_RESULT_INVALID', '结果不能为空', 'result_value')
    if data_type == 'numeric':
        to_decimal(text, 'result_value', 6)
        return text
    if data_type == 'boolean':
        lowered = text.lower()
        if lowered in TRUE_TOKENS:
            return 'true'
        if lowered in FALSE_TOKENS:
            return 'false'
        raise QualityError(
            'QUALITY_RESULT_INVALID',
            '布尔值仅接受 true/false/1/0: {0!r}'.format(value), 'result_value')
    if data_type == 'date':
        from datetime import datetime
        try:
            datetime.strptime(text, '%Y-%m-%d')
        except ValueError:
            raise QualityError(
                'QUALITY_RESULT_INVALID',
                '日期必须为 yyyy-mm-dd: {0!r}'.format(value), 'result_value')
        return text
    return text


# ────────────────────────────────────────────────────────────────────
# 单项判定
# ────────────────────────────────────────────────────────────────────

def evaluate_line(data_type: str, result_value, target_value=None,
                  lower_limit=None, upper_limit=None,
                  precision: int = 6) -> Optional[str]:
    """数值型返回 pass/fail；text/boolean/date 返回 None（由人工 result_state 决定）。

    数值规则：缺失端不校验；两端都缺失视为 pass（只做录入校验）。
    """
    if data_type != 'numeric':
        normalize_result(data_type, result_value)
        return None

    text = normalize_result('numeric', result_value)
    if precision is not None and int(precision) >= 0 \
            and decimal_places(text) > int(precision):
        raise QualityError(
            'QUALITY_RESULT_INVALID',
            '小数位超过允许精度 {0}: {1!r}'.format(precision, result_value),
            'result_value')

    value = to_decimal(text, 'result_value', 6)
    lower = to_decimal(lower_limit, 'lower_limit', 6) \
        if lower_limit not in (None, '') else None
    upper = to_decimal(upper_limit, 'upper_limit', 6) \
        if upper_limit not in (None, '') else None
    if lower is not None and upper is not None and lower > upper:
        raise QualityError('QUALITY_RESULT_INVALID',
                           '规格下限大于上限', 'lower_limit')
    if lower is not None and value < lower:
        return 'fail'
    if upper is not None and value > upper:
        return 'fail'
    return 'pass'


def aggregate_result(line_states: Iterable[Optional[str]]) -> str:
    """多行汇总：任一 fail → fail；全部 pass → pass；存在未判定 → 拒绝。"""
    states = list(line_states)
    if not states:
        raise QualityError('QUALITY_LINE_INCOMPLETE', '没有检验行，无法判定')
    if any(state not in RESULTS for state in states):
        raise QualityError('QUALITY_LINE_INCOMPLETE', '存在未判定的检验行')
    return 'fail' if 'fail' in states else 'pass'


def map_disposition(result: str, disposition: str) -> str:
    """判定 → 处置合法性校验，返回规范化处置。"""
    if result not in RESULTS:
        raise QualityError('QUALITY_DISPOSITION_INVALID',
                           '判定结果非法: {0!r}'.format(result))
    code = str(disposition or '').strip()
    if code not in DISPOSITIONS:
        raise QualityError(
            'QUALITY_DISPOSITION_INVALID',
            '处置非法: {0!r}（合法值 {1}）'.format(disposition, list(DISPOSITIONS)))
    if result == 'pass' and code != 'accept':
        raise QualityError(
            'QUALITY_DISPOSITION_INVALID', '合格只能选择「接收」')
    if result == 'fail' and code == 'accept':
        raise QualityError(
            'QUALITY_DISPOSITION_INVALID', '不合格不能直接接收，请选择让步接收或返工/报废/退货')
    return code


def targets_released(result: str, disposition: str) -> bool:
    """该判定+处置后物料是否为可用状态。"""
    code = map_disposition(result, disposition)
    return code in RELEASING_DISPOSITIONS


# ────────────────────────────────────────────────────────────────────
# 完成前校验
# ────────────────────────────────────────────────────────────────────

def validate_complete(lines: Sequence[Mapping], disposition: str,
                      note: Optional[str] = None) -> Mapping:
    """校验并返回 {result, disposition, states}。

    每行需含: data_type, is_required, result_value, result_state,
             lower_limit, upper_limit, precision, seq
    """
    states = []
    missing = []
    for line in lines:
        row = dict(line)
        seq = row.get('seq', row.get('line_no', '?'))
        data_type = str(row.get('data_type') or '')
        required = bool(row.get('is_required'))
        result_value = row.get('result_value')

        if result_value in (None, ''):
            if required:
                missing.append(seq)
            continue

        computed = evaluate_line(
            data_type, result_value, row.get('target_value'),
            row.get('lower_limit'), row.get('upper_limit'),
            int(row.get('precision') or 6))
        if computed is None:
            manual = str(row.get('result_state') or '').strip()
            if manual not in RESULTS:
                missing.append(seq)
                continue
            states.append(manual)
        else:
            states.append(computed)

    if missing:
        raise QualityError(
            'QUALITY_LINE_INCOMPLETE',
            '存在未填/未判定的必填检验行: {0}'.format(missing), 'lines',
            {'seqs': missing})

    result = aggregate_result(states)
    code = map_disposition(result, disposition)
    if code != 'accept' and len(str(note or '').strip()) < 5:
        raise QualityError(
            'QUALITY_DISPOSITION_INVALID',
            '非「接收」处置必须填写至少 5 个字的理由', 'disposition_note')
    return {'result': result, 'disposition': code, 'states': states}
