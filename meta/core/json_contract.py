# -*- coding: utf-8 -*-
"""HCM 考勤 / 假勤 JSON 字段结构契约（H4，spec §12.3）。

为什么需要：`methods` / `wifi_bssids` / `ot_rates` / `pattern_json` 等 JSON 列
此前只有文字描述，非法结构会静默落库，直到下游消费（排班生成 / 加班倍率）才炸。
本模块把契约收敛为**保存时 / 写入时校验**，非法即拒（fail-closed）。

约定：
  · 各 `validate_*` 函数非法时抛 `ValueError`（消息带契约码，便于前端透出）；
  · `validate_object_json` 供通用 CRUD 入口收集错误（返回 List[str]）；
  · 校验只在字段**出现且非空**时执行，缺失必填由 required 校验负责。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope

#: 打卡方式枚举（与 attendance_punch_service._ALLOWED_METHODS 一致）
PUNCH_METHODS = frozenset({
    'GPS', 'WIFI', 'BLE', 'FACE', 'DEVICE', 'REMOTE', 'MANUAL',
})

#: 津贴计量基准
ALLOWANCE_BASES = frozenset({'HOUR', 'SHIFT', 'DAY'})

#: 原始报文上限（H4：≤ 64KB）
MAX_RAW_PAYLOAD_BYTES = 64 * 1024

#: ot_rates 必需的加班类型键
OT_RATE_KEYS = ('WEEKDAY', 'REST_DAY', 'HOLIDAY')

#: 字符串集合单值上限
_MAX_STRING_LEN = 64

# 证件号 / 手机号脱敏（保守匹配，避免误伤普通编号）
_ID_CARD_RE = re.compile(r'(?<![0-9A-Za-z])(\d{17}[\dXx]|\d{15})(?![0-9A-Za-z])')
_PHONE_RE = re.compile(r'(?<!\d)(1[3-9]\d)(\d{4})(\d{4})(?!\d)')


def _mask_id_card(match: "re.Match[str]") -> str:
    value = match.group(0)
    return value[:3] + '*' * (len(value) - 7) + value[-4:]


def _mask_phone(match: "re.Match[str]") -> str:
    return match.group(1) + '****' + match.group(3)


# ─────────────────────────────────────────────────────────────────────────────
# 单字段校验
# ─────────────────────────────────────────────────────────────────────────────

def validate_punch_methods(value: Any, is_face_required: bool = False) -> None:
    """`attendance_punch_rule.methods`：非空枚举数组；人脸必填时至少 1 个非 FACE。"""
    if not isinstance(value, list) or not value:
        raise ValueError('PUNCH_METHODS_INVALID: methods 必须是非空数组')
    for method in value:
        if method not in PUNCH_METHODS:
            raise ValueError(f'PUNCH_METHODS_INVALID: 未知打卡方式 {method!r}')
    if is_face_required and all(method == 'FACE' for method in value):
        raise ValueError(
            'PUNCH_METHODS_INVALID: is_face_required=true 时至少需要 1 个非 FACE 方式')


def validate_string_set(value: Any, field: str = 'value') -> None:
    """`wifi_bssids` / `device_ids`：array<string>，去重，单值 ≤ 64 字符。"""
    if not isinstance(value, list):
        raise ValueError(f'{field.upper()}_INVALID: 必须是数组')
    seen = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f'{field.upper()}_INVALID: 元素必须是非空字符串')
        if len(item) > _MAX_STRING_LEN:
            raise ValueError(
                f'{field.upper()}_INVALID: 单值长度超过 {_MAX_STRING_LEN}: {item[:20]!r}')
        if item in seen:
            raise ValueError(f'{field.upper()}_INVALID: 存在重复值 {item!r}')
        seen.add(item)


def validate_ot_rates(value: Any) -> None:
    """`attendance_work_time_system.ot_rates`：三类加班倍率均需 > 0。"""
    if not isinstance(value, dict):
        raise ValueError('OT_RATES_INVALID: 必须是对象')
    unknown = sorted(set(value) - set(OT_RATE_KEYS))
    if unknown:
        raise ValueError(f'OT_RATES_INVALID: 未知加班类型 {unknown}')
    for key in OT_RATE_KEYS:
        if key not in value:
            raise ValueError(f'OT_RATES_INVALID: 缺少 {key}')
        try:
            rate = float(value[key])
        except (TypeError, ValueError):
            raise ValueError(f'OT_RATES_INVALID: {key} 必须是数字')
        if rate <= 0:
            raise ValueError(f'OT_RATES_INVALID: {key} 必须大于 0')


def validate_allowance_rules(value: Any) -> None:
    """`allowance_rules`：[{code, basis∈HOUR|SHIFT|DAY, amount>0, effective_from}]，code 唯一。"""
    if not isinstance(value, list):
        raise ValueError('ALLOWANCE_RULES_INVALID: 必须是数组')
    codes = set()
    for entry in value:
        if not isinstance(entry, dict):
            raise ValueError('ALLOWANCE_RULES_INVALID: 元素必须是对象')
        code = entry.get('code')
        if not isinstance(code, str) or not code.strip():
            raise ValueError('ALLOWANCE_RULES_INVALID: code 必须是非空字符串')
        if code in codes:
            raise ValueError(f'ALLOWANCE_RULES_INVALID: code 重复 {code!r}')
        codes.add(code)
        basis = entry.get('basis')
        if basis not in ALLOWANCE_BASES:
            raise ValueError(
                f'ALLOWANCE_RULES_INVALID: basis 必须是 {sorted(ALLOWANCE_BASES)}，得到 {basis!r}')
        try:
            amount = float(entry.get('amount'))
        except (TypeError, ValueError):
            raise ValueError(f'ALLOWANCE_RULES_INVALID: {code} 的 amount 必须是数字')
        if amount <= 0:
            raise ValueError(f'ALLOWANCE_RULES_INVALID: {code} 的 amount 必须大于 0')
        if not entry.get('effective_from'):
            raise ValueError(f'ALLOWANCE_RULES_INVALID: {code} 缺少 effective_from')


def validate_pattern_json(value: Any, cycle_days: Any) -> None:
    """`attendance_shift_pattern.pattern_json`：恰好覆盖 [0, cycle_days) 且不重复。"""
    try:
        cycle = int(cycle_days)
    except (TypeError, ValueError):
        raise ValueError('SHIFT_PATTERN_INVALID: cycle_days must be a positive integer')
    if cycle <= 0:
        raise ValueError('SHIFT_PATTERN_INVALID: cycle_days must be positive')
    if not isinstance(value, list):
        raise ValueError('SHIFT_PATTERN_INVALID: pattern_json must be a list')

    seen = set()
    for entry in value:
        if not isinstance(entry, dict):
            raise ValueError('SHIFT_PATTERN_INVALID: pattern entry must be an object')
        day_index = entry.get('day_index')
        if not isinstance(day_index, int) or isinstance(day_index, bool):
            raise ValueError(
                f'SHIFT_PATTERN_INVALID: day_index {day_index!r} is not an integer')
        if day_index < 0 or day_index >= cycle:
            raise ValueError(
                f'SHIFT_PATTERN_INVALID: day_index {day_index} out of range [0, {cycle})')
        if day_index in seen:
            raise ValueError(f'SHIFT_PATTERN_INVALID: duplicate day_index {day_index}')
        seen.add(day_index)
        if not entry.get('is_rest') and entry.get('shift_id') is None:
            raise ValueError(
                f'SHIFT_PATTERN_INVALID: shift_id required for working day_index {day_index}')

    missing = sorted(set(range(cycle)) - seen)
    if missing:
        raise ValueError(f'SHIFT_PATTERN_INVALID: missing day_index {missing}')


#: 已实现的 eligibility_scope 键（S35：契约即读者集合，未实现键不得写入）
ELIGIBILITY_SCOPE_SUPPORTED = ('org_ids', 'min_service_days')
#: 已声明但尚未实现的键：保存即拒，随实现一起放开
ELIGIBILITY_SCOPE_UNSUPPORTED = ('position_ids', 'employment_types')


def validate_eligibility_scope(value: Any) -> None:
    """`absence_plan.eligibility_scope`：当前仅支持 {org_ids[], min_service_days}。"""
    if not isinstance(value, dict):
        raise ValueError('ELIGIBILITY_SCOPE_INVALID: 必须是对象')
    allowed = set(ELIGIBILITY_SCOPE_SUPPORTED) | set(ELIGIBILITY_SCOPE_UNSUPPORTED)
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise ValueError(f'ELIGIBILITY_SCOPE_INVALID: 未知键 {unknown}')
    unsupported = sorted(set(value) & set(ELIGIBILITY_SCOPE_UNSUPPORTED))
    if unsupported:
        raise ValueError(
            f'ELIGIBILITY_SCOPE_INVALID: 未实现键 {unsupported}'
            '（当前仅支持 org_ids / min_service_days）')
    items = value.get('org_ids')
    if items is not None:
        if not isinstance(items, list) or any(
                not isinstance(item, int) or isinstance(item, bool) for item in items):
            raise ValueError('ELIGIBILITY_SCOPE_INVALID: org_ids 必须是整数数组')
    days = value.get('min_service_days')
    if days is not None:
        if not isinstance(days, int) or isinstance(days, bool) or days < 0:
            raise ValueError('ELIGIBILITY_SCOPE_INVALID: min_service_days 必须是 ≥0 的整数')


def validate_tenure_bands(value: Any) -> None:
    """`absence_accrual_rule.tenure_bands`：[{min_years≥0, amount>0}]，升序且不重复。"""
    if not isinstance(value, list) or not value:
        raise ValueError('TENURE_BANDS_INVALID: 必须是非空数组')
    prev: Optional[float] = None
    for entry in value:
        if not isinstance(entry, dict):
            raise ValueError('TENURE_BANDS_INVALID: 元素必须是对象')
        years = entry.get('min_years')
        if not isinstance(years, (int, float)) or isinstance(years, bool) or years < 0:
            raise ValueError('TENURE_BANDS_INVALID: min_years 必须是 ≥0 的数字')
        if prev is not None and years <= prev:
            raise ValueError('TENURE_BANDS_INVALID: 必须按 min_years 严格升序且不重复')
        prev = float(years)
        try:
            amount = float(entry.get('amount'))
        except (TypeError, ValueError):
            raise ValueError('TENURE_BANDS_INVALID: amount 必须是数字')
        if amount <= 0:
            raise ValueError('TENURE_BANDS_INVALID: amount 必须大于 0')


def sanitize_raw_payload(value: Any) -> Optional[str]:
    """`attendance_punch_record.raw_payload`：JSON ≤ 64KB，证件号 / 手机号脱敏后存。

    Returns:
        脱敏后的 JSON 文本；输入为空返回 None。

    Raises:
        ValueError: 序列化失败或脱敏后仍超过 64KB。
    """
    if value is None:
        return None
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError) as exc:
            raise ValueError(f'RAW_PAYLOAD_INVALID: 无法序列化为 JSON: {exc}')
    text = _PHONE_RE.sub(_mask_phone, text)
    text = _ID_CARD_RE.sub(_mask_id_card, text)
    if len(text.encode('utf-8')) > MAX_RAW_PAYLOAD_BYTES:
        raise ValueError(
            f'RAW_PAYLOAD_TOO_LARGE: 超过 {MAX_RAW_PAYLOAD_BYTES} 字节上限')
    return text


# ─────────────────────────────────────────────────────────────────────────────
# 通用 CRUD 入口
# ─────────────────────────────────────────────────────────────────────────────

#: 对象 → 需要结构校验的 JSON 字段
JSON_CONTRACT_FIELDS: Dict[str, tuple] = {
    'attendance_punch_rule': ('methods', 'wifi_bssids', 'device_ids'),
    'attendance_work_time_system': ('ot_rates', 'allowance_rules'),
    'attendance_shift_pattern': ('pattern_json',),
    'absence_plan': ('eligibility_scope',),
    'absence_accrual_rule': ('tenure_bands',),
}

#: 需要从现有行补齐的上下文字段 → (表, 列)
_CONTEXT_LOOKUP = {
    ('attendance_punch_rule', 'is_face_required'): ('attendance_punch_rules', 'is_face_required'),
    ('attendance_shift_pattern', 'cycle_days'): ('attendance_shift_patterns', 'cycle_days'),
}


def _lookup_context(data_source, object_type: str, field: str,
                    data: Dict[str, Any]) -> Any:
    """读取上下文列：优先取本次 data，其次按 id 回查已存行。"""
    if field in data:
        return data.get(field)
    record_id = data.get('id')
    target = _CONTEXT_LOOKUP.get((object_type, field))
    if not data_source or record_id in (None, '') or target is None:
        return None
    table, column = target
    try:
        # 表名来自本模块静态白名单 _CONTEXT_LOOKUP；租户谓词在运行期追加
        sql, params = apply_tenant_scope(
            f"SELECT {column} FROM {table} WHERE id = ? LIMIT 1",
            (record_id,), table=table, data_source=data_source)
        row = data_source.execute(sql, params).fetchone()
    except Exception:  # noqa: BLE001 - 表不存在 / 查询失败 → 交回字段自身校验
        return None
    return row[0] if row else None


def _is_truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'on')
    return bool(value)


def validate_object_json(object_type: str, data: Any,
                         data_source=None) -> List[str]:
    """按对象类型校验其 JSON 字段；返回错误消息列表（空 = 通过）。

    仅校验 data 中出现且非空的字段，缺失字段交给 required 校验。
    """
    errors: List[str] = []
    fields = JSON_CONTRACT_FIELDS.get(str(object_type or ''))
    if not fields or not isinstance(data, dict):
        return errors

    for field in fields:
        if field not in data:
            continue
        value = data.get(field)
        if value in (None, ''):
            continue
        try:
            if field == 'methods':
                flag = _lookup_context(
                    data_source, object_type, 'is_face_required', data)
                validate_punch_methods(value, _is_truthy(flag))
            elif field in ('wifi_bssids', 'device_ids'):
                validate_string_set(value, field)
            elif field == 'ot_rates':
                validate_ot_rates(value)
            elif field == 'allowance_rules':
                validate_allowance_rules(value)
            elif field == 'pattern_json':
                cycle = _lookup_context(
                    data_source, object_type, 'cycle_days', data)
                validate_pattern_json(value, cycle)
            elif field == 'eligibility_scope':
                validate_eligibility_scope(value)
            elif field == 'tenure_bands':
                validate_tenure_bands(value)
        except ValueError as exc:
            errors.append(str(exc))
    return errors